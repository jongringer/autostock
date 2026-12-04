import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from helpers import (
    EmptyEarnings,
    EmptyNews,
    FixedEarnings,
    MutableMarketData,
    NoFilings,
    ROOT,
    d,
    et,
    falling_closes,
    make_daily,
    make_intraday,
)

from alpha_shield.broker import DryRunBroker, PaperBroker
from alpha_shield.calendar import StaticUsCalendar
from alpha_shield.clock import FixedClock
from alpha_shield.config import load_guards, load_strategy
from alpha_shield.engine.alerts import Alerter, DecisionLog
from alpha_shield.engine.loop import Engine
from alpha_shield.marketdata.macro import MacroCalendar
from alpha_shield.models import ORDER_STATUS_DRY_RUN, ORDER_STATUS_FILLED, Position
from alpha_shield.numeric import ZERO
from alpha_shield.state.db import Database
from alpha_shield.state.repo import Repo


class Harness:
    def __init__(self, mode="paper", cash="380", now=None, vix="15.5", earnings=None):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.now = now or et(2026, 12, 1, 10, 30)
        self.clock = FixedClock(self.now)
        self.repo = Repo(Database(self.base / "state.db"))
        self.strategy = load_strategy(ROOT / "config" / "strategy.yaml")
        self.guards = load_guards(ROOT / "config" / "guards.yaml")
        self.calendar = StaticUsCalendar(ROOT / "config" / "market_calendar_2026.json")
        self.md = MutableMarketData()
        self.md.set_vix(d(vix))
        self.broker = (
            PaperBroker(d(cash), slippage_bps=d("0"), commission_bps=d("0"), clock=self.clock.now)
            if mode == "paper"
            else DryRunBroker(d(cash), clock=self.clock.now)
        )
        self.halt_file = self.base / "halt.flag"
        self.engine = Engine(
            mode=mode,
            strategy=self.strategy,
            guards_config=self.guards,
            repo=self.repo,
            broker=self.broker,
            market_data=self.md,
            calendar=self.calendar,
            clock=self.clock,
            halt_file=self.halt_file,
            alerter=Alerter(self.base / "alerts.jsonl", clock=self.clock.now),
            decision_log=DecisionLog(self.base / "decisions.jsonl"),
            earnings_provider=earnings or EmptyEarnings(),
            filings_provider=NoFilings(),
            news_provider=EmptyNews(),
            macro_calendar=MacroCalendar(ROOT / "config" / "macro_calendar_2026.json", d("0.5")),
        )
        self._prime_market()

    def _prime_market(self):
        day = self.now.date()
        self.md.set_daily("NVDA", make_daily(falling_closes(), last_day=date(2026, 11, 30)))
        self.md.set_intraday("NVDA", make_intraday([100.0, 100.5], 96, day=day))
        self.md.set_quote("NVDA", 96, at=self.now - timedelta(seconds=10))

    def cycle(self):
        return self.engine.run_cycle()

    def close(self):
        self.repo.close()
        self.tmp.cleanup()

    def orders(self):
        epoch = datetime(1970, 1, 1, tzinfo=self.now.tzinfo)
        return self.repo.orders_since(epoch)


class EnginePaperTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()

    def tearDown(self):
        self.h.close()

    def test_entry_creates_position_and_ledger(self):
        report = self.h.cycle()
        self.assertEqual(len(report.buys), 1)
        self.assertEqual(report.buys[0].status, ORDER_STATUS_FILLED)
        position = self.h.repo.position("NVDA")
        self.assertIsNotNone(position)
        self.assertEqual(position.qty, d("0.841145"))  # 동적 시드: $380 -> 1차 80.75 / 96, 소수 6자리 내림
        self.assertEqual(position.avg_price, d("96"))
        self.assertEqual(position.tp_target_pct, d("8.0"))  # VIX 15.5 < 18
        self.assertEqual(position.entry_vix, d("15.5"))
        self.assertEqual(self.h.broker.account().cash_usd.quantize(d("0.01")), d("299.25"))
        records = self.h.orders()
        self.assertEqual(records[0].side, "BUY")
        self.assertEqual(records[0].status, "FILLED")

    def test_second_slot_entry_selects_higher_score(self):
        day = self.h.now.date()
        # TSLA: 더 깊은 낙폭(-6%) -> 점수 우위, NVDA 는 -4.5%
        self.h.md.set_daily("TSLA", make_daily(falling_closes(), last_day=date(2026, 11, 30)))
        self.h.md.set_intraday("TSLA", make_intraday([100.0], 96, day=day))
        self.h.md.set_quote("TSLA", 96, at=self.h.now - timedelta(seconds=10))
        report = self.h.cycle()
        self.assertEqual(len([r for r in report.buys if r.status == ORDER_STATUS_FILLED]), 2)
        self.assertEqual(self.h.repo.position("TSLA").symbol, "TSLA")
        self.assertEqual(self.h.repo.position("NVDA").symbol, "NVDA")

    def test_take_profit_sells_and_sets_cooldown(self):
        from dataclasses import replace as _replace

        self.h.engine.strategy = _replace(
            self.h.engine.strategy,
            exit=_replace(self.h.engine.strategy.exit, early_trailing_on_profit=False),
        )
        self.h.cycle()
        self.h.clock.advance(300)
        self.h.md.set_quote("NVDA", 103.68, at=self.h.clock.now() - timedelta(seconds=10))  # +8%
        report = self.h.cycle()
        self.assertEqual(len(report.sells), 1)
        self.assertEqual(report.sells[0].client_order_id.split("-")[3][0], "t")
        self.assertIsNone(self.h.repo.position("NVDA"))
        until = self.h.repo.cooldown_until("NVDA")
        self.assertIsNotNone(until)
        self.assertEqual(until, self.h.clock.now() + timedelta(seconds=900))

    def test_stop_loss_sells(self):
        self.h.cycle()
        self.h.clock.advance(300)
        self.h.md.set_quote("NVDA", 91.0, at=self.h.clock.now() - timedelta(seconds=10))  # -5.2%
        report = self.h.cycle()
        self.assertEqual(len(report.sells), 1)
        record = [r for r in self.h.orders() if r.side == "SELL"][0]
        self.assertEqual(record.reason, "stop_loss")

    def test_time_exit_without_quote_still_sells(self):
        self.h.repo.save_position(
            Position("NVDA", d("0.5"), d("100"), et(2026, 11, 16, 10), date(2026, 11, 16), d("8"))
        )
        self.h.broker._positions = {"NVDA": {"qty": d("0.5"), "avg_price": d("100")}}
        self.h.md._quotes.pop("NVDA", None)  # 시세 결측
        report = self.h.cycle()
        self.assertEqual(len(report.sells), 1)
        self.assertEqual(report.sells[0].status, ORDER_STATUS_FILLED)
        record = [r for r in self.h.orders() if r.side == "SELL"][0]
        self.assertEqual(record.reason, "time_exit_no_quote")

    def test_hold_between_stop_and_target(self):
        self.h.cycle()
        self.h.clock.advance(300)
        self.h.md.set_quote("NVDA", 101.0, at=self.h.clock.now() - timedelta(seconds=10))
        report = self.h.cycle()
        self.assertEqual(report.sells, ())
        self.assertIsNotNone(self.h.repo.position("NVDA"))

    def test_add_position_on_dip(self):
        self.h.cycle()
        position = self.h.repo.position("NVDA")
        self.assertEqual(position.add_count, 0)
        self.h.clock.advance(2 * 60 * 60)  # v3.3: 1차 진입 후 최소 2시간 경과
        # 평단 96 대비 -2% (94.08), RSI(2) 는 여전히 낮아야 한다
        closes = falling_closes()
        closes[-1] = d("94.08")
        closes[-2] = d("95.5")
        self.h.md.set_daily("NVDA", make_daily(closes, last_day=date(2026, 11, 30)))
        self.h.md.set_quote("NVDA", 94.08, at=self.h.clock.now() - timedelta(seconds=10))
        report = self.h.cycle()
        updated = self.h.repo.position("NVDA")
        self.assertEqual(updated.add_count, 1)
        self.assertGreater(updated.qty, position.qty)
        self.assertEqual(updated.tp_target_pct, d("8.0"))  # 물타기 후에도 유지

    def test_time_exit_after_ten_trading_days(self):
        self.h.repo.save_position(
            Position("NVDA", d("0.5"), d("100"), et(2026, 11, 16, 10), date(2026, 11, 16), d("8"))
        )
        self.h.broker.update_prices({"NVDA": d("100")})
        self.h.broker._positions = {"NVDA": {"qty": d("0.5"), "avg_price": d("100")}}
        self.h.md.set_quote("NVDA", 100, at=self.h.now - timedelta(seconds=10))
        report = self.h.cycle()
        self.assertTrue(any(result.status == ORDER_STATUS_FILLED for result in report.sells))
        record = [r for r in self.h.orders() if r.side == "SELL"][0]
        self.assertEqual(record.reason, "time_exit")

    def test_sell_priority_before_buy(self):
        # 기존 포지션은 손절, 동시에 신규 후보 존재 -> 매도가 먼저
        self.h.repo.save_position(
            Position("AAPL", d("0.5"), d("100"), et(2026, 12, 1, 10), date(2026, 12, 1), d("8"))
        )
        self.h.broker._positions = {"AAPL": {"qty": d("0.5"), "avg_price": d("100")}}
        self.h.md.set_daily("AAPL", make_daily([100] * 210, last_day=date(2026, 11, 30)))
        self.h.md.set_quote("AAPL", 90, at=self.h.now - timedelta(seconds=10))
        report = self.h.cycle()
        self.assertEqual(len(report.sells), 1)
        self.assertEqual(len(report.buys), 1)
        sides = [record.side for record in self.h.orders()]
        self.assertEqual(sides[0], "SELL")
        self.assertIn("BUY", sides)

    def test_vix_panic_blocks_buys(self):
        self.h.md.set_vix(d("30"))
        report = self.h.cycle()
        self.assertEqual(report.buys, ())
        self.assertIn("market:vix-panic", report.blocked)

    def test_nq_crash_blocks_buys(self):
        self.h.md.set_futures(d("-1.6"))
        report = self.h.cycle()
        self.assertEqual(report.buys, ())
        self.assertIn("market:nq-crash", report.blocked)

    def test_opening_grace_blocks_entry(self):
        self.h.clock.set(et(2026, 12, 1, 9, 40))
        report = self.h.cycle()
        self.assertEqual(report.buys, ())
        self.assertIn("session:opening-grace", report.blocked)

    def test_closing_grace_blocks_entry_but_allows_sell(self):
        self.h.repo.save_position(
            Position("NVDA", d("0.5"), d("100"), et(2026, 12, 1, 10), date(2026, 12, 1), d("8"))
        )
        self.h.broker._positions = {"NVDA": {"qty": d("0.5"), "avg_price": d("100")}}
        self.h.clock.set(et(2026, 12, 1, 14, 50))
        self.h.md.set_quote("NVDA", 90, at=self.h.clock.now() - timedelta(seconds=10))
        report = self.h.cycle()
        self.assertEqual(len(report.sells), 1)
        self.assertIn("session:closing-grace", report.blocked)

    def test_after_1500_cannot_sell_fractional(self):
        self.h.repo.save_position(
            Position("NVDA", d("0.5"), d("100"), et(2026, 12, 1, 10), date(2026, 12, 1), d("8"))
        )
        self.h.broker._positions = {"NVDA": {"qty": d("0.5"), "avg_price": d("100")}}
        self.h.clock.set(et(2026, 12, 1, 15, 5))
        self.h.md.set_quote("NVDA", 90, at=self.h.clock.now() - timedelta(seconds=10))
        report = self.h.cycle()
        self.assertEqual(report.sells, ())
        self.assertIn("NVDA:sell-window-closed", report.blocked)

    def test_stale_quote_blocks_symbol(self):
        self.h.md.set_quote("NVDA", 96, at=self.h.now - timedelta(minutes=16))
        report = self.h.cycle()
        self.assertEqual(report.buys, ())
        self.assertIn("NVDA:quote-stale", report.blocked)

    def test_earnings_today_blocks_symbol(self):
        self.h.engine.earnings_guard = type(self.h.engine.earnings_guard)(
            FixedEarnings({self.h.now.date(): {"NVDA"}}), self.h.guards.events, self.h.calendar
        )
        report = self.h.cycle()
        self.assertEqual(report.buys, ())
        self.assertIn("NVDA:earnings-today", report.blocked)

    def test_kill_switch_blocks_buys_but_allows_sell(self):
        self.h.halt_file.write_text("manual", encoding="utf-8")
        self.h.repo.save_position(
            Position("NVDA", d("0.5"), d("100"), et(2026, 12, 1, 10), date(2026, 12, 1), d("8"))
        )
        self.h.broker._positions = {"NVDA": {"qty": d("0.5"), "avg_price": d("100")}}
        self.h.md.set_quote("NVDA", 90, at=self.h.now - timedelta(seconds=10))
        report = self.h.cycle()
        self.assertEqual(len(report.sells), 1)
        self.assertEqual(report.buys, ())
        self.assertIn("kill-switch:manual", report.blocked)

    def test_manual_close_in_app_is_adopted_and_frees_slot(self):
        # 사용자가 토스 앱에서 직접 매도 -> 브로커 0주. 로컬 슬롯을 정리하고 매수를 재개한다.
        self.h.repo.save_position(
            Position("AAPL", d("0.5"), d("100"), et(2026, 11, 30, 10), date(2026, 11, 30), d("8"))
        )
        self.h.md.set_daily("AAPL", make_daily([100] * 210, last_day=date(2026, 11, 30)))
        self.h.md.set_quote("AAPL", 100, at=self.h.now - timedelta(seconds=10))
        report = self.h.cycle()
        self.assertIsNone(self.h.repo.position("AAPL"))
        self.assertTrue(any("AAPL" in note for note in report.notes))
        manual = [
            row
            for row in self.h.repo.filled_orders()
            if row.symbol == "AAPL" and row.reason == "manual-close"
        ]
        self.assertEqual(len(manual), 1)
        self.assertNotIn("reconcile-mismatch", report.blocked)

    def test_broker_only_position_blocks_buys(self):
        # 브로커에만 있는 보유(수동 매수 추정) -> 불일치로 남겨 신규 매수를 멈춘다.
        self.h.broker._positions = {"AAPL": {"qty": d("0.5"), "avg_price": d("100")}}
        self.h.md.set_daily("AAPL", make_daily([100] * 210, last_day=date(2026, 11, 30)))
        self.h.md.set_quote("AAPL", 100, at=self.h.now - timedelta(seconds=10))
        report = self.h.cycle()
        self.assertEqual(report.buys, ())
        self.assertIn("reconcile-mismatch", report.blocked)
        state = self.h.repo.kv_get_json("reconcile_state")
        self.assertFalse(state["ok"])

    def test_bootstrap_reconciles_even_after_same_day_state(self):
        # 같은 날짜에 이미 '일치'로 기록되어 있어도 재시작(bootstrap)은 다시 대조한다
        self.h.repo.kv_set_json("reconcile_state", {"date": self.h.now.date().isoformat(), "ok": True})
        self.h.repo.save_position(
            Position("AAPL", d("0.5"), d("100"), et(2026, 12, 1, 10), date(2026, 12, 1), d("8"))
        )
        self.h.engine.bootstrap()
        state = self.h.repo.kv_get_json("reconcile_state")
        self.assertFalse(state["ok"])
        self.assertIn("AAPL", state["mismatches"][0])

    def test_daily_loss_limit_blocks_buys(self):
        self.h.repo.ensure_day_state(self.h.now.date(), d("400"), self.h.now)
        report = self.h.cycle()
        self.assertEqual(report.buys, ())
        self.assertIn("risk:daily-loss-limit", report.blocked)

    def test_signal_created_and_consumed(self):
        self.h.cycle()
        signals = self.h.repo.signals("CONSUMED")
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0].symbol, "NVDA")

    def test_decision_log_written(self):
        self.h.cycle()
        path = self.h.base / "decisions.jsonl"
        self.assertTrue(path.exists())
        self.assertIn("NVDA", path.read_text(encoding="utf-8"))


class EngineDryRunTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness(mode="dry-run")

    def tearDown(self):
        self.h.close()

    def test_dry_run_sends_nothing(self):
        report = self.h.cycle()
        self.assertEqual(len(report.buys), 1)
        self.assertEqual(report.buys[0].status, ORDER_STATUS_DRY_RUN)
        self.assertEqual(self.h.broker.intents[0].symbol, "NVDA")
        self.assertIsNone(self.h.repo.position("NVDA"))
        self.assertEqual(self.h.broker.account().cash_usd, d("380"))


class PendingBroker(PaperBroker):
    """첫 주문을 PENDING 으로 돌려주고, 다음 조회에서 체결된 것으로 보고한다."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.calls = 0
        self.pending = None

    def place_order(self, request):
        self.calls += 1
        if self.calls == 1:
            from alpha_shield.models import OrderResult

            self.pending = request
            return OrderResult(client_order_id=request.client_order_id, status="PENDING", broker_order_id="P-1")
        return super().place_order(request)

    def get_order(self, broker_order_id):
        from alpha_shield.models import OrderResult

        if broker_order_id == "P-1" and self.pending is not None:
            return OrderResult(
                client_order_id=self.pending.client_order_id,
                status="FILLED",
                broker_order_id="P-1",
                filled_qty=d("0.85"),
                avg_price=d("100"),
                filled_amount=d("85"),
                commission=ZERO,
                filled_at=self._clock(),
            )
        return None


class EnginePendingSyncTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.h.broker = PendingBroker(d("380"), slippage_bps=d("0"), commission_bps=d("0"), clock=self.h.clock.now)
        self.h.engine.broker = self.h.broker

    def tearDown(self):
        self.h.close()

    def test_pending_buy_is_synced_next_cycle(self):
        report = self.h.cycle()
        self.assertEqual(report.buys[0].status, "PENDING")
        self.assertIsNone(self.h.repo.position("NVDA"))
        self.h.clock.advance(300)
        self.h.md.set_quote("NVDA", 100, at=self.h.clock.now() - timedelta(seconds=10))
        self.h.cycle()
        position = self.h.repo.position("NVDA")
        self.assertIsNotNone(position)
        self.assertEqual(position.qty, d("0.85"))
        self.assertEqual(position.avg_price, d("100"))
        record = self.h.repo.order_by_client_id(report.buys[0].client_order_id)
        self.assertEqual(record.status, "FILLED")


class EngineMarketClosedTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness(now=et(2026, 11, 26, 11, 0))  # 추수감사절

    def tearDown(self):
        self.h.close()

    def test_holiday_skips(self):
        report = self.h.cycle()
        self.assertEqual(report.skipped, "market-holiday")
        self.assertEqual(report.buys, ())


class EngineFastLoopTests(unittest.TestCase):
    def test_empty_positions_sleeps_normal_interval(self):
        h = Harness()
        try:
            sleeps = []
            h.engine._sleep = sleeps.append
            # 매수 후보가 없도록 모든 종목 시세를 높게 설정
            for sym in h.engine.strategy.universe.symbols:
                h.md.set_quote(sym, 200, at=h.clock.now() - timedelta(seconds=10))
            h.engine.run_forever(interval_seconds=300, max_cycles=2, fast_interval_seconds=15)
            self.assertEqual(sleeps, [300])
        finally:
            h.close()

    def test_open_position_sleeps_fast_interval_when_market_open(self):
        h = Harness()
        try:
            sleeps = []
            h.engine._sleep = sleeps.append
            h.engine.run_forever(interval_seconds=300, max_cycles=2, fast_interval_seconds=15)
            # 1사이클에서 NVDA 매수가 체결되어 2사이클 대기 시 15초 초고속 방어 모드로 전환
            self.assertTrue(h.repo.positions())
            self.assertEqual(sleeps, [15])
        finally:
            h.close()

    def test_open_position_sleeps_normal_interval_when_market_closed(self):
        h = Harness(now=et(2026, 11, 26, 11, 0))  # 휴장일
        try:
            sleeps = []
            h.engine._sleep = sleeps.append
            h.repo.save_position(
                Position(
                    symbol="NVDA",
                    qty=d("1"),
                    avg_price=d("100"),
                    entry_at=h.clock.now() - timedelta(days=1),
                    first_entry_date=date(2026, 11, 25),
                    tp_target_pct=d("8"),
                )
            )
            h.engine.run_forever(interval_seconds=300, max_cycles=2, fast_interval_seconds=15)
            self.assertEqual(sleeps, [300])
        finally:
            h.close()

    def test_premarket_queue_or_near_open_switches_to_fast_interval(self):
        from alpha_shield.engine.loop import KV_PREMARKET_QUEUE, resolve_loop_interval

        # 개장 3분 전(09:27 ET) + 보유 포지션 있음 → 15초 변속
        h = Harness(now=et(2026, 12, 1, 9, 27))
        try:
            h.repo.save_position(
                Position(
                    symbol="NVDA",
                    qty=d("1"),
                    avg_price=d("100"),
                    entry_at=h.clock.now() - timedelta(days=1),
                    first_entry_date=date(2026, 11, 30),
                    tp_target_pct=d("8"),
                )
            )
            self.assertEqual(resolve_loop_interval(h.engine, 300, 15, skipped="before-open"), 15)
        finally:
            h.close()

        # 개장 30분 전(09:00 ET)이라도 예약 매도 큐가 있으면 15초 변속
        h2 = Harness(now=et(2026, 12, 1, 9, 0))
        try:
            h2.repo.kv_set_json(KV_PREMARKET_QUEUE, [{"symbol": "NVDA", "reason": "stop_loss"}])
            self.assertEqual(resolve_loop_interval(h2.engine, 300, 15, skipped="before-open"), 15)
        finally:
            h2.close()

    def test_premarket_queue_respects_atr_stop_loss(self):
        """ATR이 6%인 종목(정규장 손절 -9%)은 프리마켓 -5.5%에서 예약 매도 큐에 들어가지 않는다."""
        from alpha_shield.models import Bar

        h = Harness(now=et(2026, 12, 1, 9, 10))
        try:
            h.repo.save_position(
                Position(
                    symbol="NVDA",
                    qty=d("1"),
                    avg_price=d("100"),
                    entry_at=et(2026, 11, 30, 10, 0),
                    first_entry_date=date(2026, 11, 30),
                    tp_target_pct=d("8"),
                )
            )
            # ATR ~ 6% 일봉 구성 (고저폭 6달러 / 종가 100)
            bars = [
                Bar(
                    timestamp=et(2026, 11, 1, 16, 0) + timedelta(days=i),
                    open=d("100"),
                    high=d("103"),
                    low=d("97"),
                    close=d("100"),
                    volume=d("100000"),
                )
                for i in range(30)
            ]
            h.md.set_daily("NVDA", bars)
            h.md.set_quote("NVDA", 94.5, at=h.clock.now() - timedelta(seconds=10))  # -5.5%
            report = h.cycle()
            self.assertEqual(report.notes, ())
            self.assertEqual(h.engine._premarket_queue(), [])
        finally:
            h.close()

    def test_add_blocked_by_abnormal_crash_and_symbol_guard(self):
        """물타기 시 당일 비정상 급락(abnormal-crash) 및 개별 종목 가드(실적 등)가 차단된다."""
        from alpha_shield.models import GuardDecision

        h = Harness()
        try:
            h.cycle()  # 1차 NVDA 진입
            self.assertEqual(h.repo.position("NVDA").add_count, 0)
            h.clock.advance(2 * 60 * 60)
            closes = falling_closes()
            closes[-1] = d("94.08")
            closes[-2] = d("95.5")
            h.md.set_daily("NVDA", make_daily(closes, last_day=date(2026, 11, 30)))
            h.md.set_quote("NVDA", 94.08, at=h.clock.now() - timedelta(seconds=10))
            # (1) 개별 종목 가드(실적 D-1 등)가 차단하면 물타기 불가
            h.engine._symbol_guards = lambda sym, today: GuardDecision(False, "earnings-block")
            report1 = h.cycle()
            self.assertEqual(report1.buys, ())
            self.assertIn("NVDA:add-earnings-block", report1.blocked)
            self.assertEqual(h.repo.position("NVDA").add_count, 0)

            # (2) 당일 비정상 급락 목록에 있으면 물타기 불가
            h.engine._symbol_guards = lambda sym, today: GuardDecision(True, "ok")
            h.engine._note_crash_guard("NVDA", date(2026, 12, 1))
            report2 = h.cycle()
            self.assertEqual(report2.buys, ())
            self.assertIn("NVDA:add-abnormal-crash", report2.blocked)
            self.assertEqual(h.repo.position("NVDA").add_count, 0)
        finally:
            h.close()

    def test_live_mode_adopts_cross_device_broker_positions(self):
        """live 모드에서는 다른 기기(스마트폰)가 매수해 둔 브로커 유니버스 보유분을 불일치 정지 대신 자동 이어받는다."""
        from alpha_shield.reporting.performance import closed_trades

        h = Harness()
        try:
            h.engine.mode = "live"
            h.broker._positions = {
                "AAPL": {"qty": d("0.260623"), "avg_price": d("239.10")},
                "AMZN": {"qty": d("0.351406"), "avg_price": d("208.50")},
            }
            h.broker._cash = d("244.62")
            h.md.set_daily("AAPL", make_daily([240] * 210, last_day=date(2026, 11, 30)))
            h.md.set_daily("AMZN", make_daily([210] * 210, last_day=date(2026, 11, 30)))
            h.md.set_quote("AAPL", 240.0, at=h.clock.now() - timedelta(seconds=10))
            h.md.set_quote("AMZN", 209.0, at=h.clock.now() - timedelta(seconds=10))

            h.engine.bootstrap()
            self.assertIsNotNone(h.repo.position("AAPL"))
            self.assertIsNotNone(h.repo.position("AMZN"))
            self.assertEqual(h.repo.position("AAPL").qty, d("0.260623"))
            self.assertEqual(h.repo.position("AMZN").qty, d("0.351406"))
            state = h.repo.kv_get_json("reconcile_state")
            self.assertTrue(state["ok"])

            # 이후 이 기기에서 손절/익절 매도가 체결되면 device-sync 매수 로트와 짝지어 닫힌 거래로 집계된다.
            h.clock.advance(300)
            h.md.set_quote("AAPL", 220.0, at=h.clock.now() - timedelta(seconds=10))  # 손절 발동
            report = h.cycle()
            self.assertEqual(len(report.sells), 1)
            self.assertIsNone(h.repo.position("AAPL"))
            self.assertEqual(len(closed_trades(h.repo)), 1)
        finally:
            h.close()

    def test_closing_grace_switches_to_normal_300s_interval(self):
        """15:00~16:00 ET(소수점 매수·매도 모두 마감) 구간에서는 보유 종목이 있어도 300초 저전력 대기로 전환한다."""
        from alpha_shield.engine.loop import resolve_loop_interval

        h = Harness(now=et(2026, 12, 1, 15, 30))
        try:
            h.repo.save_position(
                Position(
                    symbol="AAPL",
                    qty=d("0.26"),
                    avg_price=d("346"),
                    entry_at=et(2026, 12, 1, 10, 0),
                    first_entry_date=date(2026, 12, 1),
                    tp_target_pct=d("5"),
                )
            )
            self.assertEqual(resolve_loop_interval(h.engine, 300, 15, skipped=None), 300)
        finally:
            h.close()

    def test_device_sync_does_not_trip_duplicate_order_kill_switch(self):
        """기기 간 동기화(device-sync) 직후 5분 내 실제 매수가 나가도 중복 주문 Kill Switch가 오작동하지 않는다."""
        h = Harness()
        try:
            h.engine.mode = "live"
            h.broker._positions = {"AAPL": {"qty": d("0.26"), "avg_price": d("239")}}
            h.engine.bootstrap()
            # 동기화 직후 1분 뒤 AAPL BUY 시도
            now = h.clock.advance(60)
            self.assertTrue(h.engine.rate_guard.check("AAPL", "BUY", now).allowed)
            self.assertTrue(h.engine.kill_switch.note_order_attempt("AAPL", "BUY", now).allowed)
            self.assertFalse(h.engine.kill_switch.active)
        finally:
            h.close()


if __name__ == "__main__":
    unittest.main()
