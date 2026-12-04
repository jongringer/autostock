"""진입·물타기 판정 — ALPHA SHIELD v3.3 (Hark 1 · Hark 2).

- 신규 진입: 장중 고점 대비 `-0.45 x ATR(20)%` 이상 눌림 + `RSI(2) <= 25` + `주가 >= SMA200 x 0.93`
- 비정상 급락 가드: 장중 고점 대비 `-3.0 x ATR(20)%` 초과 폭락은 당일 신규 매수 제외
- 슬롯 점수: 알파 가중치 x min(|낙폭| / |진입 임계|, 2.5)
- 물타기: 평단 대비 max(1.5%, 0.8 x ATR(20)%) 이상 하락 + RSI(2) <= 35 + 1차 진입 후 2시간(또는 익거래일)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Sequence

from ..clock import to_et
from ..config import AddConfig, EntryConfig, Universe
from ..models import Position
from ..numeric import HUNDRED, ZERO, pct4


@dataclass(frozen=True)
class SymbolInputs:
    """한 종목의 판정 입력 스냅샷."""

    symbol: str
    last_price: Decimal
    hod: Decimal | None
    rsi2: Decimal | None
    atr_pct: Decimal | None
    sma200: Decimal | None
    quote_time: datetime | None = None
    rvol: Decimal | None = None
    surge_pct: Decimal | None = None
    daily_change_pct: Decimal | None = None
    vwap: Decimal | None = None


@dataclass(frozen=True)
class EntryEvaluation:
    symbol: str
    allowed: bool
    reason: str
    reasons: tuple[str, ...]
    drawdown_pct: Decimal
    threshold_pct: Decimal
    score: Decimal
    used_fallback: bool = False
    crash_pct: Decimal | None = None
    entry_mode: str = "pullback"
    rvol: Decimal | None = None
    surge_pct: Decimal | None = None
    daily_change_pct: Decimal | None = None
    vwap: Decimal | None = None

    @property
    def abnormal_crash(self) -> bool:
        return "abnormal-crash" in self.reasons

    def to_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "allowed": self.allowed,
            "reason": self.reason,
            "reasons": list(self.reasons),
            "drawdown_pct": str(self.drawdown_pct),
            "threshold_pct": str(self.threshold_pct),
            "score": str(self.score),
            "used_fallback": self.used_fallback,
            "crash_pct": None if self.crash_pct is None else str(self.crash_pct),
            "entry_mode": self.entry_mode,
            "rvol": None if self.rvol is None else str(self.rvol),
            "surge_pct": None if self.surge_pct is None else str(self.surge_pct),
            "daily_change_pct": None if self.daily_change_pct is None else str(self.daily_change_pct),
        }


@dataclass(frozen=True)
class AddEvaluation:
    symbol: str
    allowed: bool
    reason: str
    gap_pct: Decimal
    required_pct: Decimal = ZERO

    def to_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "allowed": self.allowed,
            "reason": self.reason,
            "gap_pct": str(self.gap_pct),
            "required_pct": str(self.required_pct),
        }


def entry_threshold_pct(inputs: SymbolInputs, entry: EntryConfig, extra_pct: Decimal = ZERO) -> tuple[Decimal, bool]:
    """(요구 낙폭 %, ATR 폴백 사용 여부)."""
    if inputs.atr_pct is None or inputs.atr_pct <= ZERO:
        return entry.fallback_threshold_pct(inputs.symbol) + extra_pct, True
    return pct4(inputs.atr_pct * entry.atr_drawdown_multiple + extra_pct), False


def breakout_window_open(now: datetime | None, entry: EntryConfig) -> bool:
    """상승 거래량 돌파 트랙의 진입 시한(ET) 이내인가.

    장 후반 돌파 추격은 다음 날 갭으로 되돌리는 경우가 많아, 세션 마감(15:45 ET)보다
    이른 `breakout_latest_entry_et`(기본 14:00 ET)까지만 돌파 진입을 허용한다.
    시각을 모르면 막지 않는다(다른 게이트가 그대로 동작).
    """
    limit_text = (entry.breakout_latest_entry_et or "").strip()
    if now is None or not limit_text:
        return True
    try:
        hour, minute = (int(part) for part in limit_text.split(":"))
    except ValueError:
        return True
    local = to_et(now)
    return (local.hour * 60 + local.minute) < (hour * 60 + minute)


def crash_threshold_pct(inputs: SymbolInputs, entry: EntryConfig) -> Decimal | None:
    """비정상 급락 가드 임계(%). ATR 결측이면 판정하지 않는다."""
    if inputs.atr_pct is None or inputs.atr_pct <= ZERO:
        return None
    return pct4(inputs.atr_pct * entry.crash_atr_multiple)


def drawdown_from_high(last_price: Decimal, hod: Decimal | None) -> Decimal:
    if hod is None or hod <= ZERO:
        return ZERO
    return pct4((last_price - hod) / hod * HUNDRED)


def slot_score(
    alpha: Decimal,
    drawdown_pct: Decimal,
    threshold_pct: Decimal,
    cap_multiple: Decimal,
) -> Decimal:
    """Hark 2 점수 — 낙폭 비율은 `cap_multiple` 배에서 상한 처리."""
    if threshold_pct <= ZERO:
        return ZERO
    ratio = abs(drawdown_pct) / threshold_pct
    if ratio > cap_multiple:
        ratio = cap_multiple
    return pct4(alpha * ratio)


def evaluate_entry(
    inputs: SymbolInputs,
    entry: EntryConfig,
    universe: Universe,
    *,
    extra_drawdown_pct: Decimal = ZERO,
    breakout_time_ok: bool = True,
) -> EntryEvaluation:
    """신규 진입(Hark 1 눌림목 + 거래량 보강 / 거래량 상승 돌파) 판정.

    1) 공통 안전: 가격/지표 유효, 주가 >= SMA200 x 0.93, -3.0xATR 비정상 급락 차단
    2) 상승 거래량 돌파(`breakout`): RVOL >= 2.5x + 최근 양봉 급등(>= +0.8%) + 장중 고점 밀착(<= 0.35%) + 주가 >= 당일 VWAP + RSI(2) <= 95
    3) 눌림목(`pullback`): 장중 고점 대비 -0.45xATR% 이상 눌림 + RSI(2) <= 25
       - 대량음봉 투매(RVOL >= 4.5x & 음봉) 차단(`volume-dump-block`)
       - 거래량 실린 양봉 지지(RVOL >= 1.8x & 양봉) 시 슬롯 점수 가산(`x 1.25`)
    """
    threshold, used_fallback = entry_threshold_pct(inputs, entry, extra_drawdown_pct)
    drawdown = drawdown_from_high(inputs.last_price, inputs.hod)
    alpha = universe.alpha(inputs.symbol)
    score = slot_score(alpha, drawdown, threshold, entry.score_cap_multiple)
    crash_limit = crash_threshold_pct(inputs, entry)

    failures: list[str] = []
    if inputs.last_price <= ZERO:
        failures.append("invalid-price")
    if inputs.rsi2 is None:
        failures.append("rsi-unavailable")
    if inputs.sma200 is None:
        failures.append("sma200-unavailable")
    if inputs.hod is None:
        failures.append("hod-unavailable")
    if crash_limit is not None and drawdown <= -crash_limit:
        # 뉴스·공시 미탐지 돌발 악재로 간주해 당일 신규 매수에서 제외한다.
        failures.append("abnormal-crash")
    if inputs.sma200 is not None and inputs.last_price < inputs.sma200 * entry.sma_floor_ratio:
        failures.append("below-sma-floor")

    # (A) 상승 거래량 돌파 트랙 — 공통 안전 통과 + 거래량 폭증 양봉 신고가권 돌파
    if (
        not failures
        and entry.breakout_enabled
        and inputs.rvol is not None
        and inputs.rvol >= entry.breakout_volume_multiple
        and inputs.surge_pct is not None
        and inputs.surge_pct >= entry.breakout_min_surge_pct + extra_drawdown_pct
        and abs(drawdown) <= entry.breakout_near_hod_pct
        and inputs.rsi2 is not None
        and inputs.rsi2 <= entry.breakout_rsi_max
    ):
        if inputs.vwap is not None and inputs.vwap > ZERO and inputs.last_price < inputs.vwap:
            return EntryEvaluation(
                symbol=inputs.symbol,
                allowed=False,
                reason="breakout-below-vwap",
                reasons=("breakout-below-vwap",),
                drawdown_pct=drawdown,
                threshold_pct=threshold,
                score=ZERO,
                used_fallback=used_fallback,
                crash_pct=crash_limit,
                entry_mode="breakout",
                rvol=inputs.rvol,
                surge_pct=inputs.surge_pct,
                daily_change_pct=inputs.daily_change_pct,
            )
        if not breakout_time_ok:
            return EntryEvaluation(
                symbol=inputs.symbol,
                allowed=False,
                reason="breakout-window-closed",
                reasons=("breakout-window-closed",),
                drawdown_pct=drawdown,
                threshold_pct=threshold,
                score=ZERO,
                used_fallback=used_fallback,
                crash_pct=crash_limit,
                entry_mode="breakout",
                rvol=inputs.rvol,
                surge_pct=inputs.surge_pct,
                daily_change_pct=inputs.daily_change_pct,
            )
        if (
            inputs.daily_change_pct is not None
            and inputs.daily_change_pct > entry.breakout_max_daily_gain_pct
        ):
            return EntryEvaluation(
                symbol=inputs.symbol,
                allowed=False,
                reason="breakout-overextended",
                reasons=("breakout-overextended",),
                drawdown_pct=drawdown,
                threshold_pct=threshold,
                score=ZERO,
                used_fallback=used_fallback,
                crash_pct=crash_limit,
                entry_mode="breakout",
                rvol=inputs.rvol,
                surge_pct=inputs.surge_pct,
                daily_change_pct=inputs.daily_change_pct,
            )
        b_score = slot_score(alpha, inputs.rvol, entry.breakout_volume_multiple, entry.score_cap_multiple)
        return EntryEvaluation(
            symbol=inputs.symbol,
            allowed=True,
            reason="breakout",
            reasons=(),
            drawdown_pct=drawdown,
            threshold_pct=threshold,
            score=b_score,
            used_fallback=used_fallback,
            crash_pct=crash_limit,
            entry_mode="breakout",
            rvol=inputs.rvol,
            surge_pct=inputs.surge_pct,
            daily_change_pct=inputs.daily_change_pct,
        )

    # (B) 과매도 눌림목 트랙 + 거래량 지지 가점 / 대량음봉 투매 차단
    # 사유 표시 우선순위: 눌림 부족 → 추격 차단(RSI≥70) → RSI 과열.
    #  - 낙폭이 모자란 종목은 RSI 가 아무리 높아도 실제 원인은 '눌림 부족'이다(추격 차단으로 오해 금지).
    #  - 눌림은 충분한데 RSI 가 70 이상이면 V자 반등을 쫓는 상황이라 '추격 차단'으로 부른다.
    #  - 그 아래(20 < RSI < 70)는 단순 RSI 과열이다.
    if inputs.hod is not None and abs(drawdown) < threshold:
        failures.append("no-dip")
    if inputs.rsi2 is not None and inputs.rsi2 >= entry.chase_rsi_block:
        failures.append("chase-block")
    if inputs.rsi2 is not None and inputs.rsi2 > entry.rsi_max:
        failures.append("rsi-too-high")
    if (
        inputs.rvol is not None
        and inputs.rvol >= entry.volume_dump_block_multiple
        and (inputs.surge_pct is None or inputs.surge_pct < ZERO)
    ):
        failures.append("volume-dump-block")

    if (
        not failures
        and inputs.rvol is not None
        and inputs.rvol >= entry.volume_spike_multiple
        and inputs.surge_pct is not None
        and inputs.surge_pct >= ZERO
    ):
        score = pct4(score * entry.volume_score_boost)

    return EntryEvaluation(
        symbol=inputs.symbol,
        allowed=not failures,
        reason=failures[0] if failures else "ok",
        reasons=tuple(failures),
        drawdown_pct=drawdown,
        threshold_pct=threshold,
        score=score,
        used_fallback=used_fallback,
        crash_pct=crash_limit,
        entry_mode="pullback",
        rvol=inputs.rvol,
        surge_pct=inputs.surge_pct,
        daily_change_pct=inputs.daily_change_pct,
    )


def add_required_pct(atr_pct: Decimal | None, add: AddConfig) -> Decimal:
    """물타기 요구 추가 하락 폭 = max(1.5%, 0.8 x ATR(20)%)."""
    required = add.trigger_pct
    if atr_pct is not None and atr_pct > ZERO:
        atr_based = pct4(atr_pct * add.atr_multiple)
        if atr_based > required:
            required = atr_based
    return required


def add_interval_elapsed(position: Position, add: AddConfig, now: datetime | None) -> bool:
    """1차 진입 후 최소 2시간(또는 익거래일)이 지났는가. 시각 미확인은 fail-closed."""
    if now is None:
        return False
    if to_et(now).date() > position.first_entry_date:
        return True
    return now - position.entry_at >= timedelta(hours=add.min_interval_hours)


def evaluate_add(
    position: Position,
    add: AddConfig,
    *,
    last_price: Decimal,
    rsi2: Decimal | None,
    atr_pct: Decimal | None = None,
    now: datetime | None = None,
) -> AddEvaluation:
    """물타기: max(1.5%, 0.8 x ATR(20)%) 이상 추가 하락 + RSI(2) <= 35 + 2시간 경과, 종목당 1회."""
    if position.avg_price <= ZERO:
        return AddEvaluation(position.symbol, False, "invalid-position", ZERO, add.trigger_pct)
    gap = pct4((last_price - position.avg_price) / position.avg_price * HUNDRED)
    required = add_required_pct(atr_pct, add)
    if getattr(position, "entry_mode", "pullback") == "breakout":
        return AddEvaluation(position.symbol, False, "breakout-no-add", gap, required)
    if position.add_count >= add.max_adds:
        return AddEvaluation(position.symbol, False, "max-adds", gap, required)
    if rsi2 is None:
        return AddEvaluation(position.symbol, False, "rsi-unavailable", gap, required)
    if gap > -required:
        return AddEvaluation(position.symbol, False, "no-add-dip", gap, required)
    if rsi2 > add.rsi_max:
        return AddEvaluation(position.symbol, False, "rsi-too-high", gap, required)
    if now is None:
        return AddEvaluation(position.symbol, False, "add-interval-unconfirmed", gap, required)
    if not add_interval_elapsed(position, add, now):
        return AddEvaluation(position.symbol, False, "add-interval", gap, required)
    return AddEvaluation(position.symbol, True, "ok", gap, required)


def evaluate_entries(
    inputs: Sequence[SymbolInputs],
    entry: EntryConfig,
    universe: Universe,
    *,
    extra_drawdown_pct: Decimal = ZERO,
    breakout_time_ok: bool = True,
) -> list[EntryEvaluation]:
    return [
        evaluate_entry(
            item,
            entry,
            universe,
            extra_drawdown_pct=extra_drawdown_pct,
            breakout_time_ok=breakout_time_ok,
        )
        for item in inputs
    ]
