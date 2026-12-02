"""청산 판정 — 손절 / VIX 가변 목표 익절 / 시간청산 / 트레일링 전환 / 급락 조기 손절.

v3.3:
- 시간청산 만기 시 +3.0% 이상 상승 추세 종목은 고점 대비 -2.0% 트레일링으로 전환(옵션).
- 14:50~14:58 ET 선제 청산은 엔진이 세션 창과 함께 판단한다(여기서는 순수 규칙만).

v3.5(2026-12-02):
- 손절은 변동성 연동: 눌림 단일 `max(-5.0%, -1.5×ATR%)` (상한 -9.0%).
- 급락 3중 신호(`strategy/crash.py`)를 받으면 기본 손절선 전에 조기 청산한다.
  `panic-dump-exit` / `vwap-breakdown-exit` / `market-crash-tight-stop`.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from ..config import ExitConfig
from ..models import Position
from ..numeric import HUNDRED, ZERO, pct4
from .crash import CrashExit


@dataclass(frozen=True)
class ExitEvaluation:
    symbol: str
    should_exit: bool
    reason: str
    pct: Decimal  # 현재 평가 손익률(%)
    trigger_price: Decimal | None = None
    trail_high: Decimal | None = None
    arm_trailing: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "should_exit": self.should_exit,
            "reason": self.reason,
            "pct": str(self.pct),
            "trigger_price": None if self.trigger_price is None else str(self.trigger_price),
            "trail_high": None if self.trail_high is None else str(self.trail_high),
            "arm_trailing": self.arm_trailing,
        }


def vix_take_profit_pct(vix_close: Decimal | None, cfg: ExitConfig) -> Decimal:
    """진입 시점 VIX 종가로 확정하는 목표 익절률.

    VIX < 18.0 -> +8.0%,  VIX >= 18.0 또는 미확인 -> +5.0%
    """
    if vix_close is not None and vix_close < cfg.take_profit_vix_low:
        return cfg.take_profit_low_vix_pct
    return cfg.take_profit_high_vix_pct


def stop_loss_pct(position: Position, cfg: ExitConfig, atr_pct: Decimal | None = None) -> Decimal:
    """돌파 -3.0% / 물타기 -3.5% / 단일 눌림목 max(5.0%, 1.5×ATR%) — 안전 상한 -9.0%.

    눌림목 단일 진입은 ATR(변동성)에 비례해 손절 폭을 넓혀 일상적인 흔들림에 털리지 않게 한다.
    ATR 을 모르면 기존 고정 -5.0% 로 되돌아간다.
    """
    if getattr(position, "entry_mode", "pullback") == "breakout":
        return cfg.stop_loss_breakout_pct
    if position.add_count >= 1:
        return cfg.stop_loss_added_pct
    base = cfg.stop_loss_pct
    if atr_pct is None or atr_pct <= ZERO:
        return base
    widened = atr_pct * cfg.stop_loss_atr_multiple
    value = widened if widened > base else base
    cap = cfg.stop_loss_max_pct
    if cap > ZERO and value > cap:
        return cap
    return value


def preemptive_near_stop_pct(
    position: Position, cfg: ExitConfig, atr_pct: Decimal | None = None
) -> Decimal:
    """14:50~14:58 ET 선제 청산 대상이 되는 근접 손절선(%)."""
    stop = stop_loss_pct(position, cfg, atr_pct)
    near = stop - cfg.preemptive_near_stop_pct
    return near if near > Decimal("0") else stop


def trailing_exit_price(trail_high: Decimal, cfg: ExitConfig) -> Decimal:
    return trail_high * (Decimal(1) - cfg.trailing_drawdown_pct / HUNDRED)


def early_trailing_trigger_pct(position: Position, cfg: ExitConfig) -> Decimal:
    """목표 익절률에 연동된 조기 트레일링 발동 수익률(%).

    - 불안장(VIX≥18, 목표 +5.0%) → +4.5% 유지
    - 강세장(VIX<18, 목표 +8.0%) → +6.5%로 상향해 큰 파동을 끝까지 추종
    """
    linked = position.tp_target_pct - Decimal("1.5")
    return linked if linked > cfg.early_trailing_trigger_pct else cfg.early_trailing_trigger_pct


def evaluate_exit(
    position: Position,
    last_price: Decimal,
    cfg: ExitConfig,
    *,
    trading_days_held: int,
    calendar_days_held: int,
    trail_high: Decimal | None = None,
    atr_pct: Decimal | None = None,
    crash: CrashExit | None = None,
) -> ExitEvaluation:
    if position.avg_price <= 0:
        return ExitEvaluation(position.symbol, False, "invalid-position", Decimal("0"))
    pct = pct4((last_price - position.avg_price) / position.avg_price * HUNDRED)

    crash_on = bool(crash is not None and cfg.crash_exit_enabled)
    if crash_on and crash is not None and crash.panic_dump and pct <= ZERO:
        # 본전 이하(손실권)에서의 단기 투매 — 기본 손절선까지 기다리지 않는다.
        # 수익권(pct > 0)일 때는 익절·트레일링 규칙에 맡긴다.
        return ExitEvaluation(position.symbol, True, "panic-dump-exit", pct, last_price)
    if crash_on and crash is not None and crash.vwap_breakdown:
        # VWAP 붕괴 — 추세가 꺾였으므로 손절선까지 기다리지 않는다.
        return ExitEvaluation(position.symbol, True, "vwap-breakdown-exit", pct, last_price)

    stop_pct = stop_loss_pct(position, cfg, atr_pct)
    tight = bool(crash_on and crash is not None and crash.market_crash)
    if tight and cfg.market_crash_stop_pct < stop_pct:
        stop_pct = cfg.market_crash_stop_pct
    if pct <= -stop_pct:
        return ExitEvaluation(
            position.symbol,
            True,
            "market-crash-tight-stop" if tight else "stop_loss",
            pct,
            position.avg_price * (Decimal(1) - stop_pct / HUNDRED),
        )

    if trail_high is not None and trail_high > 0:
        # 트레일링이 가동된 상태에서는 고정 익절 상한(+5%/+8%)과 시간청산 만기를 적용하지 않고
        # 고점 대비 -2.0% 트레일링으로 상승 추세를 끝까지 추적한다.
        trigger = trailing_exit_price(trail_high, cfg)
        if last_price <= trigger:
            return ExitEvaluation(
                position.symbol, True, "trailing_stop", pct, trigger, trail_high=trail_high
            )
        return ExitEvaluation(position.symbol, False, "trailing_hold", pct, trail_high=trail_high)

    if cfg.early_trailing_on_profit and pct >= early_trailing_trigger_pct(position, cfg):
        # 조기 트레일링 기준(+4.5% 또는 강세장 +6.5%)에 도달하면 고정 익절로 자르지 않고
        # 즉시 트레일링(-2.0%)을 가동해 최소 수익을 방어하면서 상승 추세를 끝까지 따라간다.
        return ExitEvaluation(
            position.symbol,
            False,
            "trailing_armed",
            pct,
            trail_high=trail_high,
            arm_trailing=True,
        )

    target = position.tp_target_pct
    if pct >= target:
        return ExitEvaluation(
            position.symbol, True, "take_profit", pct, position.avg_price * (Decimal(1) + target / HUNDRED)
        )

    if trading_days_held >= cfg.time_exit_trading_days or calendar_days_held >= cfg.time_exit_calendar_days:
        if cfg.trailing_on_time_exit and pct >= cfg.trailing_trigger_pct:
            # 만기지만 아직 상승 추세 — 바로 팔지 않고 고점 대비 -2.0% 트레일링으로 넘긴다.
            return ExitEvaluation(
                position.symbol,
                False,
                "trailing_armed",
                pct,
                trail_high=trail_high,
                arm_trailing=True,
            )
        return ExitEvaluation(position.symbol, True, "time_exit", pct, None, trail_high=trail_high)

    return ExitEvaluation(position.symbol, False, "hold", pct, trail_high=trail_high)


def hold_days(position: Position, today, calendar) -> tuple[int, int]:
    """(보유 거래일 수, 보유 달력일 수). 진입일 당일은 0일."""
    calendar_days = (today - position.first_entry_date).days
    trading_days = calendar.trading_days_between(position.first_entry_date, today)
    return max(trading_days, 0), max(calendar_days, 0)
