"""코스피 엔진(`engine/kr.py`) 사이클 테스트 — 모의매매 · 정수 1주 · 수동 매도 대응."""

from __future__ import annotations

import pathlib
from datetime import date, datetime, timedelta
from decimal import Decimal

from alpha_shield.broker.paper import PaperKrBroker
from alpha_shield.calendar import StaticKrCalendar
from alpha_shield.clock import KST, FixedKrClock
from alpha_shield.config import load_all, load_settings, load_strategy_kr
from alpha_shield.engine.kr import KrEngine
from alpha_shield.marketdata.base import InMemoryMarketData
from alpha_shield.models import Bar, Position, Quote
from alpha_shield.state.db import Database
from alpha_shield.state.repo import Repo

from helpers import make_daily, make_intraday

ROOT = pathlib.Path(__file__).resolve().parents[1]
KR_CALENDAR = ROOT / "config" / "kr_market_calendar_2026.json"
SAMSUNG = "005930"
HYNIX = "000660"
KAKAO = "035720"


def d(value: object) -> Decimal:
    return Decimal(str(value))


def kst(year: int = 2026, month: int = 12, day: int = 1, hour: int = 10, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=KST)


def falling(price: int, count: int = 220) -> list[Bar]:
    """SMA200×0.90 위에서 마지막 3일만 내려 RSI(2) ≤ 15 인 일봉 (ATR ≈ 1.2%)."""
    base = d(price)
    closes = [base] * (count - 7) + [
        base * d("1.06"), base * d("1.05"), base * d("1.04"),
        base * d("1.03"), base * d("1.02"), base * d("1.01"), base,
    ]
    return make_daily(closes, last_day=date(2026, 11, 30), spread="0.006")


class KrHarness:
    def __init__(self, tmp_path, *, now: datetime | None = None, cash: str = "1000000", mode: str = "paper") -> None:
        self.state_dir = tmp_path / "state"
        self.settings = load_settings(env={}, root=ROOT, mode=mode, data_dir=str(self.state_dir))
        _settings, _us, self.guards = load_all(root=ROOT, mode=mode, data_dir=str(self.state_dir))
        self.strategy = load_strategy_kr()
        self.repo = Repo(Database(self.settings.db_path))
        self.clock = FixedKrClock(now or kst())
        self.md = InMemoryMarketData(quotes={}, daily={}, intraday={})
        self.broker = PaperKrBroker(
            d(cash), slippage_bps=d("0"), commission_bps=d("0"), tax_bps=d("0"), clock=self.clock.now
        )
        self.engine = KrEngine(
            mode=mode,
            strategy=self.strategy,
            guards_config=self.guards,
            repo=self.repo,
            broker=self.broker,
            market_data=self.md,
            calendar=StaticKrCalendar(KR_CALENDAR),
            clock=self.clock,
            halt_file=tmp_path / "halt.flag",
        )

    # ---- 시세 준비
    def quote(self, symbol: str, price: object, ago_seconds: int = 5) -> Quote:
        quote = Quote(
            symbol=symbol,
            last_price=d(price),
            timestamp=self.clock.now() - timedelta(seconds=ago_seconds),
            currency="KRW",
        )
        self.md._quotes[symbol] = quote
        return quote

    def dip(self, symbol: str, price: object, hod: object | None = None) -> None:
        """종목을 '눌림 진입 조건' 상태로 만든다 (마지막 3일 하락 + 장중 고점 대비 하락)."""
        price_d = d(price)
        self.md._daily[symbol] = falling(int(price_d))
        self.md._quotes[symbol] = Quote(
            symbol=symbol, last_price=price_d, timestamp=self.clock.now() - timedelta(seconds=5), currency="KRW"
        )
        high = d(hod) if hod is not None else price_d * d("1.015")
        bars = make_intraday([high, high, price_d], price_d, day=self.clock.now().date(), start_hour=9)
        self.md._intraday[symbol] = bars

    def hold(self, symbol: str, qty: object, avg: object, first_entry: date = date(2026, 11, 27)) -> None:
        """로컬 원장과 브로커 보유를 같은 수량으로 맞춘다(수동 매도로 오판하지 않게)."""
        self.repo.save_position(
            Position(symbol, d(qty), d(avg), kst(hour=9, minute=10), first_entry, d("5"))
        )
        self.broker._positions[symbol] = {"qty": d(qty), "avg_price": d(avg)}

    def cycle(self):
        return self.engine.run_cycle()

    def close(self) -> None:
        self.repo.close()


