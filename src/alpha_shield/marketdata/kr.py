"""코스피 시세 어댑터 — Yahoo `.KS` 심볼 매핑과 토스 국내 시세.

국내 6자리 코드(`005930`)는 Yahoo 에서 `005930.KS`(코스피)·`KQ`(코스닥)로 부른다.
토스 Open API 는 코드를 그대로 받으므로 live 모드에서는 `TossMarketData` 를 그대로 쓴다.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Mapping, Sequence

from ..models import Bar, Quote

LOG = logging.getLogger(__name__)


class YahooKrMarketData:
    """Yahoo 차트 API 로 코스피 시세·일봉·분봉을 가져온다 (종목코드 ↔ `.KS`)."""

    def __init__(self, yahoo, suffix: str = ".KS") -> None:
        self.yahoo = yahoo
        self.suffix = suffix

    def _external(self, symbol: str) -> str:
        if symbol.startswith("^") or "=" in symbol or symbol.endswith(self.suffix):
            return symbol
        return f"{symbol}{self.suffix}"

    def quotes(self, symbols: Sequence[str]) -> Mapping[str, Quote]:
        mapped = {self._external(symbol): symbol for symbol in symbols}
        raw = self.yahoo.quotes(list(mapped)) or {}
        out: dict[str, Quote] = {}
        for external, quote in raw.items():
            code = mapped.get(external)
            if code is None or quote is None:
                continue
            out[code] = Quote(
                symbol=code,
                last_price=quote.last_price,
                timestamp=quote.timestamp,
                currency="KRW",
            )
        return out

    def daily_bars(self, symbol: str, count: int = 250) -> list[Bar]:
        return list(self.yahoo.daily_bars(self._external(symbol), count=count))

    def intraday_bars(self, symbol: str, minutes: int = 400) -> list[Bar]:
        return list(self.yahoo.intraday_bars(self._external(symbol), minutes=minutes))

    def last_daily_close(self, symbol: str):
        return self.yahoo.last_daily_close(self._external(symbol))

    def last_price(self, symbol: str) -> Decimal | None:
        try:
            quote = self.quotes([symbol]).get(symbol)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("코스피 시세 실패 %s: %s", symbol, exc)
            return None
        return None if quote is None else quote.last_price

    def futures_change_pct(self, symbol: str) -> Decimal | None:
        return self.yahoo.futures_change_pct(self._external(symbol))
