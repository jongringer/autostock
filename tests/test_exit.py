import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal

from helpers import ROOT, d, et

from alpha_shield.config import load_strategy
from alpha_shield.models import Position
from alpha_shield.strategy.exit import evaluate_exit, stop_loss_pct, vix_take_profit_pct


class ExitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = load_strategy(ROOT / "config" / "strategy.yaml").exit

    def position(self, **overrides):
        base = dict(
            symbol="NVDA",
            qty=d("0.8"),
            avg_price=d("100"),
            entry_at=et(2026, 12, 1, 10),
            first_entry_date=date(2026, 12, 1),
            tp_target_pct=d("8"),
            entry_vix=d("15"),
            add_count=0,
        )
        base.update(overrides)
        return Position(**base)

    def test_stop_loss_single_position(self):
        evaluation = evaluate_exit(self.position(), d("95"), self.cfg, trading_days_held=1, calendar_days_held=1)
        self.assertTrue(evaluation.should_exit)
        self.assertEqual(evaluation.reason, "stop_loss")

    def test_stop_loss_added_position_tighter(self):
        self.assertEqual(stop_loss_pct(self.position(), self.cfg), d("5.0"))
        self.assertEqual(stop_loss_pct(self.position(add_count=1), self.cfg), d("3.5"))
        evaluation = evaluate_exit(
            self.position(add_count=1), d("96.4"), self.cfg, trading_days_held=1, calendar_days_held=1
        )
        self.assertTrue(evaluation.should_exit)
        self.assertEqual(evaluation.reason, "stop_loss")

    def test_stop_loss_widens_with_atr_and_caps(self):
        """눌림 단일 손절 = max(5.0%, 1.5×ATR%) — 안전 상한 9.0%."""
        self.assertEqual(stop_loss_pct(self.position(), self.cfg, d("2.0")), d("5.0"))  # 3.0 < 5.0
        self.assertEqual(stop_loss_pct(self.position(), self.cfg, None), d("5.0"))
        self.assertEqual(stop_loss_pct(self.position(), self.cfg, d("5.0")), d("7.5"))
        self.assertEqual(stop_loss_pct(self.position(), self.cfg, d("7.1")), d("9.0"))  # 10.65 → 상한
        # 물타기·돌파는 ATR 과 무관하게 기존 고정 손절
        self.assertEqual(stop_loss_pct(self.position(add_count=1), self.cfg, d("7.1")), d("3.5"))
        self.assertEqual(stop_loss_pct(self.position(entry_mode="breakout"), self.cfg, d("7.1")), d("3.0"))

    def test_atr_stop_survives_normal_noise_but_stops_real_crash(self):
        pos = self.position()
        # ATR 6% → 손절 -9.0%(상한). 일상 흔들림 -6%는 버틴다.
        held = evaluate_exit(
            pos, d("94.0"), self.cfg, trading_days_held=1, calendar_days_held=1, atr_pct=d("6.0")
        )
        self.assertFalse(held.should_exit)
        crashed = evaluate_exit(
            pos, d("90.9"), self.cfg, trading_days_held=1, calendar_days_held=1, atr_pct=d("6.0")
        )
        self.assertTrue(crashed.should_exit)
        self.assertEqual(crashed.reason, "stop_loss")

    def test_take_profit_low_vix_is_eight_percent(self):
        cfg_fixed = replace(self.cfg, early_trailing_on_profit=False)
        self.assertEqual(vix_take_profit_pct(d("15"), cfg_fixed), d("8.0"))
        evaluation = evaluate_exit(
            self.position(tp_target_pct=d("8")), d("108"), cfg_fixed, trading_days_held=1, calendar_days_held=1
        )
        self.assertTrue(evaluation.should_exit)
        self.assertEqual(evaluation.reason, "take_profit")
        self.assertFalse(
            evaluate_exit(self.position(), d("107.9"), cfg_fixed, trading_days_held=1, calendar_days_held=1).should_exit
        )

    def test_take_profit_high_or_unknown_vix_is_five(self):
        cfg_fixed = replace(self.cfg, early_trailing_on_profit=False)
        self.assertEqual(vix_take_profit_pct(d("18.0"), cfg_fixed), d("5.0"))
        self.assertEqual(vix_take_profit_pct(d("31"), cfg_fixed), d("5.0"))
        self.assertEqual(vix_take_profit_pct(None, cfg_fixed), d("5.0"))
        evaluation = evaluate_exit(
            self.position(tp_target_pct=d("5")), d("105"), cfg_fixed, trading_days_held=1, calendar_days_held=1
        )
        self.assertEqual(evaluation.reason, "take_profit")

    def test_early_trailing_unlocks_fixed_take_profit_cap(self):
        """조기 트레일링(+4.5%) 가동 시 +5%/+8% 상한으로 자르지 않고 추세를 끝까지 추적한다."""
        pos = self.position(tp_target_pct=d("5"))
        # +5.0% 로 바로 도달해도 고정 익절 대신 트레일링으로 전환
        armed = evaluate_exit(pos, d("105.0"), self.cfg, trading_days_held=1, calendar_days_held=1)
        self.assertFalse(armed.should_exit)
        self.assertTrue(armed.arm_trailing)
        self.assertEqual(armed.reason, "trailing_armed")
        # 트레일링 가동 중에는 +12% 까지 올라도 고정 익절로 자르지 않고 보유
        riding = evaluate_exit(
            pos, d("112.0"), self.cfg, trading_days_held=1, calendar_days_held=1, trail_high=d("112.0")
        )
        self.assertFalse(riding.should_exit)
        self.assertEqual(riding.reason, "trailing_hold")
        # 고점 112 대비 -2% 이탈(109.76 이하) 시 트레일링 익절
        exited = evaluate_exit(
            pos, d("109.7"), self.cfg, trading_days_held=1, calendar_days_held=1, trail_high=d("112.0")
        )
        self.assertTrue(exited.should_exit)
        self.assertEqual(exited.reason, "trailing_stop")

    def test_time_exit_trading_days(self):
        evaluation = evaluate_exit(
            self.position(), d("100"), self.cfg, trading_days_held=10, calendar_days_held=13
        )
        self.assertTrue(evaluation.should_exit)
        self.assertEqual(evaluation.reason, "time_exit")

    def test_time_exit_calendar_days(self):
        evaluation = evaluate_exit(
            self.position(), d("100"), self.cfg, trading_days_held=9, calendar_days_held=14
        )
        self.assertEqual(evaluation.reason, "time_exit")

    def test_hold_within_limits(self):
        evaluation = evaluate_exit(
            self.position(), d("101"), self.cfg, trading_days_held=3, calendar_days_held=5
        )
        self.assertFalse(evaluation.should_exit)
        self.assertEqual(evaluation.reason, "hold")

    def test_stop_takes_priority_over_take_profit(self):
        # 두 조건이 동시에 성립할 수는 없지만, 손절 판정이 먼저라는 계약을 고정한다
        evaluation = evaluate_exit(self.position(), d("90"), self.cfg, trading_days_held=20, calendar_days_held=20)
        self.assertEqual(evaluation.reason, "stop_loss")

    def test_breakout_position_uses_tighter_three_percent_stop(self):
        pos = self.position(entry_mode="breakout")
        self.assertEqual(stop_loss_pct(pos, self.cfg), d("3.0"))
        evaluation = evaluate_exit(pos, d("96.9"), self.cfg, trading_days_held=1, calendar_days_held=1)
        self.assertTrue(evaluation.should_exit)
        self.assertEqual(evaluation.reason, "stop_loss")

    def test_early_trailing_arms_linked_to_tp_target_pct(self):
        # 불안장(목표 +5%): +4.5%에서 조기 트레일링 가동
        pos_high_vix = self.position(tp_target_pct=d("5"))
        below_high_vix = evaluate_exit(pos_high_vix, d("103.5"), self.cfg, trading_days_held=1, calendar_days_held=1)
        self.assertFalse(below_high_vix.arm_trailing)

        armed_high_vix = evaluate_exit(pos_high_vix, d("104.5"), self.cfg, trading_days_held=1, calendar_days_held=1)
        self.assertFalse(armed_high_vix.should_exit)
        self.assertTrue(armed_high_vix.arm_trailing)
        self.assertEqual(armed_high_vix.reason, "trailing_armed")

        # 강세장(VIX<18, 목표 +8%): +5.5%에서는 아직 가동하지 않고 +6.5%부터 가동
        pos_low_vix = self.position(tp_target_pct=d("8"))
        below_low_vix = evaluate_exit(pos_low_vix, d("105.5"), self.cfg, trading_days_held=1, calendar_days_held=1)
        self.assertFalse(below_low_vix.arm_trailing)

        armed_low_vix = evaluate_exit(pos_low_vix, d("106.5"), self.cfg, trading_days_held=1, calendar_days_held=1)
        self.assertFalse(armed_low_vix.should_exit)
        self.assertTrue(armed_low_vix.arm_trailing)
        self.assertEqual(armed_low_vix.reason, "trailing_armed")

        stopped = evaluate_exit(
            pos_low_vix, d("104.8"), self.cfg, trading_days_held=1, calendar_days_held=1, trail_high=d("107.0")
        )
        self.assertTrue(stopped.should_exit)
        self.assertEqual(stopped.reason, "trailing_stop")


if __name__ == "__main__":
    unittest.main()
