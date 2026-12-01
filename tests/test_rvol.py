"""RVOL 산식 단위 테스트 — 중앙값·장 초반 미적용·마감 동시호가 제외·세션 경계.

2026-12-01 진단(autostock-diag/진단보고서-2026-12-01.md)에서 확인된 착시:
- 1분 스파이크 한 봉이 최근 5분 평균을 60~116배로 만들었다.
- 장 초반(분봉 5개)에 일봉 부분거래량 폴백이 0.03~0.16x 를 냈다.
- 15:59 종가 동시호가 봉이 섞여 4~8x 가 떴다.
"""

import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from helpers import Bar, d, et

from alpha_shield.clock import ET, KST
from alpha_shield.indicators import (
    KR_AUCTION_WINDOW,
    MIN_INTRADAY_BARS,
    current_session_bars,
    median,
    regular_session_bars,
    volume_metrics,
)


def make_bars(start: datetime, volumes, *, price="100") -> list[Bar]:
    bars: list[Bar] = []
    value = d(price)
    for idx, volume in enumerate(volumes):
        bars.append(
            Bar(
                timestamp=start + timedelta(minutes=idx),
                open=value,
                high=value,
                low=value,
                close=value,
                volume=d(volume),
            )
        )
    return bars


class MedianTests(unittest.TestCase):
    def test_median_odd_and_even(self):
        self.assertEqual(median([d("1"), d("5"), d("3")]), d("3"))
        self.assertEqual(median([d("1"), d("4"), d("2"), d("6")]), d("3"))
        self.assertIsNone(median([]))


class VolumeMetricsTests(unittest.TestCase):
    def test_single_minute_spike_is_ignored_by_median(self):
        bars = make_bars(et(2026, 12, 1, 10, 0), [1000] * 60)
        bars += make_bars(et(2026, 12, 1, 11, 0), [1000, 1000, 1000, 1000, 400_000])

        rvol, _ = volume_metrics([], bars, d("100"))

        # 평균이었다면 80x — 중앙값은 1.0x
        self.assertEqual(rvol, d("1"))

    def test_early_session_returns_none_without_daily_fallback(self):
        daily = make_bars(et(2026, 11, 1, 0, 0), [1_000_000] * 40)
        daily[-1] = Bar(
            timestamp=et(2026, 12, 1, 0, 0),
            open=d("100"),
            high=d("100"),
            low=d("100"),
            close=d("100"),
            volume=d("120_000".replace("_", "")),
        )
        early = make_bars(et(2026, 12, 1, 9, 31), [100_000] * 10)

        rvol, surge = volume_metrics(daily, early, d("100"))

        self.assertIsNone(rvol)  # 15봉 미만 → 게이트 미적용
        self.assertEqual(surge, d("0"))

        # 15봉이 차면 그때부터 계산한다
        enough = make_bars(et(2026, 12, 1, 9, 31), [1000] * 15)
        rvol2, _ = volume_metrics([], enough, d("100"))
        self.assertEqual(rvol2, d("1"))

    def test_min_intraday_bars_is_15(self):
        self.assertEqual(MIN_INTRADAY_BARS, 15)
        bars = make_bars(et(2026, 12, 1, 9, 31), [1000] * (MIN_INTRADAY_BARS - 1))
        self.assertIsNone(volume_metrics([], bars, d("100"))[0])

    def test_closing_auction_bar_is_excluded(self):
        # 10:00~15:59 1분봉: 정상 1000주, 마지막 5봉(15:55~15:59)은 동시호가 3,598,110주
        volumes = [1000] * 355 + [3_598_110] * 5
        bars = make_bars(et(2026, 12, 1, 10, 0), volumes)
        bars.append(
            Bar(
                timestamp=et(2026, 12, 1, 16, 0),
                open=d("100"),
                high=d("100"),
                low=d("100"),
                close=d("100"),
                volume=d("0"),
            )
        )

        rvol, _ = volume_metrics([], bars, d("100"))
        raw_rvol, _ = volume_metrics([], bars, d("100"), auction_window=None)

        self.assertEqual(rvol, d("1"))  # 착시 제거
        self.assertGreater(raw_rvol, d("100"))  # 제외하지 않으면 수백 배

    def test_previous_session_bars_do_not_pollute_base(self):
        yesterday = make_bars(et(2026, 11, 30, 15, 30), [500_000] * 30)
        today = make_bars(et(2026, 12, 1, 9, 31), [1000] * 15)

        self.assertEqual(len(current_session_bars(yesterday + today)), 15)
        rvol, _ = volume_metrics([], yesterday + today, d("100"))
        self.assertEqual(rvol, d("1"))

    def test_korean_closing_auction_window(self):
        # 국장 마감 동시호가 15:20~15:30 KST (정규 15:20 종료)
        volumes = [1000] * 300 + [2_000_000] * 10
        bars = make_bars(datetime(2026, 12, 1, 10, 20, tzinfo=KST), volumes)

        rvol, _ = volume_metrics([], bars, d("100"), auction_window=KR_AUCTION_WINDOW, bar_tz=KST)
        raw, _ = volume_metrics([], bars, d("100"), auction_window=None, bar_tz=KST)

        self.assertEqual(rvol, d("1"))
        self.assertGreater(raw, d("100"))

    def test_regular_session_bars_keep_et_window_by_default(self):
        bars = make_bars(et(2026, 12, 1, 15, 50), [1000] * 11)  # 15:50~16:00
        kept = regular_session_bars(bars)
        self.assertEqual([bar.timestamp.hour * 60 + bar.timestamp.minute for bar in kept], [950, 951, 952, 953, 954])

    def test_unknown_volume_returns_none(self):
        bars = make_bars(et(2026, 12, 1, 10, 0), [0] * 30)
        rvol, _ = volume_metrics([], bars, d("100"))
        self.assertIsNone(rvol)

    def test_zone_conversion_of_utc_bars(self):
        # 오프셋이 UTC 인 봉도 ET 로 변환해 동시호가를 가려낸다 (15:55 ET = 20:55 UTC)
        utc = ZoneInfo("UTC")
        bars = make_bars(datetime(2026, 12, 1, 15, 0, tzinfo=utc), [1000] * 60)
        bars.append(
            Bar(
                timestamp=datetime(2026, 12, 1, 20, 59, tzinfo=utc),
                open=d("100"),
                high=d("100"),
                low=d("100"),
                close=d("100"),
                volume=d("5_000_000".replace("_", "")),
            )
        )
        kept = regular_session_bars(bars)
        self.assertNotIn(bars[-1], kept)


if __name__ == "__main__":
    unittest.main()
