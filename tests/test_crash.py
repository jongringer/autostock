"""급락 3중 조기 손절 테스트 — 패닉 셀 / 지수 급락 손절 축소 / VWAP 붕괴.

원칙:
- 일상적인 흔들림(작은 음봉·거래량 평범)에는 아무 신호도 켜지지 않는다.
- 진짜 투매(급락 + 거래량 폭증), 지수 급락, VWAP 붕괴에서는 기본 손절선 전에 나간다.
- 장 초반(오늘 세션 유효 봉 15개 미만)에는 오탐 방지를 위해 모두 꺼진다.
"""

import unittest
from datetime import date, timedelta

from helpers import ROOT, d, et

from alpha_shield.config import load_strategy
from alpha_shield.models import Bar, Position
from alpha_shield.strategy.crash import (
    CrashExit,
    evaluate_crash_exit,
    market_crash_state,
    panic_dump_detected,
    vwap_breakdown_detected,
)
from alpha_shield.strategy.exit import evaluate_exit


def bar(at, price, volume="1000", *, open_price=None, high=None, low=None):
    value = d(price)
    return Bar(
        timestamp=at,
        open=d(open_price) if open_price is not None else value,
        high=d(high) if high is not None else value,
        low=d(low) if low is not None else value,
        close=value,
        volume=d(volume),
    )


def series(start, prices, volumes="1000"):
    out = []
    for idx, price in enumerate(prices):
        volume = volumes[idx] if isinstance(volumes, list) else volumes
        out.append(bar(start + timedelta(minutes=idx), price, volume))
    return out


class MarketCrashStateTests(unittest.TestCase):
    def test_index_or_vix_triggers(self):
        self.assertTrue(market_crash_state(d("-2.0"), None).active)
        self.assertTrue(market_crash_state(d("-3.1"), None).active)
        self.assertFalse(market_crash_state(d("-1.99"), None).active)
        self.assertTrue(market_crash_state(None, d("28.0")).active)
        self.assertFalse(market_crash_state(None, d("27.9")).active)
        self.assertFalse(market_crash_state(None, None).active)

    def test_reasons_are_labelled(self):
        state = market_crash_state(d("-2.4"), d("31"), index_symbol="QQQ")
        self.assertEqual(set(state.reasons), {"qqq-crash", "vix-panic"})
        self.assertEqual(state.index_symbol, "QQQ")
        self.assertEqual(state.to_dict()["index_change_pct"], "-2.4")


class PanicDumpTests(unittest.TestCase):
    def test_thresholds(self):
        args = dict(rvol_multiple=d("2.5"), drop_limit_pct=d("2.0"), valid_bars=30)
        self.assertTrue(panic_dump_detected(d("2.5"), d("-2.0"), **args))
        self.assertTrue(panic_dump_detected(d("3.1"), d("-3.4"), **args))
        self.assertFalse(panic_dump_detected(d("2.4"), d("-3.4"), **args))
        self.assertFalse(panic_dump_detected(d("5.0"), d("-1.99"), **args))
        self.assertFalse(panic_dump_detected(None, d("-3.4"), **args))
        self.assertFalse(panic_dump_detected(d("5.0"), None, **args))

    def test_early_session_never_triggers(self):
        self.assertFalse(
            panic_dump_detected(
                d("9.9"), d("-8.0"), rvol_multiple=d("2.5"), drop_limit_pct=d("2.0"), valid_bars=10
            )
        )


class VwapBreakdownTests(unittest.TestCase):
    def test_thresholds(self):
        args = dict(pnl_limit_pct=d("2.0"), hod_limit_pct=d("3.5"), bars_below=3, valid_bars=40)
        self.assertTrue(vwap_breakdown_detected(d("-2.0"), d("-3.5"), 3, **args))
        self.assertFalse(vwap_breakdown_detected(d("-1.99"), d("-3.5"), 3, **args))
        self.assertFalse(vwap_breakdown_detected(d("-2.5"), d("-3.4"), 3, **args))
        self.assertFalse(vwap_breakdown_detected(d("-2.5"), d("-3.9"), 2, **args))
        self.assertFalse(vwap_breakdown_detected(d("-2.5"), d("-3.9"), 3, **{**args, "valid_bars": 5}))


class CrashExitEvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = load_strategy(ROOT / "config" / "strategy.yaml").exit

    def position(self, avg="100", **overrides):
        base = dict(
            symbol="NVDA",
            qty=d("1"),
            avg_price=d(avg),
            entry_at=et(2026, 12, 1, 10),
            first_entry_date=date(2026, 12, 1),
            tp_target_pct=d("8"),
            entry_vix=d("15"),
            add_count=0,
        )
        base.update(overrides)
        return Position(**base)

    # ------------------------------------------------------------------ 시나리오
    def test_calm_tape_keeps_no_signal(self):
        """평범한 음봉·평범한 거래량은 아무 신호도 만들지 않는다."""
        bars = series(et(2026, 12, 1, 10, 0), ["100"] * 30 + ["99.9", "99.8", "99.7"])
        crash = evaluate_crash_exit(
            self.cfg, daily=[], intraday=bars, price=d("99.7"), avg_price=d("100")
        )
        self.assertFalse(crash.panic_dump)
        self.assertFalse(crash.vwap_breakdown)
        self.assertFalse(crash.market_crash)

    def test_panic_dump_detected_from_bars(self):
        """최근 5봉 -2.5% 급락 + 거래량 5배 → panic-dump."""
        prices = ["100"] * 25 + ["99.2", "98.6", "98.0", "97.8", "97.5"]
        volumes = ["1000"] * 25 + ["5000"] * 5
        bars = series(et(2026, 12, 1, 10, 0), prices, volumes)
        crash = evaluate_crash_exit(
            self.cfg, daily=[], intraday=bars, price=d("97.5"), avg_price=d("100")
        )
        self.assertTrue(crash.panic_dump)
        evaluation = evaluate_exit(
            self.position(), d("97.5"), self.cfg, trading_days_held=0, calendar_days_held=0, crash=crash
        )
        self.assertTrue(evaluation.should_exit)
        self.assertEqual(evaluation.reason, "panic-dump-exit")

    def test_panic_dump_needs_volume(self):
        prices = ["100"] * 25 + ["99.2", "98.6", "98.0", "97.8", "97.5"]
        bars = series(et(2026, 12, 1, 10, 0), prices)  # 거래량 평범
        crash = evaluate_crash_exit(
            self.cfg, daily=[], intraday=bars, price=d("97.5"), avg_price=d("100")
        )
        self.assertFalse(crash.panic_dump)

    def test_panic_dump_ignored_when_position_in_profit(self):
        """수익권(pnl > 0)에서는 panic-dump-exit 손절이 발동하지 않고 익절·트레일링에 맡긴다."""
        crash = CrashExit(panic_dump=True)
        in_profit = evaluate_exit(
            self.position(avg="100"), d("103.0"), self.cfg, trading_days_held=0, calendar_days_held=0, crash=crash
        )
        self.assertFalse(in_profit.should_exit)
        self.assertEqual(in_profit.reason, "hold")
        # 본전 이하(pnl <= 0)에서는 즉시 panic-dump-exit 발동
        at_loss = evaluate_exit(
            self.position(avg="100"), d("99.5"), self.cfg, trading_days_held=0, calendar_days_held=0, crash=crash
        )
        self.assertTrue(at_loss.should_exit)
        self.assertEqual(at_loss.reason, "panic-dump-exit")

    def test_vwap_breakdown_detected_from_bars(self):
        """고점 -3.5% + 손실 -3.5% 이하 + VWAP 아래 3봉 → vwap-breakdown (물타기 구간 -2.5%는 미발동)."""
        prices_mid = ["100"] * 20 + ["96.4", "96.4", "96.4"]
        bars_mid = series(et(2026, 12, 1, 10, 0), prices_mid)
        # 평단 98.8 대비 -2.4% (물타기 구간)에서는 VWAP 손절이 먼저 자르지 않는다
        no_break = evaluate_crash_exit(
            self.cfg, daily=[], intraday=bars_mid, price=d("96.4"), avg_price=d("98.8")
        )
        self.assertFalse(no_break.vwap_breakdown)

        prices = ["100"] * 20 + ["96.6", "96.5", "96.4"]
        bars = series(et(2026, 12, 1, 10, 0), prices)
        crash = evaluate_crash_exit(
            self.cfg, daily=[], intraday=bars, price=d("96.4"), avg_price=d("100")
        )
        self.assertGreaterEqual(crash.detail["vwap_streak"], 3)
        self.assertTrue(crash.vwap_breakdown)
        evaluation = evaluate_exit(
            self.position(), d("96.4"), self.cfg, trading_days_held=0, calendar_days_held=0, crash=crash
        )
        self.assertTrue(evaluation.should_exit)
        self.assertEqual(evaluation.reason, "vwap-breakdown-exit")

    def test_early_session_guard(self):
        """장 초반 10봉만 있으면 급락처럼 보여도 신호가 꺼진다."""
        prices = ["100"] * 5 + ["98.0", "97.2", "96.9", "96.6", "96.0"]
        bars = series(et(2026, 12, 1, 9, 31), prices, ["5000"] * 10)
        crash = evaluate_crash_exit(
            self.cfg, daily=[], intraday=bars, price=d("96.0"), avg_price=d("100")
        )
        self.assertFalse(crash.panic_dump)
        self.assertFalse(crash.vwap_breakdown)
        self.assertEqual(crash.detail["valid_bars"], 10)

    def test_missing_price_or_bars_does_not_crash(self):
        crash = evaluate_crash_exit(
            self.cfg, daily=[], intraday=[], price=d("0"), avg_price=d("100")
        )
        self.assertFalse(crash.panic_dump)
        crash2 = evaluate_crash_exit(
            self.cfg, daily=[], intraday=[], price=d("100"), avg_price=d("0")
        )
        self.assertFalse(crash2.vwap_breakdown)

    # ------------------------------------------------------------------ 시장 급락
    def test_market_crash_tightens_stop_to_three_percent(self):
        crash = CrashExit(market_crash=True)
        stopped = evaluate_exit(
            self.position(), d("96.9"), self.cfg, trading_days_held=0, calendar_days_held=0, crash=crash
        )
        self.assertTrue(stopped.should_exit)
        self.assertEqual(stopped.reason, "market-crash-tight-stop")
        # 손절선이 -3.0%로 조여졌으므로 -2.9%는 버틴다
        held = evaluate_exit(
            self.position(), d("97.1"), self.cfg, trading_days_held=0, calendar_days_held=0, crash=crash
        )
        self.assertFalse(held.should_exit)

    def test_market_crash_keeps_breakout_stop_at_three(self):
        crash = CrashExit(market_crash=True)
        stopped = evaluate_exit(
            self.position(entry_mode="breakout"),
            d("96.9"),
            self.cfg,
            trading_days_held=0,
            calendar_days_held=0,
            crash=crash,
        )
        self.assertEqual(stopped.reason, "market-crash-tight-stop")

    def test_wide_atr_stop_without_market_crash_still_holds(self):
        evaluated = evaluate_exit(
            self.position(), d("95.5"), self.cfg, trading_days_held=0, calendar_days_held=0, atr_pct=d("5.0")
        )
        self.assertFalse(evaluated.should_exit)  # 1.5×5% = 7.5% 손절선


if __name__ == "__main__":
    unittest.main()
