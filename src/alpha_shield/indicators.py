"""기술적 지표 — Wilder 스무딩, 전 구간 Decimal.

스펙 기준값:
- ATR(20): Wilder, 초기 20개 TR 평균 후 `(prev*(n-1)+TR)/n`
- RSI(2): Wilder
- SMA(200): 단순이동평균
"""

from __future__ import annotations

from decimal import Decimal
from typing import Sequence

from .models import Bar
from .numeric import ZERO, dec, pct4, safe_div


def sma(values: Sequence[Decimal], period: int) -> Decimal | None:
    if period <= 0:
        raise ValueError("period must be positive")
    if len(values) < period:
        return None
    window = values[-period:]
    return sum(window, ZERO) / Decimal(period)


def sma_series(values: Sequence[Decimal], period: int) -> list[Decimal | None]:
    out: list[Decimal | None] = []
    running = ZERO
    for index, value in enumerate(values):
        running += value
        if index >= period:
            running -= values[index - period]
        out.append(running / Decimal(period) if index >= period - 1 else None)
    return out


def true_ranges(bars: Sequence[Bar]) -> list[Decimal]:
    """TR = max(high-low, |high-prev_close|, |low-prev_close|). 첫 봉은 high-low."""
    if not bars:
        return []
    ranges: list[Decimal] = []
    previous_close = bars[0].close
    for index, bar in enumerate(bars):
        if index == 0:
            ranges.append(bar.high - bar.low)
        else:
            ranges.append(max(bar.high - bar.low, abs(bar.high - previous_close), abs(bar.low - previous_close)))
        previous_close = bar.close
    return ranges


def wilder_atr(bars: Sequence[Bar], period: int = 20) -> Decimal | None:
    """Wilder ATR. bars 는 오래된 -> 최신 순."""
    if period <= 0:
        raise ValueError("period must be positive")
    if len(bars) < period:
        return None
    ranges = true_ranges(bars)
    atr = sum(ranges[:period], ZERO) / Decimal(period)
    for value in ranges[period:]:
        atr = (atr * Decimal(period - 1) + value) / Decimal(period)
    return atr


def atr_pct(bars: Sequence[Bar], period: int = 20) -> Decimal | None:
    """ATR / 최신 종가 x 100."""
    atr = wilder_atr(bars, period)
    if atr is None or not bars:
        return None
    close = bars[-1].close
    if close <= ZERO:
        return None
    return pct4(atr / close * Decimal(100))


def wilder_rsi(closes: Sequence[Decimal], period: int = 2) -> Decimal | None:
    """Wilder RSI. closes 는 오래된 -> 최신 순. period+1 개 이상 필요."""
    if period <= 0:
        raise ValueError("period must be positive")
    if len(closes) < period + 1:
        return None
    gains = ZERO
    losses = ZERO
    for index in range(1, period + 1):
        change = closes[index] - closes[index - 1]
        if change > ZERO:
            gains += change
        else:
            losses += -change
    avg_gain = gains / Decimal(period)
    avg_loss = losses / Decimal(period)
    for index in range(period + 1, len(closes)):
        change = closes[index] - closes[index - 1]
        gain = change if change > ZERO else ZERO
        loss = -change if change < ZERO else ZERO
        avg_gain = (avg_gain * Decimal(period - 1) + gain) / Decimal(period)
        avg_loss = (avg_loss * Decimal(period - 1) + loss) / Decimal(period)
    if avg_loss == ZERO:
        return Decimal("100") if avg_gain > ZERO else Decimal("50")
    rs = safe_div(avg_gain, avg_loss)
    if rs is None:  # pragma: no cover - avg_loss != 0 이므로 도달하지 않음
        return None
    return pct4(Decimal(100) - (Decimal(100) / (Decimal(1) + rs)))


