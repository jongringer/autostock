import unittest
from datetime import date
from decimal import Decimal
from zoneinfo import ZoneInfo

from helpers import ROOT, d, et

from alpha_shield.config import load_strategy
from alpha_shield.indicators import live_closes, volume_metrics
from alpha_shield.models import Bar, Position
from alpha_shield.strategy.entry import (
    SymbolInputs,
    breakout_window_open,
    drawdown_from_high,
    entry_threshold_pct,
    evaluate_add,
    evaluate_entry,
)


class EntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        strategy = load_strategy(ROOT / "config" / "strategy.yaml")
        cls.entry = strategy.entry
        cls.add = strategy.add
        cls.universe = strategy.universe

    def inputs(self, **overrides):
        base = dict(
            symbol="NVDA",
            last_price=d("96.00"),
            hod=d("100.50"),
            rsi2=d("8.00"),
            atr_pct=d("2.00"),
            sma200=d("90.00"),
        )
        base.update(overrides)
        return SymbolInputs(**base)

    # ------------------------------------------------------------------ 진입
    def test_entry_passes_all_conditions(self):
        evaluation = evaluate_entry(self.inputs(), self.entry, self.universe)
        self.assertTrue(evaluation.allowed, evaluation.reasons)
        self.assertEqual(evaluation.threshold_pct, d("0.80"))
        self.assertEqual(evaluation.drawdown_pct, d("-4.4776"))
        # score = 1.5 x min(4.4776 / 0.80, 2.5) — 낙폭 비율 2.5배 상한 캡
        self.assertEqual(evaluation.score, d("3.75"))

    def test_entry_blocked_without_enough_dip(self):
        evaluation = evaluate_entry(self.inputs(last_price=d("100.00"), hod=d("100.50")), self.entry, self.universe)
        self.assertFalse(evaluation.allowed)
        self.assertEqual(evaluation.reason, "no-dip")

    def test_rsi_too_high_blocks(self):
        evaluation = evaluate_entry(self.inputs(rsi2=d("30.01")), self.entry, self.universe)
        self.assertFalse(evaluation.allowed)
        self.assertIn("rsi-too-high", evaluation.reasons)

    def test_chase_block_at_70(self):
        evaluation = evaluate_entry(self.inputs(rsi2=d("70.00"), last_price=d("96")), self.entry, self.universe)
        self.assertFalse(evaluation.allowed)
        self.assertIn("chase-block", evaluation.reasons)

    def test_reason_priority_no_dip_before_chase_block(self):
        """낙폭이 모자란 종목은 RSI 95여도 '눌림 부족'이 1순위 사유로 보인다."""
        evaluation = evaluate_entry(
            self.inputs(rsi2=d("95.00"), last_price=d("100.00"), hod=d("100.50")),
            self.entry,
            self.universe,
        )
        self.assertFalse(evaluation.allowed)
        self.assertEqual(evaluation.reason, "no-dip")
        self.assertIn("chase-block", evaluation.reasons)

    def test_reason_priority_chase_block_when_dip_is_enough(self):
        """눌림은 충분한데 RSI 가 70 이상이면 V자 반등 추격이라 '추격 차단'이 1순위다."""
        evaluation = evaluate_entry(
            self.inputs(rsi2=d("95.00"), last_price=d("96.00")), self.entry, self.universe
        )
        self.assertEqual(evaluation.reason, "chase-block")

    def test_rsi_max_is_30(self):
        """2026-12-03 완화 — RSI(2) 상한 20 → 30."""
        self.assertEqual(self.entry.rsi_max, d("30"))
        ok = evaluate_entry(self.inputs(rsi2=d("28.00"), last_price=d("96.00")), self.entry, self.universe)
        self.assertTrue(ok.allowed, ok.reasons)
        blocked = evaluate_entry(self.inputs(rsi2=d("30.01"), last_price=d("96.00")), self.entry, self.universe)
        self.assertFalse(blocked.allowed)
        self.assertIn("rsi-too-high", blocked.reasons)

    def test_sma_floor_is_0_90(self):
        """2026-12-03 완화 — SMA200 하한 0.95 → 0.90."""
        self.assertEqual(self.entry.sma_floor_ratio, d("0.90"))
        # SMA200 110 → 하한 99. 저가 96 은 여전히 미달
        below = evaluate_entry(self.inputs(sma200=d("110.00")), self.entry, self.universe)
        self.assertIn("below-sma-floor", below.reasons)
        # 예전 0.95 기준(104.5)에는 걸렸을 102 는 이제 통과 구간(99) 안이다.
        inside = evaluate_entry(
            self.inputs(sma200=d("110.00"), last_price=d("102.00"), hod=d("107.00")),
            self.entry,
            self.universe,
        )
        self.assertNotIn("below-sma-floor", inside.reasons)

    def test_atr_drawdown_multiple_is_0_40(self):
        """2026-12-03 완화 — 눌림 임계 = 0.40 x ATR(20)%."""
        self.assertEqual(self.entry.atr_drawdown_multiple, d("0.40"))
        threshold, used_fallback = entry_threshold_pct(self.inputs(atr_pct=d("2.00")), self.entry)
        self.assertFalse(used_fallback)
        self.assertEqual(threshold, d("0.80"))
        # -0.85% 눌림은 예전 기준(1.04%)엔 모자랐지만 이제 충분하다.
        shallow = evaluate_entry(
            self.inputs(last_price=d("99.15"), hod=d("100.00"), rsi2=d("25.00")),
            self.entry,
            self.universe,
        )
        self.assertTrue(shallow.allowed, shallow.reasons)
        self.assertEqual(shallow.threshold_pct, d("0.80"))

    def test_sma_floor_blocks(self):
        evaluation = evaluate_entry(self.inputs(sma200=d("130.00")), self.entry, self.universe)
        self.assertFalse(evaluation.allowed)
        self.assertIn("below-sma-floor", evaluation.reasons)

    def test_missing_rsi_fails_closed(self):
        evaluation = evaluate_entry(self.inputs(rsi2=None), self.entry, self.universe)
        self.assertFalse(evaluation.allowed)
        self.assertEqual(evaluation.reason, "rsi-unavailable")

    def test_missing_sma_fails_closed(self):
        evaluation = evaluate_entry(self.inputs(sma200=None), self.entry, self.universe)
        self.assertFalse(evaluation.allowed)
        self.assertEqual(evaluation.reason, "sma200-unavailable")

    # ------------------------------------------------------------------ ATR 폴백
    def test_atr_fallback_qqq(self):
        evaluation = evaluate_entry(
            self.inputs(symbol="QQQ", last_price=d("99.25"), hod=d("100"), atr_pct=None),
            self.entry,
            self.universe,
        )
        self.assertTrue(evaluation.used_fallback)
        self.assertEqual(evaluation.threshold_pct, d("0.7"))
        self.assertTrue(evaluation.allowed)

    def test_atr_fallback_aapl_needs_one_percent(self):
        evaluation = evaluate_entry(
            self.inputs(symbol="AAPL", last_price=d("99.35"), hod=d("100"), atr_pct=None),
            self.entry,
            self.universe,
        )
        self.assertEqual(evaluation.threshold_pct, d("1.0"))
        self.assertFalse(evaluation.allowed)

    def test_atr_fallback_amzn_and_default(self):
        amzn = evaluate_entry(
            self.inputs(symbol="AMZN", last_price=d("98.6"), hod=d("100"), atr_pct=None),
            self.entry,
            self.universe,
        )
        self.assertEqual(amzn.threshold_pct, d("1.3"))
        self.assertTrue(amzn.allowed)
        nvda = evaluate_entry(
            self.inputs(symbol="NVDA", last_price=d("98.6"), hod=d("100"), atr_pct=None),
            self.entry,
            self.universe,
        )
        self.assertEqual(nvda.threshold_pct, d("1.5"))
        self.assertFalse(nvda.allowed)

    # ------------------------------------------------------------------ 거시 강화
    def test_macro_boost_adds_half_point(self):
        inputs = self.inputs(last_price=d("98.75"), hod=d("100"))  # -1.25%
        normal = evaluate_entry(inputs, self.entry, self.universe)
        boosted = evaluate_entry(inputs, self.entry, self.universe, extra_drawdown_pct=d("0.5"))
        self.assertTrue(normal.allowed)
        self.assertFalse(boosted.allowed)
        self.assertEqual(boosted.threshold_pct, d("1.30"))

    # ------------------------------------------------------------------ 물타기
    def position(self, add_count=0, avg="100"):
        return Position("NVDA", d("0.85"), d(avg), et(2026, 11, 30, 10), date(2026, 11, 30), d("8"), add_count=add_count)

    def test_add_allowed_on_dip(self):
        evaluation = evaluate_add(
            self.position(), self.add, last_price=d("98.00"), rsi2=d("30"), atr_pct=d("1.0"),
            now=et(2026, 11, 30, 12, 30),
        )
        self.assertTrue(evaluation.allowed)
        self.assertEqual(evaluation.gap_pct, d("-2.0000"))

    def test_add_requires_minus_1_5_percent(self):
        evaluation = evaluate_add(
            self.position(), self.add, last_price=d("99.00"), rsi2=d("30"), atr_pct=d("1.0"),
            now=et(2026, 11, 30, 12, 30),
        )
        self.assertFalse(evaluation.allowed)
        self.assertEqual(evaluation.reason, "no-add-dip")

    def test_add_only_once(self):
        evaluation = evaluate_add(
            self.position(add_count=1), self.add, last_price=d("98.00"), rsi2=d("30"), atr_pct=d("1.0"),
            now=et(2026, 11, 30, 12, 30),
        )
        self.assertFalse(evaluation.allowed)
        self.assertEqual(evaluation.reason, "max-adds")

    def test_add_rsi_limit(self):
        evaluation = evaluate_add(
            self.position(), self.add, last_price=d("98.00"), rsi2=d("36"), atr_pct=d("1.0"),
            now=et(2026, 11, 30, 12, 30),
        )
        self.assertFalse(evaluation.allowed)
        self.assertEqual(evaluation.reason, "rsi-too-high")

    def test_add_blocked_before_two_hours(self):
        evaluation = evaluate_add(
            self.position(), self.add, last_price=d("98.00"), rsi2=d("30"), atr_pct=d("1.0"),
            now=et(2026, 11, 30, 10, 30),
        )
        self.assertFalse(evaluation.allowed)
        self.assertEqual(evaluation.reason, "add-interval")

    def test_add_interval_cleared_next_trading_day(self):
        evaluation = evaluate_add(
            self.position(), self.add, last_price=d("98.00"), rsi2=d("30"), atr_pct=d("1.0"),
            now=et(2026, 12, 1, 10, 0),
        )
        self.assertTrue(evaluation.allowed, evaluation.reason)

    def test_add_trigger_uses_atr_when_larger(self):
        # ATR 3% -> 요구 하락 2.4%. -2.0% 면 부족하다.
        evaluation = evaluate_add(
            self.position(), self.add, last_price=d("98.00"), rsi2=d("30"), atr_pct=d("3.0"),
            now=et(2026, 11, 30, 12, 30),
        )
        self.assertFalse(evaluation.allowed)
        self.assertEqual(evaluation.reason, "no-add-dip")
        self.assertEqual(evaluation.required_pct, d("2.4"))

    def test_add_without_clock_fails_closed(self):
        evaluation = evaluate_add(self.position(), self.add, last_price=d("98.00"), rsi2=d("30"))
        self.assertFalse(evaluation.allowed)
        self.assertEqual(evaluation.reason, "add-interval-unconfirmed")

    def test_drawdown_helper(self):
        self.assertEqual(drawdown_from_high(d("95"), d("100")), d("-5.0000"))

    # ------------------------------------------------------------------ 거래량 보강 & 돌파
    def test_pullback_bullish_volume_spike_boosts_score(self):
        base = evaluate_entry(self.inputs(), self.entry, self.universe)
        boosted = evaluate_entry(
            self.inputs(rvol=d("2.20"), surge_pct=d("0.45")),
            self.entry,
            self.universe,
        )
        self.assertTrue(boosted.allowed)
        self.assertEqual(boosted.entry_mode, "pullback")
        self.assertEqual(base.score, d("3.75"))
        # 3.75 x 1.25 = 4.6875
        self.assertEqual(boosted.score, d("4.6875"))

    def test_pullback_climax_bearish_dump_blocks(self):
        dumped = evaluate_entry(
            self.inputs(rvol=d("5.00"), surge_pct=d("-1.20")),
            self.entry,
            self.universe,
        )
        self.assertFalse(dumped.allowed)
        self.assertEqual(dumped.reason, "volume-dump-block")
        self.assertIn("volume-dump-block", dumped.reasons)

    def test_volume_breakout_passes_and_rejects_wick_or_overbought(self):
        brk = evaluate_entry(
            self.inputs(
                last_price=d("101.80"),
                hod=d("102.00"),
                rsi2=d("65.00"),
                rvol=d("3.20"),
                surge_pct=d("1.25"),
            ),
            self.entry,
            self.universe,
        )
        self.assertTrue(brk.allowed)
        self.assertEqual(brk.entry_mode, "breakout")
        self.assertEqual(brk.reason, "breakout")
        # score = 1.5 x (3.20 / 2.50) = 1.92
        self.assertEqual(brk.score, d("1.92"))

        # 윗꼬리 밀림(장중 고점 대비 -1.64% > 0.35%)은 돌파 거절
        wick = evaluate_entry(
            self.inputs(
                last_price=d("101.80"),
                hod=d("103.50"),
                rsi2=d("65.00"),
                rvol=d("3.20"),
                surge_pct=d("1.25"),
            ),
            self.entry,
            self.universe,
        )
        self.assertFalse(wick.allowed)

        # 극단 과열(RSI 96 > 95)은 돌파 거절 — 88 → 95 완화
        overbought = evaluate_entry(
            self.inputs(
                last_price=d("101.80"),
                hod=d("102.00"),
                rsi2=d("96.00"),
                rvol=d("3.20"),
                surge_pct=d("1.25"),
            ),
            self.entry,
            self.universe,
        )
        self.assertFalse(overbought.allowed)

        # RSI 92 는 이제 돌파 허용 (강한 상승일 AVGO 형 차단 해소)
        relaxed = evaluate_entry(
            self.inputs(
                last_price=d("101.80"),
                hod=d("102.00"),
                rsi2=d("92.00"),
                rvol=d("3.20"),
                surge_pct=d("1.25"),
            ),
            self.entry,
            self.universe,
        )
        self.assertTrue(relaxed.allowed)
        self.assertEqual(relaxed.entry_mode, "breakout")

    def test_breakout_time_window_closes_at_1400_et(self):
        # 시한 이전 — 발주
        before = evaluate_entry(
            self.inputs(last_price=d("101.80"), hod=d("102.00"), rsi2=d("92.00"), rvol=d("3.20"), surge_pct=d("1.25")),
            self.entry,
            self.universe,
            breakout_time_ok=breakout_window_open(et(2026, 12, 1, 13, 59), self.entry),
        )
        self.assertTrue(before.allowed)
        # 14:00 ET 이후 — 돌파 신호 자체는 서지만 진입은 보류
        after = evaluate_entry(
            self.inputs(last_price=d("101.80"), hod=d("102.00"), rsi2=d("92.00"), rvol=d("3.20"), surge_pct=d("1.25")),
            self.entry,
            self.universe,
            breakout_time_ok=breakout_window_open(et(2026, 12, 1, 14, 0), self.entry),
        )
        self.assertFalse(after.allowed)
        self.assertEqual(after.reason, "breakout-window-closed")
        self.assertEqual(after.entry_mode, "breakout")

    def test_breakout_window_open_helper(self):
        self.assertTrue(breakout_window_open(None, self.entry))
        self.assertTrue(breakout_window_open(et(2026, 12, 1, 9, 45), self.entry))
        self.assertTrue(breakout_window_open(et(2026, 12, 1, 13, 59, 59), self.entry))
        self.assertFalse(breakout_window_open(et(2026, 12, 1, 14, 0), self.entry))
        self.assertFalse(breakout_window_open(et(2026, 12, 1, 15, 30), self.entry))
        # 다른 시간대 입력도 ET 로 변환해 같은 결론
        kst_afternoon = et(2026, 12, 1, 14, 30).astimezone(ZoneInfo("Asia/Seoul"))
        self.assertFalse(breakout_window_open(kst_afternoon, self.entry))

    def test_volume_metrics_intraday_surge_and_zero_fallback(self):
        t0 = et(2026, 12, 1, 9, 40)
        zero_bars = [
            Bar(timestamp=t0, open=d("100"), high=d("100"), low=d("100"), close=d("100"))
            for _ in range(20)
        ]
        rvol_zero, _ = volume_metrics([], zero_bars, d("100"))
        self.assertIsNone(rvol_zero)

        intraday = []
        for idx in range(20):
            intraday.append(
                Bar(
                    timestamp=et(2026, 12, 1, 9, 40 + idx),
                    open=d("100"),
                    high=d("100.1"),
                    low=d("99.9"),
                    close=d("100"),
                    volume=d("1000"),
                )
            )
        for idx in range(5):
            intraday.append(
                Bar(
                    timestamp=et(2026, 12, 1, 10, idx),
                    open=d("100") if idx == 0 else d("100.8"),
                    high=d("101.2"),
                    low=d("100"),
                    close=d("101.2"),
                    volume=d("3500"),
                )
            )
        rvol, surge = volume_metrics([], intraday, d("101.2"))
        self.assertEqual(rvol, d("3.5"))
        self.assertEqual(surge, d("1.2"))

    def test_breakout_overextended_daily_gain_blocks(self):
        over = evaluate_entry(
            self.inputs(
                last_price=d("101.80"),
                hod=d("102.00"),
                rsi2=d("65.00"),
                rvol=d("3.20"),
                surge_pct=d("1.25"),
                daily_change_pct=d("5.40"),
            ),
            self.entry,
            self.universe,
        )
        self.assertFalse(over.allowed)
        self.assertEqual(over.reason, "breakout-overextended")
        self.assertEqual(over.entry_mode, "breakout")

    def test_breakout_position_disallows_averaging_down(self):
        brk_pos = Position(
            "NVDA",
            d("1.0"),
            d("100"),
            et(2026, 11, 30, 10),
            date(2026, 11, 30),
            d("8"),
            add_count=0,
            entry_mode="breakout",
        )
        evaluation = evaluate_add(
            brk_pos,
            self.add,
            last_price=d("97.50"),
            rsi2=d("20"),
            atr_pct=d("1.5"),
            now=et(2026, 11, 30, 13, 0),
        )
        self.assertFalse(evaluation.allowed)
        self.assertEqual(evaluation.reason, "breakout-no-add")

    def test_live_closes_syncs_todays_bar_and_computes_daily_change(self):
        bars = [
            Bar(timestamp=et(2026, 11, 30, 16, 0), open=d("100"), high=d("101"), low=d("99"), close=d("100")),
            Bar(timestamp=et(2026, 12, 1, 10, 15), open=d("100.5"), high=d("102"), low=d("100"), close=d("101")),
        ]
        closes, chg = live_closes(bars, d("103"), date(2026, 12, 1))
        self.assertEqual(closes, [d("100"), d("103")])
        self.assertEqual(chg, d("3"))


if __name__ == "__main__":
    unittest.main()