def test_out_of_session_skips(tmp_path):
    h = KrHarness(tmp_path, now=kst(hour=8, minute=30))
    try:
        report = h.cycle()
        assert report.skipped == "before-open"
        assert report.currency == "KRW"
        assert report.buys == ()
    finally:
        h.close()


def test_entry_buys_integer_shares_and_records_position(tmp_path):
    h = KrHarness(tmp_path)
    try:
        h.dip(SAMSUNG, "71000")
        report = h.cycle()
        assert len(report.buys) == 1
        result = report.buys[0]
        assert result.is_filled
        assert result.filled_qty == d("2")     # floor(212,500 / 71,000) = 2주
        position = h.repo.position(SAMSUNG)
        assert position is not None
        assert position.qty == d("2")
        assert position.tp_target_pct == d("5.0")  # VIX 미확인 -> 보수적 +5%
        assert h.broker.cash < d("1000000")
    finally:
        h.close()


def test_expensive_symbol_is_skipped_and_next_ranked_bought(tmp_path):
    h = KrHarness(tmp_path)
    try:
        # 삼성전자(가중치 1.5)는 1주 값이 1차 배정(212,500원)보다 비싸 수량 0 → SK하이닉스 매수
        h.dip(SAMSUNG, "300000")
        h.dip(HYNIX, "200000")
        report = h.cycle()
        symbols = [item.symbol for item in report.buys]
        assert symbols == [HYNIX]
        assert report.buys[0].filled_qty == d("1")
        assert f"{SAMSUNG}:qty-zero" in report.blocked or f"{SAMSUNG}:qty-zero" in " ".join(report.blocked)
        assert h.repo.position(SAMSUNG) is None
        assert h.repo.position(HYNIX) is not None
    finally:
        h.close()


def test_stop_loss_sells_whole_position(tmp_path):
    h = KrHarness(tmp_path)
    try:
        h.hold(SAMSUNG, "5", "100000")
        h.quote(SAMSUNG, "94000")
        report = h.cycle()
        assert len(report.sells) == 1
        filled = h.repo.filled_orders()
        assert any(row.reason == "stop_loss" and row.symbol == SAMSUNG for row in filled)
        assert report.sells[0].filled_qty == d("5")
        assert h.repo.position(SAMSUNG) is None
        assert h.repo.cooldown_reason(SAMSUNG) == "stop_loss_eod"
    finally:
        h.close()


def test_preemptive_exit_in_1510_window(tmp_path):
    h = KrHarness(tmp_path, now=kst(hour=15, minute=12))
    try:
        h.hold(SAMSUNG, "5", "100000")
        h.quote(SAMSUNG, "95200")   # -4.8% (손절 -5.0% 0.5%p 이내)
        report = h.cycle()
        assert len(report.sells) == 1
        assert any(row.reason == "eod_preemptive_stop" for row in h.repo.filled_orders())
        assert h.repo.position(SAMSUNG) is None
    finally:
        h.close()


def test_no_new_buys_in_preemptive_window(tmp_path):
    h = KrHarness(tmp_path, now=kst(hour=15, minute=12))
    try:
        h.dip(SAMSUNG, "71000")
        report = h.cycle()
        assert report.buys == ()
        assert "session:preemptive-window" in report.blocked
    finally:
        h.close()


def test_manual_sell_in_toss_app_frees_slot(tmp_path):
    h = KrHarness(tmp_path)
    try:
        h.repo.save_position(
            Position(KAKAO, d("10"), d("50000"), kst(day=30, hour=10), date(2026, 11, 30), d("5"))
        )
        h.quote(KAKAO, "51000")
        report = h.cycle()
        assert h.repo.position(KAKAO) is None
        assert any("수동 매도" in note for note in report.notes)
        manual = [row for row in h.repo.filled_orders() if row.symbol == KAKAO and row.reason == "manual-close"]
        assert len(manual) == 1
        assert manual[0].filled_qty == d("10")
        assert "reconcile:mismatch" not in report.blocked
    finally:
        h.close()


