"""동적 비례 시드(D1) — 계좌 총자산이 바뀌면 매매금액이 자동으로 따라온다."""

import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal

from helpers import ROOT, d, et

from alpha_shield.config import ConfigError, load_strategy
from alpha_shield.models import Position
from alpha_shield.strategy.sizing import Budget, plan_add, plan_for, plan_new_entry, tier_for


class DynamicSeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.capital = load_strategy(ROOT / "config" / "strategy.yaml").capital

    def test_default_mode_is_dynamic(self):
        self.assertEqual(self.capital.sizing_mode, "dynamic_proportional")
        self.assertTrue(self.capital.dynamic)

    def test_380_dollars(self):
        plan = self.capital.sizing(d("380"))
        self.assertEqual(plan.buffer_usd, d("57.00"))      # max(380x15%, $55)
        self.assertEqual(plan.usable_usd, d("323.00"))
        self.assertEqual(plan.slot_cap_usd, d("161.50"))   # 323 / 2
        self.assertEqual(plan.entry_usd, d("80.75"))       # 161.50 x 50%
        self.assertEqual(plan.add_usd, d("80.75"))
        self.assertEqual(plan.symbol_cap_usd, d("161.50"))
        self.assertEqual(plan.entry_usd + plan.add_usd, plan.slot_cap_usd)

    def test_1000_dollars(self):
        plan = self.capital.sizing(d("1000"))
        self.assertEqual(plan.buffer_usd, d("150"))        # 1000 x 15%
        self.assertEqual(plan.usable_usd, d("850"))
        self.assertEqual(plan.slot_cap_usd, d("425"))
        self.assertEqual(plan.entry_usd, d("212.50"))
        self.assertEqual(plan.add_usd, d("212.50"))

    def test_5000_dollars(self):
        plan = self.capital.sizing(d("5000"))
        self.assertEqual(plan.buffer_usd, d("750"))
        self.assertEqual(plan.usable_usd, d("4250"))
        self.assertEqual(plan.slot_cap_usd, d("2125"))
        self.assertEqual(plan.entry_usd, d("1062.50"))
        self.assertEqual(plan.add_usd, d("1062.50"))

    def test_buffer_floor_below_367(self):
        # 366.66 x 15% = 54.999 < 55 -> 버퍼는 $55 하한
        plan = self.capital.sizing(d("366.66"))
        self.assertEqual(plan.buffer_usd, d("55"))
        self.assertEqual(plan.usable_usd, d("311.66"))
        self.assertEqual(plan.slot_cap_usd, d("155.83"))

    def test_round_half_up_two_decimals(self):
        # 1023 x 15% = 153.45 -> 운용 869.55 -> 슬롯 434.775 -> 434.78 -> 1차 217.39
        plan = self.capital.sizing(d("1023"))
        self.assertEqual(plan.slot_cap_usd, d("434.78"))
        self.assertEqual(plan.entry_usd, d("217.39"))
        self.assertEqual(plan.add_usd, d("217.39"))

    def test_deposit_scales_next_cycle_automatically(self):
        # 같은 설정 파일로 자산만 바뀌어도 1차 매수금이 비례해 커진다 (재설정 불필요)
        small = plan_for(d("380"), self.capital).entry_usd
        after_1000 = plan_for(d("1380"), self.capital).entry_usd
        self.assertEqual(small, d("80.75"))
        # 1380 -> 버퍼 207 -> 운용 1173 -> 슬롯 586.50 -> 1차 293.25
        self.assertEqual(after_1000, d("293.25"))
        self.assertGreater(after_1000, small * 3)

    def test_below_min_order_defers_entry(self):
        # 총자산 $100 -> 버퍼 55, 운용 45, 슬롯 22.50, 1차 11.25 -> 최소주문 10 이상이라 가능
        self.assertEqual(plan_new_entry(d("100"), d("100"), self.capital, Budget(d("100"))), d("11.25"))
        # 총자산 $60 -> 운용 5, 슬롯 2.50, 1차 1.25 -> 보류
        self.assertIsNone(plan_new_entry(d("60"), d("60"), self.capital, Budget(d("100"))))

    def test_entry_amount_limited_by_cash_and_budget(self):
        # 현금 300 - 버퍼 150 = 150 이 슬롯 1차 212.50 보다 작다
        self.assertEqual(plan_new_entry(d("1000"), d("300"), self.capital, Budget(d("500"))), d("150.00"))
        self.assertEqual(plan_new_entry(d("1000"), d("1000"), self.capital, Budget(d("50"))), d("50.00"))

    def test_add_amount_uses_slot_half_and_symbol_cap(self):
        position = Position("NVDA", d("1"), d("100"), et(2026, 11, 30, 10), date(2026, 11, 30), d("8"))
        # 자산 380: 종목 상한 161.50 - 노출 100 = 61.50 < 물타기 80.75
        self.assertEqual(plan_add(position, d("100"), d("380"), d("380"), self.capital, Budget(d("500"))), d("61.50"))
        # 자산 1000: 상한 425 - 100 = 325 > 물타기 212.50
        self.assertEqual(plan_add(position, d("100"), d("1000"), d("1000"), self.capital, Budget(d("500"))), d("212.50"))

    def test_tier_for_mirrors_plan(self):
        tier = tier_for(d("380"), self.capital)
        self.assertEqual(tier.slot_amount, d("80.75"))
        self.assertEqual(tier.add_entry_amount, d("80.75"))
        self.assertEqual(tier.symbol_cap, d("161.50"))

    def test_tiered_mode_still_available(self):
        tiered = replace(self.capital, sizing_mode="tiered")
        self.assertEqual(tier_for(d("380"), tiered).slot_amount, d("75.00"))
        self.assertEqual(tier_for(d("380"), tiered).symbol_cap, d("150.00"))
        self.assertEqual(tier_for(d("380"), tiered).add_entry_amount, d("75.00"))

    def test_invalid_sizing_mode_rejected(self):
        with self.assertRaises(ConfigError):
            load_strategy_from({"sizing_mode": "proportional"})


def load_strategy_from(overrides: dict):
    """strategy.yaml 을 임시 파일로 복제해 capital 값만 바꾼다."""
    import tempfile
    from pathlib import Path

    text = (ROOT / "config" / "strategy.yaml").read_text(encoding="utf-8")
    for key, value in overrides.items():
        text = text.replace("  sizing_mode: dynamic_proportional", f"  sizing_mode: {value}", 1) \
            if key == "sizing_mode" else text
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "strategy.yaml"
        path.write_text(text, encoding="utf-8")
        return load_strategy(path)


if __name__ == "__main__":
    unittest.main()
