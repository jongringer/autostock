"""개장 전 프리·애프터마켓 갭 급락 가드 (`premarket-gap-guard`).

이미 크게 밀린 채로 개장하는 날, 개장 직후 초반 눌림목을 성급하게 줍는 것을 막는다.

- 종목 갭 ≤ `-symbol_gap_block_pct`(기본 -2.5%)  → 그 종목만 개장 후 N분 신규 매수 금지
- QQQ 갭   ≤ `-index_gap_block_pct`(기본 -1.8%) → 전 종목 개장 후 N분 신규 매수 금지

갭은 '프리·애프터 체결가 ÷ 정규장 종가 - 1' 로 계산한다(`ExtendedQuote.change_pct`).
시세를 확인하지 못한 종목은 차단하지 않는다 — 확인 불가 fail-closed 는 기존 NQ·VIX 가드가 맡고,
이 가드는 '본 것이 나쁠 때만' 막는 보조 방어막이다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Mapping

from ..clock import parse_iso, to_et
from ..config import ExtendedGuardConfig
from ..models import ExtendedQuote
from ..numeric import pct4


@dataclass(frozen=True)
class GapGuardState:
    """한 거래일의 프리·애프터 갭 측정 결과."""

    trade_date: date | None = None
    measured_at: datetime | None = None
    index_symbol: str = ""
    index_gap_pct: Decimal | None = None
    index_blocked: bool = False
    symbol_gaps: Mapping[str, Decimal | None] = field(default_factory=dict)
    blocked_symbols: tuple[str, ...] = ()
    session: str = "pre"

    @property
    def active(self) -> bool:
        return self.index_blocked or bool(self.blocked_symbols)

    def blocks(self, symbol: str) -> bool:
        return self.index_blocked or symbol in self.blocked_symbols

    def to_dict(self) -> dict[str, object]:
        return {
            "trade_date": None if self.trade_date is None else self.trade_date.isoformat(),
            "measured_at": None if self.measured_at is None else self.measured_at.isoformat(),
            "index_symbol": self.index_symbol,
            "index_gap_pct": None if self.index_gap_pct is None else str(self.index_gap_pct),
            "index_blocked": self.index_blocked,
            "symbol_gaps": {
                symbol: (None if gap is None else str(gap)) for symbol, gap in self.symbol_gaps.items()
            },
            "blocked_symbols": list(self.blocked_symbols),
            "session": self.session,
        }


def gap_pct(quote: ExtendedQuote | None) -> Decimal | None:
    if quote is None:
        return None
    return quote.change_pct


def evaluate_gap_guard(
    quotes: Mapping[str, ExtendedQuote],
    config: ExtendedGuardConfig,
    *,
    now: datetime,
    trade_date: date,
    session: str = "pre",
) -> GapGuardState:
    """프리·애프터 시세 묶음 → 갭 가드 상태. 값이 없는 종목은 '미확인'으로 남긴다."""
    index_symbol = config.index_symbol.upper()
    index_gap = gap_pct(quotes.get(index_symbol))
    index_blocked = index_gap is not None and index_gap <= -config.index_gap_block_pct
    gaps: dict[str, Decimal | None] = {}
    for symbol, quote in quotes.items():
        gaps[symbol] = gap_pct(quote)
    blocked = tuple(
        sorted(
            symbol
            for symbol, gap in gaps.items()
            if gap is not None and gap <= -config.symbol_gap_block_pct
        )
    )
    return GapGuardState(
        trade_date=trade_date,
        measured_at=to_et(now),
        index_symbol=index_symbol,
        index_gap_pct=index_gap,
        index_blocked=index_blocked,
        symbol_gaps=gaps,
        blocked_symbols=blocked,
        session=session,
    )


def gap_state_from_dict(payload: object) -> GapGuardState | None:
    """저장된 JSON(kv) → 상태. 형식이 어긋나면 None(가드 미적용)."""
    if not isinstance(payload, Mapping) or not payload:
        return None

    def _date(value: object) -> date | None:
        try:
            return None if not value else date.fromisoformat(str(value))
        except ValueError:
            return None

    def _dt(value: object) -> datetime | None:
        try:
            return None if not value else parse_iso(str(value))
        except ValueError:
            return None

    def _dec(value: object) -> Decimal | None:
        try:
            return None if value in (None, "") else Decimal(str(value))
        except Exception:  # noqa: BLE001 - 손상된 kv 는 미적용
            return None

    raw_gaps = payload.get("symbol_gaps")
    gaps: dict[str, Decimal | None] = {}
    if isinstance(raw_gaps, Mapping):
        gaps = {str(symbol): _dec(value) for symbol, value in raw_gaps.items()}
    blocked = payload.get("blocked_symbols")
    return GapGuardState(
        trade_date=_date(payload.get("trade_date")),
        measured_at=_dt(payload.get("measured_at")),
        index_symbol=str(payload.get("index_symbol") or ""),
        index_gap_pct=_dec(payload.get("index_gap_pct")),
        index_blocked=bool(payload.get("index_blocked")),
        symbol_gaps=gaps,
        blocked_symbols=tuple(str(item) for item in (blocked or [])),
        session=str(payload.get("session") or "pre"),
    )


def in_open_block_window(now: datetime, regular_start: datetime | None, minutes: int) -> bool:
    """개장 직후 `minutes` 분 안인가 — 갭 가드가 적용되는 창."""
    if regular_start is None or minutes <= 0:
        return False
    et = to_et(now)
    return regular_start <= et < regular_start + timedelta(minutes=minutes)


def describe_gap(state: GapGuardState, config: ExtendedGuardConfig) -> str:
    """보드·알림용 한 줄 요약."""
    session_label = {"pre": "프리마켓", "post": "애프터마켓", "overnight": "야간"}.get(state.session, "연장시간")
    index = "—" if state.index_gap_pct is None else f"{state.index_gap_pct:+.2f}%"
    if state.index_blocked:
        return (
            f"{session_label} {state.index_symbol} {index} 급락 — 개장 후 "
            f"{config.block_minutes_after_open}분 신규 매수 정지"
        )
    if state.blocked_symbols:
        symbols = ", ".join(state.blocked_symbols[:4]) + ("…" if len(state.blocked_symbols) > 4 else "")
        return (
            f"{session_label} {state.index_symbol} {index} · {symbols} 갭 급락 — "
            f"개장 후 {config.block_minutes_after_open}분 해당 종목 매수 정지"
        )
    return f"{session_label} {state.index_symbol} {index} · 갭 급락 없음"


def gap_thresholds(config: ExtendedGuardConfig) -> dict[str, str]:
    return {
        "symbol_gap_block_pct": str(config.symbol_gap_block_pct),
        "index_gap_block_pct": str(config.index_gap_block_pct),
        "block_minutes_after_open": str(config.block_minutes_after_open),
        "index_symbol": config.index_symbol.upper(),
    }


def pct_str(value: Decimal | None, digits: int = 2) -> str | None:
    if value is None:
        return None
    quantum = Decimal(1).scaleb(-digits)
    return str(pct4(value).quantize(quantum))


__all__ = [
    "GapGuardState",
    "describe_gap",
    "evaluate_gap_guard",
    "gap_pct",
    "gap_state_from_dict",
    "gap_thresholds",
    "in_open_block_window",
    "pct_str",
]