def test_kill_switch_blocks_daily_loss(tmp_path):
    h = KrHarness(tmp_path)
    try:
        h.repo.ensure_day_state(date(2026, 12, 1), d("1100000"), h.clock.now())
        h.dip(SAMSUNG, "71000")
        report = h.cycle()
        assert report.buys == ()
        assert any(reason.startswith("kill-switch") for reason in report.blocked)
    finally:
        h.close()


def test_order_quantity_never_exceeds_slot_allocation(tmp_path):
    h = KrHarness(tmp_path, cash="3000000")
    try:
        h.dip(SAMSUNG, "71000")   # 3,000,000 -> 1차 637,500 -> 8주 (568,000)
        report = h.cycle()
        assert report.buys[0].filled_qty == d("8")
        assert report.buys[0].filled_amount <= d("637500")
    finally:
        h.close()


def test_reconcile_records_state(tmp_path):
    h = KrHarness(tmp_path)
    try:
        h.cycle()
        state = h.repo.kv_get_json("kr_reconcile_state")
        assert state is not None
        assert state["ok"] is True
    finally:
        h.close()


def test_volume_breakout_buys_integer_shares_in_kospi(tmp_path):
    h = KrHarness(tmp_path)
    try:
        closes = [d("70000")] * 215 + [
            d("71000"), d("70000"), d("71000"), d("70500"), d("71500")
        ]
        h.md._daily[SAMSUNG] = make_daily(closes, last_day=date(2026, 11, 30), spread="0.006")
        now = h.clock.now()
        intraday = [
            Bar(
                timestamp=now - timedelta(minutes=25 - idx),
                open=d("71500"),
                high=d("71600"),
                low=d("71400"),
                close=d("71500"),
                volume=d("1000"),
            )
            for idx in range(20)
        ] + [
            Bar(
                timestamp=now - timedelta(minutes=5 - idx),
                open=d("71500") if idx == 0 else d("72100"),
                high=d("72500"),
                low=d("71500"),
                close=d("72500"),
                volume=d("3500"),
            )
            for idx in range(5)
        ]
        h.md._intraday[SAMSUNG] = intraday
        h.quote(SAMSUNG, "72500")

        report = h.cycle()
        assert len(report.buys) == 1
        assert report.buys[0].symbol == SAMSUNG
        # 1,000,000원 -> 슬롯 425,000원 -> 돌파 80% = 340,000원 -> floor(340,000 / 72,500) = 4주
        assert report.buys[0].filled_qty == d("4")
        pos = h.repo.position(SAMSUNG)
        assert pos is not None
        assert pos.entry_mode == "breakout"
        assert any(row.symbol == SAMSUNG and row.reason == "breakout" for row in h.repo.filled_orders())
    finally:
        h.close()


def test_kr_daily_risk_and_kospi_market_crash_guard(tmp_path):
    h = KrHarness(tmp_path)
    try:
        # 1) 일일 손실 -2.8% (2.5% 한도 초과, 4.0% 킬스위치 미만) -> 신규 매수만 중단
        h.repo.ensure_day_state(date(2026, 12, 1), d("1029000"), h.clock.now())
        h.dip(SAMSUNG, "71000")
        report = h.cycle()
        assert report.buys == ()
        assert "risk:daily-loss-limit" in report.blocked
    finally:
        h.close()

    h2 = KrHarness(tmp_path / "crash")
    try:
        # 2) 코스피 대형주 5종목 동반 -3.0% 급락 -> market:kospi-crash 로 신규 매수 차단
        for sym in ("005930", "000660", "005380", "000270", "035420"):
            h2.md._daily[sym] = make_daily([d("100000")] * 220, last_day=date(2026, 11, 30), spread="0.006")
            h2.quote(sym, "97000")
        report2 = h2.cycle()
        assert report2.buys == ()
        assert "market:kospi-crash" in report2.blocked
    finally:
        h2.close()


