"""급락(패닉 셀) 조기 손절 신호 — 3중 방어.

일상 변동성 손절을 넓히는 대신(손절 = max(-5%, -1.5×ATR%)), 진짜 급락에서는
기본 손절선까지 기다리지 않고 빠져나오기 위한 신호를 만든다.

1) `panic-dump-exit` — 보유 종목이 최근 5~10분에 -2.0% 이상 밀리면서 RVOL ≥ 2.5x
   (중앙값·유효봉 기준)가 동시에 터지면 즉시 손절.
2) `market-crash-tight-stop` — 지수(QQQ / 코스피) 당일 -2.0% 이하 또는 VIX ≥ 28 이면
   신규 매수를 전면 차단하고, 보유 종목 손절선을 -3.0%로 조인다.
3) `vwap-breakdown-exit` — 평가손익 -3.5% 이하 + 장중 고점 대비 -3.5% 이상 + 당일 VWAP
   아래 3봉 연속이면 추세 붕괴로 보아 조기 손절.

모든 신호는 오늘 세션 유효 봉이 15개 이상일 때만 켜진다(장 초반 오탐 방지).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Mapping
from zoneinfo import ZoneInfo

from ..clock import ET
from ..indicators import (
    MIN_INTRADAY_BARS,
    US_AUCTION_WINDOW,
    below_vwap_streak,
    current_session_bars,
    regular_session_bars,
    robust_intraday_high,
    volume_metrics,
)
from ..numeric import ZERO, pct4


@dataclass(frozen=True)
class CrashExit:
    """한 종목·한 사이클의 급락 신호 묶음(엔진이 계산해 청산 판정에 넘긴다)."""

    market_crash: bool = False
    panic_dump: bool = False
    vwap_breakdown: bool = False
    detail: Mapping[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return {
            "market_crash": self.market_crash,
            "panic_dump": self.panic_dump,
            "vwap_breakdown": self.vwap_breakdown,
            "detail": {key: (None if value is None else str(value)) for key, value in self.detail.items()},
        }


@dataclass(frozen=True)
class MarketCrash:
    """시장 지수 단위 급락 상태 — 매수 차단 + 보유 손절선 축소에 함께 쓴다."""

    active: bool
    index_symbol: str
    index_change_pct: Decimal | None = None
    vix: Decimal | None = None
    reasons: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "active": self.active,
            "index_symbol": self.index_symbol,
            "index_change_pct": None if self.index_change_pct is None else str(self.index_change_pct),
            "vix": None if self.vix is None else str(self.vix),
            "reasons": list(self.reasons),
        }


def market_crash_state(
    index_change_pct: Decimal | None,
    vix: Decimal | None,
    *,
    index_symbol: str = "QQQ",
    index_limit_pct: Decimal = Decimal("2.0"),
    vix_limit: Decimal | None = Decimal("28"),
) -> MarketCrash:
    """지수 당일 등락률과 VIX 로 시장 급락 여부를 판정한다(값이 없으면 그 항목은 무시)."""
    reasons: list[str] = []
    if index_change_pct is not None and index_change_pct <= -abs(index_limit_pct):
        reasons.append(f"{index_symbol.lower()}-crash")
    if vix is not None and vix_limit is not None and vix >= vix_limit:
        reasons.append("vix-panic")
    return MarketCrash(
        active=bool(reasons),
        index_symbol=index_symbol,
        index_change_pct=index_change_pct,
        vix=vix,
        reasons=tuple(reasons),
    )


def panic_dump_detected(
    rvol: Decimal | None,
    drop_pct: Decimal | None,
    *,
    rvol_multiple: Decimal,
    drop_limit_pct: Decimal,
    valid_bars: int,
    min_bars: int = 15,
) -> bool:
    """단기 투매 — 급락 + 거래량 폭증이 같은 순간에 겹칠 때만 참.

    `rvol` 은 중앙값 기준이라 1분 스파이크 하나로는 켜지지 않는다.
    """
    if valid_bars < min_bars:
        return False
    if rvol is None or rvol < rvol_multiple:
        return False
    if drop_pct is None or drop_pct > -abs(drop_limit_pct):
        return False
    return True


def vwap_breakdown_detected(
    pnl_pct: Decimal | None,
    drawdown_pct: Decimal | None,
    streak: int,
    *,
    pnl_limit_pct: Decimal,
    hod_limit_pct: Decimal,
    bars_below: int = 3,
    valid_bars: int = 0,
    min_bars: int = 15,
) -> bool:
    """추세 붕괴 — 손실 구간에서 고점 대비 밀리고 VWAP 아래에 연속 머무를 때 참."""
    if valid_bars < min_bars:
        return False
    if pnl_pct is None or pnl_pct > -abs(pnl_limit_pct):
        return False
    if drawdown_pct is None or drawdown_pct > -abs(hod_limit_pct):
        return False
    return streak >= max(1, bars_below)


def drop_pct_from(bars, bars_ago: int) -> Decimal | None:
    """직전 `bars_ago` 봉 전 종가 대비 등락률(%) — 봉이 모자라면 None."""
    if bars_ago <= 0 or len(bars) <= bars_ago:
        return None
    base = bars[-(bars_ago + 1)].close
    if base <= ZERO:
        return None
    latest = bars[-1].close
    return ((latest - base) / base) * Decimal(100)


def evaluate_crash_exit(
    cfg,
    *,
    daily,
    intraday,
    price: Decimal,
    avg_price: Decimal,
    market_crash: bool = False,
    auction_window=US_AUCTION_WINDOW,
    bar_tz: ZoneInfo = ET,
    hod_filter: bool = True,
) -> CrashExit:
    """분봉·일봉만으로 급락 3중 신호를 계산한다(미국·국장 공용).

    장 초반(오늘 세션 유효 봉 15개 미만)이나 가격 이상 시 모두 꺼진 상태로 돌려준다.
    """
    if not cfg.crash_exit_enabled:
        return CrashExit(market_crash=market_crash)
    regular = regular_session_bars(
        current_session_bars(intraday), auction_window=auction_window, bar_tz=bar_tz
    )
    valid_bars = len(regular)
    if valid_bars < MIN_INTRADAY_BARS or price is None or price <= ZERO:
        return CrashExit(market_crash=market_crash, detail={"valid_bars": valid_bars})
    if avg_price is None or avg_price <= ZERO:
        return CrashExit(market_crash=market_crash, detail={"valid_bars": valid_bars})

    rvol, surge = volume_metrics(
        daily, regular, price, auction_window=auction_window, bar_tz=bar_tz
    )
    older = drop_pct_from(regular, cfg.panic_dump_lookback_bars)
    drops = [value for value in (surge, None if older is None else pct4(older)) if value is not None]
    drop = min(drops) if drops else None
    hod = robust_intraday_high(regular, enabled=hod_filter) or price
    if hod < price:
        hod = price
    drawdown = pct4((price - hod) / hod * Decimal(100))
    pnl = pct4((price - avg_price) / avg_price * Decimal(100))
    streak = below_vwap_streak(regular)
    panic = panic_dump_detected(
        rvol,
        drop,
        rvol_multiple=cfg.panic_dump_rvol,
        drop_limit_pct=cfg.panic_dump_drop_pct,
        valid_bars=valid_bars,
    )
    vwap_break = vwap_breakdown_detected(
        pnl,
        drawdown,
        streak,
        pnl_limit_pct=cfg.vwap_breakdown_pnl_pct,
        hod_limit_pct=cfg.vwap_breakdown_hod_pct,
        bars_below=cfg.vwap_breakdown_bars,
        valid_bars=valid_bars,
    )
    return CrashExit(
        market_crash=market_crash,
        panic_dump=panic,
        vwap_breakdown=vwap_break,
        detail={
            "rvol": rvol,
            "drop_pct": drop,
            "vwap_streak": streak,
            "drawdown_pct": drawdown,
            "pnl_pct": pnl,
            "valid_bars": valid_bars,
        },
    )