def robust_intraday_high(
    bars: Sequence[Bar],
    *,
    spike_ratio: Decimal = Decimal("1.15"),
    enabled: bool = True,
) -> Decimal | None:
    """장중 고점(HOD) — 1분봉 이상 체결 필터.

    토스 미국 1분봉은 장외·특수 체결을 걸러내지 않는다. 한 봉의 high 가
    같은 세션 봉들의 high 중앙값의 `spike_ratio` 배를 넘으면 이상치로 보고
    그 봉은 max(open, close) 로 대체한다. 필터 후 HOD 를 돌려준다.
    """
    if not bars:
        return None
    highs = sorted(bar.high for bar in bars)
    median = highs[len(highs) // 2]
    limit = median * spike_ratio if median > ZERO else None
    hod = ZERO
    for bar in bars:
        high = bar.high
        if enabled and limit is not None and high > limit:
            high = max(bar.open, bar.close)
        if high > hod:
            hod = high
    return hod if hod > ZERO else None


def bollinger_band_width(closes: Sequence[Decimal], period: int = 20) -> Decimal | None:
    """(선택 지표) 볼린저 밴드 폭 — 진단 로그용."""
    if len(closes) < period:
        return None
    window = closes[-period:]
    mean = sum(window, ZERO) / Decimal(period)
    if mean == ZERO:
        return None
    variance = sum(((value - mean) ** 2 for value in window), ZERO) / Decimal(period)
    std = variance.sqrt()
    return pct4((std * Decimal(4)) / mean * Decimal(100))


def decimal_series(values: Sequence[object]) -> list[Decimal]:
    return [dec(value) for value in values]


def volume_metrics(
    daily: Sequence[Bar],
    intraday: Sequence[Bar],
    last_price: Decimal,
    *,
    period: int = 20,
    bucket_bars: int = 5,
    lookback_bars: int = 60,
) -> tuple[Decimal | None, Decimal | None]:
    """(상대거래량 배수 RVOL, 최근 구간 등락률 %) 산출.

    - 장중 1분봉 거래량이 충분하면 최근 `bucket_bars`(5분) 평균 거래량을 직전 `lookback_bars`(60분,
      상위 10% 개장 스파이크 제외) 평균 거래량과 비교한다.
    - 분봉 거래량이 없거나 부족하면 최근 일봉 거래량을 직전 `period`(20일) 평균 거래량과 비교한다.
    - 거래량이 0(미제공)이면 `(None, surge_pct)` 를 돌려주어 기존 가격·RSI 규칙만 동작하게 한다.
    """
    intraday_rvol: Decimal | None = None
    intraday_surge: Decimal | None = None

    if intraday and bucket_bars > 0:
        recent = intraday[-bucket_bars:]
        if recent[0].open > ZERO and last_price > ZERO:
            intraday_surge = pct4((last_price - recent[0].open) / recent[0].open * Decimal(100))
        prior = intraday[-(bucket_bars + lookback_bars) : -bucket_bars]
        prior_vols = sorted(bar.volume for bar in prior if bar.volume > ZERO)
        recent_vol = sum((bar.volume for bar in recent), ZERO) / Decimal(len(recent))
        if len(prior_vols) >= 10 and recent_vol > ZERO:
            trim_count = max(1, int(len(prior_vols) * 0.9))
            trimmed = prior_vols[:trim_count]
            base_vol = sum(trimmed, ZERO) / Decimal(len(trimmed))
            if base_vol > ZERO:
                intraday_rvol = pct4(recent_vol / base_vol)

    daily_rvol: Decimal | None = None
    daily_surge: Decimal | None = None
    if len(daily) >= 2 and daily[-2].close > ZERO and last_price > ZERO:
        daily_surge = pct4((last_price - daily[-2].close) / daily[-2].close * Decimal(100))
    if intraday_rvol is None and len(daily) >= 6:
        prior_daily = [bar.volume for bar in daily[-(period + 1) : -1] if bar.volume > ZERO]
        latest_vol = daily[-1].volume
        if len(prior_daily) >= 5 and latest_vol > ZERO:
            avg_daily = sum(prior_daily, ZERO) / Decimal(len(prior_daily))
            if avg_daily > ZERO:
                daily_rvol = pct4(latest_vol / avg_daily)

    rvol = intraday_rvol if intraday_rvol is not None else daily_rvol
    surge = intraday_surge if intraday_surge is not None else daily_surge
    return rvol, surge


def live_closes(
    daily: Sequence[Bar],
    last_price: Decimal | None,
    today=None,
) -> tuple[list[Decimal], Decimal | None]:
    """당일 일봉 종가를 실시간 현재가로 동기화하고 전일 종가 대비 당일 등락률(%)을 돌려준다."""
    closes = [bar.close for bar in daily]
    if not daily or last_price is None or last_price <= ZERO:
        return closes, None
    last_ts = daily[-1].timestamp
    last_bar_date = last_ts.date() if last_ts is not None else None
    if today is not None and last_bar_date == today:
        closes[-1] = last_price
        prev_close = daily[-2].close if len(daily) >= 2 else None
    else:
        prev_close = daily[-1].close
    if prev_close is None or prev_close <= ZERO:
        return closes, None
    return closes, pct4((last_price - prev_close) / prev_close * Decimal(100))