def test_kr_fast_defense_interval(tmp_path):
    h = KrHarness(tmp_path / "empty")
    try:
        sleeps = []
        h.engine._sleep = sleeps.append
        h.engine.run_forever(interval_seconds=300, max_cycles=2, fast_interval_seconds=15)
        assert sleeps == [300]
    finally:
        h.close()

    h2 = KrHarness(tmp_path / "holding")
    try:
        sleeps2 = []
        h2.engine._sleep = sleeps2.append
        h2.dip(SAMSUNG, "71000")
        h2.engine.run_forever(interval_seconds=300, max_cycles=2, fast_interval_seconds=15)
        assert h2.repo.positions()
        assert sleeps2 == [15]
    finally:
        h2.close()

def test_kr_take_profit_ignores_us_vix(tmp_path):
    """국장 목표 익절은 미국 VIX 와 무관하게 국장 설정(kr_take_profit_pct)을 쓴다."""
    h = KrHarness(tmp_path)
    try:
        # ^VIX 를 낮게 넣어도(기존 로직이면 +8%) 국장은 +5% 고정
        h.md._closes = {"^VIX": (d("12.0"), kst())}
        h.dip(SAMSUNG, "71000")
        report = h.cycle()
        assert len(report.buys) == 1
        position = h.repo.position(SAMSUNG)
        assert position is not None
        assert position.tp_target_pct == d("5.0")
        assert position.entry_vix is None
    finally:
        h.close()


def test_kr_crash_state_does_not_use_us_vix(tmp_path):
    """미국 VIX 가 폭등해도 코스피 종목이 멀쩡하면 급락으로 보지 않는다."""
    h = KrHarness(tmp_path)
    try:
        h.md._closes = {"^VIX": (d("45.0"), kst())}
        for symbol in (SAMSUNG, HYNIX, KAKAO):
            h.dip(symbol, "71000")
        state = h.engine._kospi_crash_state(h.md._quotes, h.clock.now().date(), h.clock.now())
        assert state.active is False
        assert state.index_symbol == "KOSPI"
    finally:
        h.close()


def test_kr_crash_state_fires_on_broad_kospi_decline(tmp_path):
    h = KrHarness(tmp_path)
    try:
        symbols = list(h.strategy.universe.symbols)
        for idx, symbol in enumerate(symbols[:6]):
            price = d("70000") - d(str(idx * 100))
            h.md._daily[symbol] = make_daily([price] * 220, last_day=date(2026, 11, 30), spread="0.005")
            h.md._quotes[symbol] = Quote(
                symbol=symbol, last_price=price * d("0.96"), timestamp=h.clock.now(), currency="KRW"
            )
        state = h.engine._kospi_crash_state(h.md._quotes, h.clock.now().date(), h.clock.now())
        assert state.active is True
        assert "kospi-crash" in state.reasons
    finally:
        h.close()


def test_kr_exit_config_has_no_unused_force_exit_buffer(tmp_path):
    """미사용 설정(force_exit_buffer_min)은 정리했고, 신호 재전달 RSI 상한은 진입 기준(30)+5 로 둔다."""
    from alpha_shield.config import load_strategy_kr

    strategy = load_strategy_kr()
    assert not hasattr(strategy.exit, "force_exit_buffer_min")
    assert strategy.entry.signal_redelivery_rsi_max == d("35")
    assert strategy.entry.signal_redelivery_rsi_max > strategy.entry.rsi_max


def test_kr_add_blocked_by_abnormal_crash(tmp_path):
    """코스피 물타기 시 당일 비정상 급락(-3×ATR) 종목은 추가 매수가 차단된다."""
    h = KrHarness(tmp_path)
    try:
        h.hold(SAMSUNG, "2", "72000", first_entry=date(2026, 11, 27))
        h.dip(SAMSUNG, "68000", hod="73000")
        h.engine._note_crash(SAMSUNG, h.clock.now().date())
        report = h.cycle()
        assert report.buys == ()
        assert f"{SAMSUNG}:add-abnormal-crash" in report.blocked
    finally:
        h.close()

