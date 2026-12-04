"""기술적 지표 — Wilder 스무딩, 전 구간 Decimal.

스펙 기준값:
- ATR(20): Wilder, 초기 20개 TR 평균 후 `(prev*(n-1)+TR)/n`
- RSI(2): Wilder
- SMA(200): 단순이동평균
- RVOL: 최근 5분 거래량 중앙값 ÷ 직전 60분(상위 10% 절사) 평균, 동시호가·전일 봉 제외
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Sequence
from zoneinfo import ZoneInfo

from .clock import ET
from .models import Bar
from .numeric import ZERO, dec, pct4, safe_div

# 마감 동시호가(종가 단일가) 봉 — 거래량이 직전 봉의 수백 배로 튀어 RVOL 을 오염시킨다.
# (시작, 끝) 시각을 그 시장의 현지 시간으로 적는다. 봉 timestamp 가 봉 종료 시각이므로
# 16:00 봉(15:59~16:00)까지 포함한다.
US_AUCTION_WINDOW: tuple[str, str] = ("15:55", "16:00")
KR_AUCTION_WINDOW: tuple[str, str] = ("15:20", "15:30")

# 장 초반 이만큼의 1분봉이 쌓이기 전에는 RVOL 을 계산하지 않는다(일봉 폴백 금지).
MIN_INTRADAY_BARS = 15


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


def vwap_series(bars: Sequence[Bar]) -> list[Decimal | None]:
    """당일 누적 VWAP(거래량 가중 평균 단가) 시계열 — 거래량 0 구간은 직전 값 유지."""
    out: list[Decimal | None] = []
    cum_pv = ZERO
    cum_vol = ZERO
    for bar in bars:
        volume = bar.volume if bar.volume > ZERO else ZERO
        cum_pv += bar.typical * volume
        cum_vol += volume
        out.append(cum_pv / cum_vol if cum_vol > ZERO else None)
    return out


def session_vwap(bars: Sequence[Bar]) -> Decimal | None:
    """당일 VWAP — 봉이 없거나 거래량 합이 0 이면 None(0 나누기 금지)."""
    total_pv = ZERO
    total_vol = ZERO
    for bar in bars:
        if bar.volume <= ZERO:
            continue
        total_pv += bar.typical * bar.volume
        total_vol += bar.volume
    if total_vol <= ZERO:
        return None
    return total_pv / total_vol


def below_vwap_streak(bars: Sequence[Bar], vwap: Decimal | None = None) -> int:
    """최근 봉이 VWAP 아래(종가 기준)로 몇 봉 연속 머물렀는지.

    `vwap` 을 주지 않으면 당일 누적 VWAP 시계열을 쓴다(각 봉 시점의 VWAP).
    """
    if not bars:
        return 0
    series = vwap_series(bars) if vwap is None else [vwap] * len(bars)
    streak = 0
    for bar, line in zip(reversed(bars), reversed(series)):
        if line is None or bar.close >= line:
            break
        streak += 1
    return streak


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


def median(values: Sequence[Decimal]) -> Decimal | None:
    """Decimal 중앙값(짝수 개면 가운데 두 값의 평균)."""
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / Decimal(2)


def _minutes_of_day(value: str) -> int:
    hour, minute = (int(part) for part in value.split(":"))
    return hour * 60 + minute


def _bar_minutes(bar: Bar, tz: ZoneInfo) -> int | None:
    stamp = bar.timestamp
    if stamp is None:
        return None
    local = stamp if stamp.tzinfo is None else stamp.astimezone(tz)
    return local.hour * 60 + local.minute


def current_session_bars(intraday: Sequence[Bar], *, max_gap_minutes: int = 30) -> list[Bar]:
    """마지막 봉에서 거꾸로 이어진 한 세션의 1분봉만 남긴다.

    피드가 1.5세션(최대 600봉)을 주더라도 전일 오후 봉이 오늘의 고점·거래량 기준에
    섞이지 않게 한다. 세션 경계(밤사이·주말)는 `max_gap_minutes` 공백으로 끊긴다.
    """
    if not intraday:
        return []
    ordered = sorted(intraday, key=lambda bar: bar.timestamp)
    run = [ordered[-1]]
    limit = timedelta(minutes=max_gap_minutes)
    for bar in reversed(ordered[:-1]):
        if run[-1].timestamp - bar.timestamp > limit:
            break
        run.append(bar)
    run.reverse()
    return run


def regular_session_bars(
    bars: Sequence[Bar],
    *,
    auction_window: tuple[str, str] | None = US_AUCTION_WINDOW,
    bar_tz: ZoneInfo = ET,
) -> list[Bar]:
    """마감 동시호가 구간(`auction_window`, 현지 시각 기준 양끝 포함) 봉을 제외한다."""
    if auction_window is None:
        return list(bars)
    start = _minutes_of_day(auction_window[0])
    end = _minutes_of_day(auction_window[1])
    out: list[Bar] = []
    for bar in bars:
        minutes = _bar_minutes(bar, bar_tz)
        if minutes is not None and start <= minutes <= end:
            continue
        out.append(bar)
    return out


def today_regular_bars(
    intraday: Sequence[Bar],
    *,
    session_date=None,
    open_hhmm: str = "09:30",
    close_hhmm: str = "16:00",
    bar_tz: ZoneInfo = ET,
    max_gap_minutes: int = 30,
) -> list[Bar]:
    """오늘 정규장 1분봉만 분리한다 — 전일 봉·프리/애프터/야간 봉이 HOD·VWAP에 섞이지 않게 한다."""
    if not intraday:
        return []
    ordered = sorted(intraday, key=lambda item: item.timestamp)

    def _bar_date(bar: Bar):
        if bar.timestamp is None:
            return None
        return bar.timestamp.astimezone(bar_tz).date() if bar.timestamp.tzinfo is not None else bar.timestamp.date()

    target_date = session_date if session_date is not None else _bar_date(ordered[-1])
    if target_date is None:
        return []
    day_bars = [bar for bar in ordered if _bar_date(bar) == target_date]
    if not day_bars:
        return []
    open_min = _minutes_of_day(open_hhmm)
    close_min = _minutes_of_day(close_hhmm)
    reg = [
        bar
        for bar in day_bars
        if (m := _bar_minutes(bar, bar_tz)) is not None and open_min <= m <= close_min
    ]
    return reg if reg else day_bars


def volume_metrics(
    daily: Sequence[Bar],
    intraday: Sequence[Bar],
    last_price: Decimal,
    *,
    bucket_bars: int = 5,
    lookback_bars: int = 60,
    min_intraday_bars: int = MIN_INTRADAY_BARS,
    auction_window: tuple[str, str] | None = US_AUCTION_WINDOW,
    bar_tz: ZoneInfo = ET,
    max_gap_minutes: int = 30,
) -> tuple[Decimal | None, Decimal | None]:
    """(상대거래량 배수 RVOL, 최근 구간 등락률 %) 산출.

    - 최근 `bucket_bars`(5분) 거래량의 **중앙값**을 직전 `lookback_bars`(60분, 상위 10% 절사)
      평균과 비교한다. 평균 대신 중앙값을 쓰는 이유는 1분 스파이크 한 봉(수백 배)이
      가짜 돌파·투매 신호를 만들지 않게 하기 위해서다.
    - 오늘 세션 봉이 `min_intraday_bars`(15개) 미만이면 RVOL 을 계산하지 않는다(`None`).
      장 초반의 일봉 부분거래량 폴백(0.03~0.16x)은 착시라 폐기했다.
    - 마감 동시호가 봉(`auction_window`)과 전일 세션 봉은 분자·분모 모두에서 제외한다.
    - 거래량이 0(미제공)이면 `(None, surge_pct)` 를 돌려주어 기존 가격·RSI 규칙만 동작하게 한다.
    """
    session = current_session_bars(intraday, max_gap_minutes=max_gap_minutes)
    regular = regular_session_bars(session, auction_window=auction_window, bar_tz=bar_tz)
    window = regular or session

    surge: Decimal | None = None
    if window and bucket_bars > 0:
        recent = window[-bucket_bars:]
        if recent[0].open > ZERO and last_price > ZERO:
            surge = pct4((last_price - recent[0].open) / recent[0].open * Decimal(100))
    if surge is None and len(daily) >= 2 and daily[-2].close > ZERO and last_price > ZERO:
        surge = pct4((last_price - daily[-2].close) / daily[-2].close * Decimal(100))

    rvol: Decimal | None = None
    if bucket_bars > 0 and len(regular) >= max(min_intraday_bars, bucket_bars + 1):
        recent = regular[-bucket_bars:]
        recent_vol = median([bar.volume for bar in recent if bar.volume > ZERO])
        prior = regular[:-bucket_bars][-lookback_bars:]
        prior_vols = sorted(bar.volume for bar in prior if bar.volume > ZERO)
        if recent_vol is not None and recent_vol > ZERO and len(prior_vols) >= 10:
            trimmed = prior_vols[: max(1, int(len(prior_vols) * 0.9))]
            base_vol = sum(trimmed, ZERO) / Decimal(len(trimmed))
            if base_vol > ZERO:
                rvol = pct4(recent_vol / base_vol)

    return rvol, surge


def live_closes(
    daily: Sequence[Bar],
    last_price: Decimal | None,
    today=None,
    *,
    bar_tz: ZoneInfo = ET,
) -> tuple[list[Decimal], Decimal | None]:
    """당일 일봉 종가를 실시간 현재가로 동기화하고 전일 종가 대비 당일 등락률(%)을 돌려준다."""
    closes = [bar.close for bar in daily]
    if not daily or last_price is None or last_price <= ZERO:
        return closes, None
    last_ts = daily[-1].timestamp
    if last_ts is not None:
        last_bar_date = last_ts.astimezone(bar_tz).date() if last_ts.tzinfo is not None else last_ts.date()
    else:
        last_bar_date = None
    if today is not None and last_bar_date == today:
        closes[-1] = last_price
        prev_close = daily[-2].close if len(daily) >= 2 else None
    else:
        prev_close = daily[-1].close
    if prev_close is None or prev_close <= ZERO:
        return closes, None
    return closes, pct4((last_price - prev_close) / prev_close * Decimal(100))
