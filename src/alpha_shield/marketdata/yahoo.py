"""Yahoo Finance 차트 API — NQ 선물·VIX·일봉·1분봉.

비공식 엔드포인트이므로:
- User-Agent 필수, 호출 간 최소 간격(1초), 재시도 3회, 응답 캐시
- 3회 연속 실패는 예외로 올려 가드가 매수를 멈추게 한다(fail-closed)
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Sequence

from ..cache import TTLCache
from ..clock import ET, to_et
from ..models import Bar, ExtendedQuote, Quote
from ..net import HttpResponse, HttpTransport, TransportError, UrllibTransport
from ..numeric import dec, pct4

LOG = logging.getLogger(__name__)

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"


def _epoch(value: object) -> datetime | None:
    """Yahoo 의 epoch 초 → ET 시각. 값이 없거나 이상하면 None."""
    try:
        if value in (None, ""):
            return None
        return datetime.fromtimestamp(int(value), tz=ET)
    except (TypeError, ValueError, OSError):
        return None


def _dec_or_none(value: object) -> Decimal | None:
    try:
        return None if value is None or value == "" else dec(value)
    except (InvalidOperation, TypeError, ValueError):
        return None


def parse_extended_quote(
    symbol: str,
    meta: Mapping[str, Any],
    bars: Sequence[Bar],
    now: datetime,
    *,
    force_session: str = "",
    max_age_hours: float = 12.0,
    source: str = "yahoo",
) -> ExtendedQuote:
    """차트 meta + 1분봉(includePrePost) 에서 프리·애프터·야간 시세와 갭을 뽑는다.

    - 프리마켓 갭 기준 = 직전 정규장 종가(`chartPreviousClose`/`previousClose`)
    - 애프터·야간 갭 기준 = 당일 정규장 종가(정규장 안 마지막 봉)
    - 정규장 안에서는 표시하지 않는다(`session=""`) — 화면은 정규장 등락률을 쓴다
    - `force_session="pre"` 는 개장 직후 갭 가드가 그날 프리마켓 갭을 다시 읽을 때 쓴다
    - 마지막 체결이 `max_age_hours` 보다 오래되면 `stale=True` 로 값을 비운다
      (휴장일·주말에 지난 세션 프리/애프터를 오늘 값으로 오인하지 않게)
    """
    now_et = to_et(now)
    periods = meta.get("currentTradingPeriod") or {}
    regular = periods.get("regular") or {}
    pre_period = periods.get("pre") or {}
    post_period = periods.get("post") or {}
    regular_start = _epoch(regular.get("start"))
    regular_end = _epoch(regular.get("end"))
    pre_start = _epoch(pre_period.get("start"))
    post_end = _epoch(post_period.get("end"))
    previous_close = _dec_or_none(meta.get("chartPreviousClose")) or _dec_or_none(meta.get("previousClose"))
    if regular_start is None or regular_end is None:
        return ExtendedQuote(symbol=symbol, source=source)

    regular_bars = [bar for bar in bars if regular_start <= bar.timestamp < regular_end]
    pre_bars = [
        bar
        for bar in bars
        if bar.timestamp < regular_start and (pre_start is None or bar.timestamp >= pre_start)
    ]
    post_bars = [bar for bar in bars if bar.timestamp >= regular_end]
    regular_close = regular_bars[-1].close if regular_bars else _dec_or_none(meta.get("regularMarketPrice"))

    if force_session == "pre":
        session, chosen, reference = "pre", (pre_bars[-1] if pre_bars else None), previous_close
    elif now_et < regular_start:
        session, chosen, reference = "pre", (pre_bars[-1] if pre_bars else None), previous_close
    elif now_et < regular_end:
        return ExtendedQuote(symbol=symbol, source=source)
    else:
        chosen = post_bars[-1] if post_bars else None
        session = "post"
        if chosen is not None and post_end is not None and chosen.timestamp >= post_end:
            session = "overnight"
        reference = regular_close

    if chosen is None:
        return ExtendedQuote(symbol=symbol, session=session, reference_close=reference, source=source)
    age_hours = (now_et - chosen.timestamp).total_seconds() / 3600
    if age_hours > max_age_hours:
        return ExtendedQuote(
            symbol=symbol,
            session="",
            reference_close=reference,
            at=chosen.timestamp,
            source=source,
            stale=True,
        )
    return ExtendedQuote(
        symbol=symbol,
        session=session,
        price=chosen.close,
        reference_close=reference,
        at=chosen.timestamp,
        source=source,
    )


class YahooError(RuntimeError):
    pass


class YahooMarketData:
    def __init__(
        self,
        transport: HttpTransport | None = None,
        *,
        min_interval: float = 1.0,
        cache: TTLCache | None = None,
        sleep=time.sleep,
        clock=None,
        extended_max_age_hours: float = 12.0,
    ) -> None:
        self.transport = transport or UrllibTransport()
        self.min_interval = min_interval
        self.extended_max_age_hours = float(extended_max_age_hours)
        self.cache = cache if cache is not None else TTLCache()
        self._sleep = sleep
        self._clock = clock or (lambda: datetime.now(tz=ET))
        self._last_call = 0.0

    # ------------------------------------------------------------------ 내부
    def _throttle(self) -> None:
        now = time.monotonic()
        wait = self.min_interval - (now - self._last_call)
        if wait > 0:
            self._sleep(wait)
        self._last_call = time.monotonic()

    def _chart(
        self,
        symbol: str,
        range_: str,
        interval: str,
        ttl: float,
        *,
        include_prepost: bool = False,
    ) -> Mapping[str, Any]:
        key = f"chart:{symbol}:{range_}:{interval}:{'pp' if include_prepost else 'rg'}"
        cached = self.cache.get(key)
        if cached is not None:
            return cached
        self._throttle()
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                response: HttpResponse = self.transport.request(
                    "GET",
                    CHART_URL.format(symbol=symbol),
                    params={
                        "range": range_,
                        "interval": interval,
                        "includePrePost": "true" if include_prepost else "false",
                    },
                    headers={"Accept": "application/json"},
                )
            except TransportError as exc:
                last_error = exc
                self._sleep(min(8.0, 2 ** attempt))
                continue
            if response.ok:
                payload = response.json() or {}
                result = ((payload.get("chart") or {}).get("result") or [None])[0]
                if not result:
                    last_error = YahooError(f"{symbol}: empty chart result")
                    break
                self.cache.set(key, result, ttl)
                return result
            if response.status in (429, 500, 502, 503, 504):
                self._sleep(min(8.0, 2 ** attempt))
                last_error = YahooError(f"{symbol}: HTTP {response.status}")
                continue
            raise YahooError(f"{symbol}: HTTP {response.status}")
        raise YahooError(f"{symbol} 차트 조회 실패: {last_error}")

    @staticmethod
    def _timestamp(epoch: int) -> datetime:
        # 차트 timestamps 는 UTC epoch — ET 로 표기한다.
        return datetime.fromtimestamp(epoch, tz=ET)

    @staticmethod
    def _price(value: object) -> Decimal:
        """Yahoo 는 float 을 준다 — 표시·계산 잡음을 줄이려 소수 4자리로 정리한다."""
        return dec(value).quantize(Decimal("0.0001"))

    def _bars(self, symbol: str, range_: str, interval: str, ttl: float) -> list[Bar]:
        return self._bars_from_result(self._chart(symbol, range_, interval, ttl))

    def _bars_from_result(self, result: Mapping[str, Any]) -> list[Bar]:
        timestamps = result.get("timestamp") or []
        quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
        opens = quote.get("open") or []
        highs = quote.get("high") or []
        lows = quote.get("low") or []
        closes = quote.get("close") or []
        volumes = quote.get("volume") or []
        bars: list[Bar] = []
        for index, epoch in enumerate(timestamps):
            try:
                close = closes[index]
                if close is None:
                    continue
                bar = Bar(
                    timestamp=self._timestamp(epoch),
                    open=self._price(opens[index] if opens[index] is not None else close),
                    high=self._price(highs[index] if highs[index] is not None else close),
                    low=self._price(lows[index] if lows[index] is not None else close),
                    close=self._price(close),
                    volume=dec(volumes[index] if index < len(volumes) and volumes[index] is not None else 0),
                )
            except (IndexError, TypeError, ValueError):
                continue
            bars.append(bar)
        bars.sort(key=lambda item: item.timestamp)
        return bars

    # ------------------------------------------------------------------ 인터페이스
    def extended_quotes(
        self,
        symbols: Sequence[str],
        *,
        session: str = "auto",
        max_age_hours: float | None = None,
    ) -> Mapping[str, ExtendedQuote]:
        """프리·애프터·야간 시세 — 정규장 종가 대비 갭 포함. 종목별 1회 차트 호출."""
        age_limit = self.extended_max_age_hours if max_age_hours is None else float(max_age_hours)
        force = session if session in ("pre", "post") else ""
        out: dict[str, ExtendedQuote] = {}
        for symbol in symbols:
            try:
                result = self._chart(symbol, "1d", "1m", ttl=60, include_prepost=True)
                quote = parse_extended_quote(
                    symbol,
                    result.get("meta") or {},
                    self._bars_from_result(result),
                    self._clock(),
                    force_session=force,
                    max_age_hours=age_limit,
                )
            except YahooError as exc:
                LOG.warning("Yahoo 프리/애프터 시세 실패 %s: %s", symbol, exc)
                continue
            out[symbol] = quote
        return out

    def quotes(self, symbols: Sequence[str]) -> Mapping[str, Quote]:
        out: dict[str, Quote] = {}
        for symbol in symbols:
            try:
                bars = self._bars(symbol, "1d", "1m", ttl=60)
            except YahooError as exc:
                LOG.warning("Yahoo 시세 실패 %s: %s", symbol, exc)
                continue
            if not bars:
                continue
            last = bars[-1]
            out[symbol] = Quote(symbol=symbol, last_price=last.close, timestamp=last.timestamp)
        return out

    def daily_bars(self, symbol: str, count: int = 250) -> list[Bar]:
        bars = self._bars(symbol, "2y", "1d", ttl=900)
        return bars[-count:]

    def intraday_bars(self, symbol: str, minutes: int = 390) -> list[Bar]:
        bars = self._bars(symbol, "1d", "1m", ttl=60)
        return bars[-minutes:]

    def futures_change_pct(self, symbol: str) -> Decimal | None:
        result = self._chart(symbol, "1d", "5m", ttl=60)
        meta = result.get("meta") or {}
        previous = meta.get("chartPreviousClose") or meta.get("previousClose")
        bars = self._bars(symbol, "1d", "5m", ttl=60)
        if not bars or previous in (None, 0):
            return None
        last = bars[-1].close
        change = (last - dec(previous)) / dec(previous) * Decimal(100)
        return pct4(change)

    def last_daily_close(self, symbol: str):
        bars = self._bars(symbol, "1mo", "1d", ttl=300)
        if not bars:
            return None
        last = bars[-1]
        return last.close, last.timestamp

    def last_price(self, symbol: str) -> Decimal | None:
        """장중이면 장중 최근값, 아니면 최근 일봉 종가. VIX 급등 판정용."""
        try:
            bars = self._bars(symbol, "1d", "5m", ttl=60)
        except YahooError:
            bars = []
        if bars:
            return bars[-1].close
        daily = self.last_daily_close(symbol)
        return None if daily is None else daily[0]
