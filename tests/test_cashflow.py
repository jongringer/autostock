"""입출금 원장 · 자산 곡선 · 성과 계산 — 입금이 수익으로 둔갑하지 않는지 검증."""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from helpers import d

from alpha_shield.clock import KST
from alpha_shield.models import OrderRequest, OrderResult
from alpha_shield.reporting.performance import (
    closed_trades,
    detect_cashflow,
    ensure_initial_deposit,
    max_drawdown,
    reconcile_capital_basis,
    record_cashflow,
    reset_capital_basis,
    summarize,
    sync_equity,
)
from alpha_shield.state.db import Database
from alpha_shield.state.repo import Repo

T0 = datetime(2026, 11, 2, 9, 30, tzinfo=timezone.utc)


def at(days: int = 0, hours: int = 0) -> datetime:
    return T0 + timedelta(days=days, hours=hours)


class RepoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Repo(Database(Path(self.tmp.name) / "test.db"))

    def tearDown(self):
        self.repo.close()
        self.tmp.cleanup()

    def test_cashflow_ledger_and_net(self):
        record_cashflow(self.repo, at=at(), kind="DEPOSIT", amount_usd=d("380"))
        record_cashflow(self.repo, at=at(1), kind="DEPOSIT", amount_usd=d("1000"), note="추가 입금")
        record_cashflow(self.repo, at=at(2), kind="WITHDRAWAL", amount_usd=d("80"))
        flows = self.repo.cashflows()
        self.assertEqual(len(flows), 3)
        self.assertEqual(flows[0].kind, "DEPOSIT")
        self.assertEqual(self.repo.net_cashflow(), d("1300"))
        self.assertEqual(flows[2].signed_usd, d("-80"))

    def test_cashflow_rejects_bad_values(self):
        with self.assertRaises(ValueError):
            record_cashflow(self.repo, at=at(), kind="TRANSFER", amount_usd=d("10"))
        with self.assertRaises(ValueError):
            record_cashflow(self.repo, at=at(), kind="DEPOSIT", amount_usd=d("0"))
        with self.assertRaises(ValueError):
            record_cashflow(self.repo, at=at(), kind="DEPOSIT", amount_usd=d("-5"))

    def test_delete_cashflow(self):
        flow = record_cashflow(self.repo, at=at(), kind="DEPOSIT", amount_usd=d("100"))
        self.assertTrue(self.repo.delete_cashflow(flow.id))
        self.assertFalse(self.repo.delete_cashflow(flow.id))
        self.assertEqual(self.repo.net_cashflow(), d("0"))

    def test_initial_deposit_recorded_once(self):
        first = ensure_initial_deposit(self.repo, at=at(), equity_usd=d("380"))
        second = ensure_initial_deposit(self.repo, at=at(1), equity_usd=d("380"))
        self.assertIsNotNone(first)
        self.assertIsNone(second)
        self.assertEqual(self.repo.net_cashflow(), d("380"))

    def test_equity_point_upsert_same_second(self):
        self.repo.record_equity_point(
            at=at(), trade_date=at().date(), equity_usd=d("380"), cash_usd=d("380"), net_flow_usd=d("380"), mode="paper"
        )
        self.repo.record_equity_point(
            at=at(), trade_date=at().date(), equity_usd=d("390"), cash_usd=d("390"), net_flow_usd=d("380"), mode="paper"
        )
        points = self.repo.equity_points()
        self.assertEqual(len(points), 1)
        self.assertEqual(points[0].equity_usd, d("390"))


class AutoDetectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Repo(Database(Path(self.tmp.name) / "test.db"))

    def tearDown(self):
        self.repo.close()
        self.tmp.cleanup()

    def test_first_call_only_sets_anchor(self):
        self.assertIsNone(detect_cashflow(self.repo, cash_usd=d("380"), equity_usd=d("380"), now=at(), mode="live"))
        self.assertEqual(self.repo.cashflows(), [])

    def test_detects_deposit(self):
        detect_cashflow(self.repo, cash_usd=d("380"), equity_usd=d("380"), now=at(), mode="live")
        flow = detect_cashflow(self.repo, cash_usd=d("1380"), equity_usd=d("1380"), now=at(1), mode="live")
        self.assertIsNotNone(flow)
        self.assertEqual(flow.kind, "DEPOSIT")
        self.assertEqual(flow.amount_usd, d("1000"))
        self.assertEqual(flow.source, "auto")
        self.assertEqual(self.repo.net_cashflow(), d("1000"))

    def test_detects_withdrawal(self):
        detect_cashflow(self.repo, cash_usd=d("1380"), equity_usd=d("1380"), now=at(), mode="live")
        flow = detect_cashflow(self.repo, cash_usd=d("1180"), equity_usd=d("1180"), now=at(1), mode="live")
        self.assertEqual(flow.kind, "WITHDRAWAL")
        self.assertEqual(flow.amount_usd, d("200"))

    def test_no_flow_when_cash_explained_by_orders(self):
        detect_cashflow(self.repo, cash_usd=d("380"), equity_usd=d("380"), now=at(), mode="live")
        self._record_buy("NVDA", amount=d("80.75"), at_time=at(0, 1))
        flow = detect_cashflow(self.repo, cash_usd=d("299.25"), equity_usd=d("300.30"), now=at(0, 2), mode="live")
        self.assertIsNone(flow)
        self.assertEqual(self.repo.cashflows(), [])

    def test_small_drift_ignored(self):
        detect_cashflow(self.repo, cash_usd=d("380"), equity_usd=d("380"), now=at(), mode="live")
        self.assertIsNone(detect_cashflow(self.repo, cash_usd=d("380.50"), equity_usd=d("380.50"), now=at(1), mode="live"))

    def test_anchor_advances_after_flow(self):
        detect_cashflow(self.repo, cash_usd=d("380"), equity_usd=d("380"), now=at(), mode="live")
        detect_cashflow(self.repo, cash_usd=d("1380"), equity_usd=d("1380"), now=at(1), mode="live")
        self.assertIsNone(detect_cashflow(self.repo, cash_usd=d("1380"), equity_usd=d("1390"), now=at(2), mode="live"))

    def test_cross_device_stock_buy_and_sell_not_mistaken_for_cashflow(self):
        """타 기기(스마트폰)에서 주식을 매수·매도해 예수금만 바뀌고 총자산이 유지될 때 출금/입금으로 오판하지 않는다."""
        detect_cashflow(self.repo, cash_usd=d("425.44"), equity_usd=d("425.44"), now=at(), mode="live")
        # 스마트폰에서 AAPL·AMZN $180.82어치 매수 → 예수금 $244.62, 총자산 $425.65 (+$0.21 수익)
        flow_buy = detect_cashflow(self.repo, cash_usd=d("244.62"), equity_usd=d("425.65"), now=at(2), mode="live")
        self.assertIsNone(flow_buy)
        self.assertEqual(self.repo.cashflows(), [])
        # 이후 스마트폰에서 전량 매도 → 예수금 $427.10, 총자산 $427.10
        flow_sell = detect_cashflow(self.repo, cash_usd=d("427.10"), equity_usd=d("427.10"), now=at(3), mode="live")
        self.assertIsNone(flow_sell)
        self.assertEqual(self.repo.cashflows(), [])

    def _record_buy(self, symbol: str, *, amount: Decimal, at_time: datetime, commission: Decimal = Decimal("0")):
        request = OrderRequest(
            client_order_id=f"t-{symbol}-{at_time.timestamp()}",
            symbol=symbol,
            side="BUY",
            amount_usd=amount,
            reason="test",
        )
        result = OrderResult(
            client_order_id=request.client_order_id,
            status="FILLED",
            broker_order_id="b1",
            filled_qty=(amount / d("96")).quantize(d("0.000001")),
            avg_price=d("96"),
            filled_amount=amount,
            commission=commission,
            tax=Decimal("0"),
            filled_at=at_time,
        )
        self.repo.record_order(request, result, mode="live", created_at=at_time)


class SummarizeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Repo(Database(Path(self.tmp.name) / "test.db"))

    def tearDown(self):
        self.repo.close()
        self.tmp.cleanup()

    def _order(self, side: str, qty: str, qty_amt: str, price: str, when: datetime, fee: str = "0", symbol: str = "NVDA"):
        request = OrderRequest(
            client_order_id=f"{side}-{when.timestamp()}-{qty}-{symbol}",
            symbol=symbol,
            side=side,
            qty=d(qty),
            reason="test",
        )
        result = OrderResult(
            client_order_id=request.client_order_id,
            status="FILLED",
            broker_order_id="b",
            filled_qty=d(qty),
            avg_price=d(price),
            filled_amount=d(qty_amt),
            commission=d(fee),
            tax=Decimal("0"),
            filled_at=when,
        )
        self.repo.record_order(request, result, mode="paper", created_at=when)

    def _point(self, when: datetime, equity: str, cash: str):
        return sync_equity(self.repo, equity_usd=d(equity), cash_usd=d(cash), now=when, mode="paper")

    def test_deposit_is_not_profit(self):
        record_cashflow(self.repo, at=at(), kind="DEPOSIT", amount_usd=d("380"))
        self._point(at(), "380", "380")
        # 수익 없이 $1,000 추가 입금
        record_cashflow(self.repo, at=at(1), kind="DEPOSIT", amount_usd=d("1000"))
        self._point(at(1), "1380", "1380")
        board = summarize(self.repo, equity_usd=d("1380"), cash_usd=d("1380"), now=at(1))
        self.assertEqual(d(board["net_contributed_usd"]), d("1380"))
        self.assertEqual(d(board["lifetime_pnl_usd"]), d("0"))
        self.assertEqual(d(board["lifetime_pnl_pct"]), d("0"))
        self.assertEqual(d(board["pnl_usd"]), d("0"))  # 기간 손익도 0
        self.assertEqual(d(board["mdd"]["current_pct"]), d("0"))
        self.assertEqual(d(board["mdd"]["peak_pct"]), d("0"))

    def test_profit_percent_uses_deposits_as_denominator(self):
        record_cashflow(self.repo, at=at(), kind="DEPOSIT", amount_usd=d("380"))
        self._point(at(), "380", "380")
        self._point(at(1), "400", "120")   # +20 수익이 보유 평가로
        record_cashflow(self.repo, at=at(2), kind="DEPOSIT", amount_usd=d("1000"))
        self._point(at(2), "1400", "1120")
        board = summarize(self.repo, equity_usd=d("1400"), cash_usd=d("1120"), now=at(2))
        self.assertEqual(d(board["net_contributed_usd"]), d("1380"))
        self.assertEqual(d(board["lifetime_pnl_usd"]), d("20"))
        self.assertAlmostEqual(float(d(board["lifetime_pnl_pct"])), 20 / 1380 * 100, places=2)

    def test_mdd_uses_adjusted_equity(self):
        record_cashflow(self.repo, at=at(), kind="DEPOSIT", amount_usd=d("1000"))
        self._point(at(), "1000", "1000")
        self._point(at(1), "1100", "1100")   # 고점 +10%
        self._point(at(2), "990", "990")     # -10%
        record_cashflow(self.repo, at=at(3), kind="DEPOSIT", amount_usd=d("2000"))
        self._point(at(3), "2990", "2990")   # 입금 뒤에도 수익은 여전히 -1%
        board = summarize(self.repo, equity_usd=d("2990"), cash_usd=d("2990"), now=at(3))
        self.assertEqual(d(board["mdd"]["current_pct"]), d("-10.00"))
        self.assertEqual(d(board["mdd"]["peak_pct"]), d("-10.00"))
        self.assertEqual(d(board["lifetime_pnl_usd"]), d("-10"))

    def test_win_rate_and_ranking_from_fifo_trades(self):
        # NVDA: 80.75 매수(0.841145주) -> +8% 매도 / 두 번째는 -5% 손절
        self._order("BUY", "0.841145", "80.75", "96", at(1), fee="0.08")
        self._order("SELL", "0.841145", "86.91", "103.32", at(2), fee="0.09")
        self._order("BUY", "0.5", "50", "100", at(3), fee="0.05", symbol="TSLA")
        self._order("SELL", "0.5", "47.50", "95", at(4), fee="0.05", symbol="TSLA")
        trades = closed_trades(self.repo)
        self.assertEqual(len(trades), 2)
        self.assertGreater(trades[0].pnl_usd, Decimal("0"))
        self.assertLess(trades[1].pnl_usd, Decimal("0"))
        board = summarize(self.repo, equity_usd=d("380"), cash_usd=d("380"), now=at(5))
        self.assertEqual(board["trades"]["wins"], 1)
        self.assertEqual(board["trades"]["losses"], 1)
        self.assertEqual(d(board["trades"]["win_rate_pct"]), d("50.0"))
        self.assertEqual(board["top_winners"][0]["symbol"], "NVDA")
        self.assertEqual(board["top_losers"][0]["symbol"], "TSLA")
        self.assertLess(d(board["top_losers"][0]["pnl_usd"]), d("0"))

    def test_buckets_and_curve(self):
        record_cashflow(self.repo, at=at(), kind="DEPOSIT", amount_usd=d("380"))
        self._point(at(), "380", "380")
        self._point(at(1), "390", "390")
        board = summarize(self.repo, equity_usd=d("390"), cash_usd=d("390"), now=at(2))
        self.assertEqual(len(board["curve"]), 2)
        self.assertEqual(board["curve"][-1]["pnl_usd"], "10.00")
        self.assertEqual(board["buckets"]["month"]["trades"], 0)
        self.assertIsNone(board["buckets"]["month"]["win_rate_pct"])
        self.assertEqual(d(board["buckets"]["month"]["pnl_usd"]), d("10"))

    def test_cashflow_list_newest_first(self):
        record_cashflow(self.repo, at=at(), kind="DEPOSIT", amount_usd=d("380"))
        record_cashflow(self.repo, at=at(1), kind="DEPOSIT", amount_usd=d("1000"))
        board = summarize(self.repo, equity_usd=d("1380"), cash_usd=d("1380"), now=at(1))
        self.assertEqual(len(board["cashflows"]), 2)
        self.assertEqual(d(board["cashflows"][0]["amount_usd"]), d("1000"))


class MaxDrawdownTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(max_drawdown([]), (Decimal("0.00"), Decimal("0.00"), None, None))

    def test_series(self):
        current, worst, peak_i, trough_i = max_drawdown([d("100"), d("120"), d("90"), d("110")])
        self.assertEqual(current, d("-8.33"))   # 110 / 120 - 1
        self.assertEqual(worst, d("-25.00"))    # 90 / 120 - 1
        self.assertEqual((peak_i, trough_i), (1, 2))


class CapitalBaselineTests(unittest.TestCase):
    """처음 연결했을 때 지난 테스트 기록 때문에 생기는 '가짜 손익'을 지우는 경계."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Repo(Database(Path(self.tmp.name) / "test.db"))

    def tearDown(self):
        self.repo.close()
        self.tmp.cleanup()

    def _stale_ledger(self):
        # 스크린샷 재현: 과거 테스트 입금 $1,700 + 최초 잔고 $425.44 = 원금 $2,125.44, 잔고 $425.44
        record_cashflow(self.repo, at=at(), kind="DEPOSIT", amount_usd=d("1700"), note="지난 테스트")
        record_cashflow(self.repo, at=at(), kind="DEPOSIT", amount_usd=d("425.44"),
                        note="기존 잔고 반영(최초 기록)", source="initial")
        sync_equity(self.repo, equity_usd=d("2125.44"), cash_usd=d("2125.44"), now=at(1), mode="live")
        sync_equity(self.repo, equity_usd=d("425.44"), cash_usd=d("425.44"), now=at(2), mode="live")

    def test_stale_ledger_shows_fake_loss_before_fix(self):
        self._stale_ledger()
        board = summarize(self.repo, equity_usd=d("425.44"), cash_usd=d("425.44"), now=at(2))
        self.assertEqual(d(board["net_contributed_usd"]), d("2125.44"))
        self.assertEqual(d(board["lifetime_pnl_usd"]), d("-1700.00"))
        self.assertEqual(d(board["pnl_usd"]), d("-1700.00"))
        self.assertEqual(d(board["pnl_pct"]), d("0.00"))  # 손익 -1700 인데 이자 0% 인 모순

    def test_reconcile_resets_basis_without_trade_history(self):
        self._stale_ledger()
        result = reconcile_capital_basis(self.repo, at=at(3), equity_usd=d("425.44"), mode="live")
        self.assertIsNotNone(result)
        self.assertEqual(result["previous_net_usd"], "2125.44")
        board = summarize(self.repo, equity_usd=d("425.44"), cash_usd=d("425.44"), now=at(3))
        self.assertEqual(d(board["net_contributed_usd"]), d("425.44"))
        self.assertEqual(d(board["lifetime_pnl_usd"]), d("0.00"))
        self.assertEqual(d(board["lifetime_pnl_pct"]), d("0.00"))
        self.assertEqual(d(board["pnl_usd"]), d("0.00"))
        self.assertEqual(d(board["pnl_pct"]), d("0.00"))
        self.assertEqual(len(board["cashflows"]), 1)
        self.assertEqual(d(board["cashflows"][0]["amount_usd"]), d("425.44"))

    def test_reconcile_runs_only_once(self):
        self._stale_ledger()
        self.assertIsNotNone(reconcile_capital_basis(self.repo, at=at(3), equity_usd=d("425.44"), mode="live"))
        # 이후 잔고가 줄면 그건 진짜 손실이다 — 다시 맞추지 않는다
        self.assertIsNone(reconcile_capital_basis(self.repo, at=at(4), equity_usd=d("300"), mode="live"))
        board = summarize(self.repo, equity_usd=d("300"), cash_usd=d("300"), now=at(4))
        self.assertEqual(d(board["net_contributed_usd"]), d("425.44"))

    def test_reconcile_keeps_ledger_when_trades_exist(self):
        record_cashflow(self.repo, at=at(), kind="DEPOSIT", amount_usd=d("1000"))
        request = OrderRequest(client_order_id="o1", symbol="NVDA", side="BUY", amount_usd=d("100"), reason="test")
        result = OrderResult(
            client_order_id="o1", status="FILLED", broker_order_id="b1",
            filled_qty=d("1"), avg_price=d("100"), filled_amount=d("100"),
            commission=Decimal("0"), tax=Decimal("0"), filled_at=at(1),
        )
        self.repo.record_order(request, result, mode="live", created_at=at(1))
        self.assertIsNone(reconcile_capital_basis(self.repo, at=at(2), equity_usd=d("640"), mode="live"))
        self.assertEqual(self.repo.net_cashflow(), d("1000"))

    def test_reconcile_skips_paper_fills_in_live_mode(self):
        self._stale_ledger()
        request = OrderRequest(client_order_id="p1", symbol="NVDA", side="BUY", amount_usd=d("80"), reason="test")
        result = OrderResult(
            client_order_id="p1", status="FILLED", broker_order_id="b1",
            filled_qty=d("0.8"), avg_price=d("100"), filled_amount=d("80"),
            commission=Decimal("0"), tax=Decimal("0"), filled_at=at(1),
        )
        self.repo.record_order(request, result, mode="paper", created_at=at(1))
        self.assertIsNotNone(reconcile_capital_basis(self.repo, at=at(3), equity_usd=d("425.44"), mode="live"))

    def test_reset_capital_basis_clears_derived_state(self):
        self._stale_ledger()
        self.repo.ensure_day_state(at(2).date(), d("2125.44"), at(2))
        out = reset_capital_basis(self.repo, at=at(3), equity_usd=d("425.44"))
        self.assertEqual(out["removed_flows"], 2)
        self.assertEqual(out["removed_points"], 2)
        self.assertEqual(out["cleared_days"], 1)
        self.assertIsNone(self.repo.day_state(at(2).date()))
        self.assertEqual(self.repo.net_cashflow(), d("425.44"))
        self.assertEqual(self.repo.equity_points(), [])


if __name__ == "__main__":
    unittest.main()
