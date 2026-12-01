"""프리·애프터마켓 시세·갭 가드 테스트 (2026-12-02).

- Yahoo 차트(includePrePost) 파싱: 프리/애프터/야간/stale/힘든 응답
- 갭 가드 상태 계산과 kv 왕복
- 엔진: 개장 직후 `premarket-gap` 매수 차단과 창 만료
- 웹: 보드 요약(`extended`)과 종목별 PRE/POST 갭 표시
- 캘린더: 4세션(프리·정규·애프터·야간) 판정
"""

from __future__ import annotations

import tempfile
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from helpers import ROOT, FakeHTTP, d, et, json_response, make_daily, make_intraday

from alpha_shield.broker import PaperBroker
from alpha_shield.calendar import SessionGuard, StaticUsCalendar
from alpha_shield.clock import FixedClock
from alpha_shield.config import ExtendedGuardConfig, load_guards, load_strategy
from alpha_shield.engine.alerts import Alerter, DecisionLog
from alpha_shield.engine.loop import Engine
from alpha_shield.guards.gap import (
    evaluate_gap_guard,
    gap_state_from_dict,
    in_open_block_window,
)
from alpha_shield.marketdata.base import InMemoryMarketData
from alpha_shield.marketdata.macro import MacroCalendar
from alpha_shield.marketdata.yahoo import YahooMarketData, parse_extended_quote
from alpha_shield.models import Bar, ExtendedQuote, Position, Quote
from alpha_shield.state.db import Database
from alpha_shield.state.repo import Repo
from alpha_shield.web import WebApp

DAY = date(2026, 12, 1)


def _epoch(value: datetime) -> int:
    return int(value.timestamp())


def _bar(at: datetime, price: object) -> Bar:
    price_d = d(price)
    return Bar(timestamp=at, open=price_d, high=price_d, low=price_d, close=price_d)


def _meta(day: date = DAY, previous_close: object = "100", regular_price: object = "100") -> dict:
    return {
        "chartPreviousClose": float(previous_close),
        "previousClose": float(previous_close),
        "regularMarketPrice": float(regular_price),
        "currentTradingPeriod": {
            "pre": {"start": _epoch(et(day.year, day.month, day.day, 4, 0)), "end": _epoch(et(day.year, day.month, day.day, 9, 30))},
            "regular": {
                "start": _epoch(et(day.year, day.month, day.day, 9, 30)),
                "end": _epoch(et(day.year, day.month, day.day, 16, 0)),
            },
            "post": {
                "start": _epoch(et(day.year, day.month, day.day, 16, 0)),
                "end": _epoch(et(day.year, day.month, day.day, 20, 0)),
            },
        },
    }


def _regular_and_pre(day: date = DAY) -> list[Bar]:
    bars = [_bar(et(day.year, day.month, day.day, 9, 45 + i), 100) for i in range(10)]
    bars += [_bar(et(day.year, day.month, day.day, 15, 55), 100), _bar(et(day.year, day.month, day.day, 15, 59), 100)]
    bars += [_bar(et(day.year, day.month, day.day, 8, 0), 99), _bar(et(day.year, day.month, day.day, 8, 30), 97.5)]
    return sorted(bars, key=lambda item: item.timestamp)


# ---------------------------------------------------------------- Yahoo 파싱
def test_parse_premarket_gap_against_previous_close():
    bars = _regular_and_pre()
    bars += [_bar(et(2026, 12, 1, 9, 2), 98.0)]
    quote = parse_extended_quote("NVDA", _meta(), bars, et(2026, 12, 1, 9, 5))
    assert quote.session == "pre"
    assert quote.price == d("98.0")
    assert quote.reference_close == d("100")
    assert quote.change_pct == d("-2.0000")
    assert quote.stale is False


def test_parse_aftermarket_gap_against_same_day_close():
    bars = _regular_and_pre()
    bars += [_bar(et(2026, 12, 1, 16, 30), 101), _bar(et(2026, 12, 1, 17, 5), 98.5)]
    quote = parse_extended_quote("NVDA", _meta(regular_price="100"), bars, et(2026, 12, 1, 17, 10))
    assert quote.session == "post"
    assert quote.price == d("98.5")
    assert quote.reference_close == d("100")
    assert quote.change_pct == d("-1.5000")


def test_parse_regular_session_has_no_extended_quote():
    quote = parse_extended_quote("NVDA", _meta(), _regular_and_pre(), et(2026, 12, 1, 11, 0))
    assert quote.session == ""
    assert quote.price is None and quote.change_pct is None


def test_parse_without_extended_prints_returns_none_not_zero():
    quote = parse_extended_quote("NVDA", _meta(), _regular_and_pre(), et(2026, 12, 1, 17, 30))
    assert quote.session == "post"
    assert quote.price is None
    assert quote.change_pct is None  # 체결이 없으면 0% 로 채우지 않는다


def test_parse_stale_extended_data_is_dropped():
    """주말에 지난 금요일 애프터마켓을 오늘 값으로 오인하지 않는다."""
    bars = _regular_and_pre()
    bars += [_bar(et(2026, 12, 1, 19, 0), 90)]
    quote = parse_extended_quote("NVDA", _meta(), bars, et(2026, 12, 5, 12, 0))
    assert quote.session == ""
    assert quote.price is None
    assert quote.stale is True


def test_parse_overnight_session_uses_regular_close():
    bars = _regular_and_pre()
    bars += [_bar(et(2026, 12, 1, 21, 30), 102), _bar(et(2026, 12, 1, 23, 10), 103)]
    quote = parse_extended_quote("NVDA", _meta(), bars, et(2026, 12, 1, 23, 15))
    assert quote.session == "overnight"
    assert quote.price == d("103")
    assert quote.change_pct == d("3.0000")


def test_parse_force_pre_reads_premarket_during_regular_hours():
    """개장 직후(10:00)에 프리마켓 갭을 다시 읽을 때."""
    bars = _regular_and_pre()
    quote = parse_extended_quote(
        "NVDA", _meta(), bars, et(2026, 12, 1, 10, 0), force_session="pre"
    )
    assert quote.session == "pre"
    assert quote.price == d("97.5")
    assert quote.change_pct == d("-2.5000")


def test_parse_broken_meta_returns_empty_quote():
    quote = parse_extended_quote("NVDA", {}, _regular_and_pre(), et(2026, 12, 1, 9, 0))
    assert quote.session == "" and quote.price is None


def test_yahoo_extended_quotes_requests_prepost_chart():
    http = FakeHTTP()
    payload = {
        "chart": {
            "result": [
                {
                    "meta": _meta(previous_close="100"),
                    "timestamp": [_epoch(bar.timestamp) for bar in _regular_and_pre()],
                    "indicators": {
                        "quote": [
                            {
                                "open": [float(bar.open) for bar in _regular_and_pre()],
                                "high": [float(bar.high) for bar in _regular_and_pre()],
                                "low": [float(bar.low) for bar in _regular_and_pre()],
                                "close": [float(bar.close) for bar in _regular_and_pre()],
                                "volume": [1000] * len(_regular_and_pre()),
                            }
                        ]
                    },
                }
            ]
        }
    }
    http.on("finance.yahoo.com", json_response(payload))
    md = YahooMarketData(
        http, min_interval=0, sleep=lambda _s: None, clock=lambda: et(2026, 12, 1, 9, 10)
    )
    quotes = md.extended_quotes(["NVDA"])
    call = http.find("finance.yahoo.com")
    assert call is not None
    assert call.params["includePrePost"] == "true"
    assert quotes["NVDA"].session == "pre"
    assert quotes["NVDA"].change_pct == d("-2.5000")
    # 일반 시세 호출(includePrePost=false)과 캐시 키가 섞이지 않는다
    md.quotes(["NVDA"])
    assert http.all("finance.yahoo.com")[-1].params["includePrePost"] == "false"


# ---------------------------------------------------------------- 갭 가드
def test_gap_guard_blocks_symbol_and_index():
    cfg = ExtendedGuardConfig()
    quotes = {
        "QQQ": ExtendedQuote("QQQ", "pre", d("98"), d("100")),
        "NVDA": ExtendedQuote("NVDA", "pre", d("97.4"), d("100")),
        "AAPL": ExtendedQuote("AAPL", "pre", d("99.5"), d("100")),
    }
    state = evaluate_gap_guard(quotes, cfg, now=et(2026, 12, 1, 9, 0), trade_date=DAY)
    assert state.index_gap_pct == d("-2.0000")
    assert state.index_blocked is True
    assert state.blocks("AAPL") is True  # 지수가 밀리면 전 종목
    assert set(state.blocked_symbols) == {"NVDA"}  # QQQ -2.0% 는 종목 임계(-2.5%) 미달

    calm = {
        "QQQ": ExtendedQuote("QQQ", "pre", d("100.2"), d("100")),
        "NVDA": ExtendedQuote("NVDA", "pre", d("97.4"), d("100")),
        "AAPL": ExtendedQuote("AAPL", "pre", d("99.9"), d("100")),
    }
    state = evaluate_gap_guard(calm, cfg, now=et(2026, 12, 1, 9, 0), trade_date=DAY)
    assert state.index_blocked is False
    assert state.blocked_symbols == ("NVDA",)
    assert state.blocks("AAPL") is False and state.blocks("NVDA") is True


def test_gap_guard_ignores_unconfirmed_and_below_threshold():
    cfg = ExtendedGuardConfig()
    quotes = {
        "QQQ": ExtendedQuote("QQQ", "pre", None, d("100")),
        "NVDA": ExtendedQuote("NVDA", "pre", d("97.6"), d("100")),  # -2.4% (임계 미달)
    }
    state = evaluate_gap_guard(quotes, cfg, now=et(2026, 12, 1, 9, 0), trade_date=DAY)
    assert state.active is False


def test_gap_state_dict_roundtrip_and_corrupt_payload():
    cfg = ExtendedGuardConfig()
    state = evaluate_gap_guard(
        {"QQQ": ExtendedQuote("QQQ", "post", d("97"), d("100"))},
        cfg,
        now=et(2026, 12, 1, 17, 0),
        trade_date=DAY,
        session="post",
    )
    restored = gap_state_from_dict(state.to_dict())
    assert restored is not None
    assert restored.trade_date == DAY
    assert restored.index_blocked is True
    assert restored.index_gap_pct == d("-3.0000")
    assert restored.session == "post"
    assert gap_state_from_dict(None) is None
    assert gap_state_from_dict({"symbol_gaps": "broken"}) is not None  # 형식 오류는 빈 갭으로


def test_in_open_block_window():
    window_start = et(2026, 12, 1, 9, 30)
    assert in_open_block_window(et(2026, 12, 1, 9, 31), window_start, 30) is True
    assert in_open_block_window(et(2026, 12, 1, 9, 59), window_start, 30) is True
    assert in_open_block_window(et(2026, 12, 1, 10, 0), window_start, 30) is False
    assert in_open_block_window(et(2026, 12, 1, 9, 20), window_start, 30) is False


# ---------------------------------------------------------------- 캘린더 4세션
def test_static_calendar_exposes_pre_post_overnight_sessions():
    cal = StaticUsCalendar(ROOT / "config" / "market_calendar_2026.json")
    window = cal.session_on(date(2026, 12, 7))
    assert window is not None
    assert window.pre_start == et(2026, 12, 7, 4, 0)
    assert window.post_end == et(2026, 12, 7, 20, 0)
    assert window.overnight_start == et(2026, 12, 6, 21, 0)
    assert window.overnight_end == et(2026, 12, 7, 3, 55)
    assert cal.session_at(et(2026, 12, 7, 6, 0)) == "pre"
    assert cal.session_at(et(2026, 12, 7, 11, 0)) == "regular"
    assert cal.session_at(et(2026, 12, 7, 17, 0)) == "post"
    assert cal.session_at(et(2026, 12, 7, 23, 0)) == "overnight"  # 12-08 거래일 야간장
    assert cal.session_at(et(2026, 12, 8, 2, 0)) == "overnight"
    # 표시용일 뿐 — 정규장 판정(주문)은 그대로 09:30~16:00 이다
    guard = SessionGuard(cal, load_guards(ROOT / "config" / "guards.yaml"))
    assert guard.evaluate(et(2026, 12, 8, 2, 0)).is_open is False


def test_calendar_before_overnight_launch_has_no_overnight_window():
    cal = StaticUsCalendar(ROOT / "config" / "market_calendar_2026.json")
    window = cal.session_on(date(2026, 12, 4))
    assert window is not None
    assert window.overnight_start is None
    assert cal.session_at(et(2026, 12, 4, 23, 0)) == ""


# ---------------------------------------------------------------- 엔진
class EngineHarness:
    def __init__(self, now: datetime) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.now = now
        self.clock = FixedClock(now)
        self.repo = Repo(Database(base / "state.db"))
        self.strategy = load_strategy(ROOT / "config" / "strategy.yaml")
        self.guards = load_guards(ROOT / "config" / "guards.yaml")
        self.calendar = StaticUsCalendar(ROOT / "config" / "market_calendar_2026.json")
        self.extended: dict[str, ExtendedQuote] = {}
        self.md = _GapMarket(self)
        self.broker = PaperBroker(
            d("380"), slippage_bps=d("0"), commission_bps=d("0"), clock=self.clock.now
        )
        self.engine = Engine(
            mode="paper",
            strategy=self.strategy,
            guards_config=self.guards,
            repo=self.repo,
            broker=self.broker,
            market_data=self.md,
            calendar=self.calendar,
            clock=self.clock,
            halt_file=base / "halt.flag",
            alerter=Alerter(base / "alerts.jsonl", clock=self.clock.now),
            decision_log=DecisionLog(base / "decisions.jsonl"),
            macro_calendar=MacroCalendar(ROOT / "config" / "macro_calendar_2026.json", d("0.5")),
        )
        self._prime()

    def _prime(self) -> None:
        day = self.now.date()
        self.md.quotes_map["NVDA"] = Quote("NVDA", d("96"), self.now)
        self.md.daily_map["NVDA"] = make_daily(
            [d("100.5")] * 217 + [d("99"), d("98"), d("97")], last_day=date(2026, 11, 30)
        )
        self.md.intraday_map["NVDA"] = make_intraday([100.0, 100.5], 96, day=day)

    def set_gap(self, symbol: str, pct: str, session: str = "pre") -> None:
        reference = d("100")
        price = reference * (Decimal(1) + d(pct) / Decimal(100))
        self.extended[symbol] = ExtendedQuote(symbol, session, price, reference, self.now)

    def advance_to(self, when: datetime) -> None:
        self.clock.to(when)
        self.now = when
        self.md.quotes_map["NVDA"] = Quote("NVDA", d("96"), when)
        self.md.intraday_map["NVDA"] = make_intraday([100.0, 100.5], 96, day=when.date())

    def close(self) -> None:
        self.repo.close()
        self.tmp.cleanup()


class _GapMarket:
    """기존 시세 + 프리/애프터 시세를 함께 주는 시세 스텁."""

    def __init__(self, harness: EngineHarness) -> None:
        self.h = harness
        self.quotes_map: dict[str, Quote] = {}
        self.daily_map: dict[str, list[Bar]] = {}
        self.intraday_map: dict[str, list[Bar]] = {}
        self.extended_calls: list[str] = []

    def quotes(self, symbols):
        return {symbol: self.quotes_map[symbol] for symbol in symbols if symbol in self.quotes_map}

    def daily_bars(self, symbol, count=250):
        return self.daily_map.get(symbol, [])[-count:]

    def intraday_bars(self, symbol, minutes=390):
        return self.intraday_map.get(symbol, [])[-minutes:]

    def futures_change_pct(self, symbol):
        return d("0.4") if symbol == "NQ=F" else d("0.1")

    def last_daily_close(self, symbol):
        return (d("15.5"), et(2026, 11, 30, 16, 0)) if symbol == "^VIX" else None

    def last_price(self, symbol):
        return d("15.5") if symbol == "^VIX" else None

    def extended_quotes(self, symbols, *, session="auto"):
        self.extended_calls.append(session)
        return {symbol: self.h.extended[symbol] for symbol in symbols if symbol in self.h.extended}


def test_engine_measures_premarket_gap_and_blocks_symbol_at_open():
    h = EngineHarness(et(2026, 12, 1, 9, 0))
    try:
        h.set_gap("QQQ", "-0.6")
        h.set_gap("NVDA", "-3.2")
        first = h.engine.run_cycle()
        assert first.skipped == "before-open"
        state = h.engine.gap_guard_state(DAY)
        assert state is not None
        assert state.session == "pre"
        assert state.blocked_symbols == ("NVDA",)
        assert state.index_blocked is False
        assert h.repo.kv_get_json("premarket_gap")["trade_date"] == DAY.isoformat()

        # 개장 20분 뒤(매수 창 안, 갭 가드 창 안) → NVDA 만 차단
        h.advance_to(et(2026, 12, 1, 9, 50))
        report = h.engine.run_cycle()
        assert any(item == "NVDA:premarket-gap" for item in report.blocked)
        assert all(getattr(result, "symbol", "") != "NVDA" for result in report.buys)

        # 창(30분)을 지나면 풀린다
        h.advance_to(et(2026, 12, 1, 10, 1))
        report = h.engine.run_cycle()
        assert not any("premarket-gap" in item for item in report.blocked)
    finally:
        h.close()


def test_engine_index_gap_blocks_all_buys_for_window():
    h = EngineHarness(et(2026, 12, 1, 9, 0))
    try:
        h.set_gap("QQQ", "-1.9")
        h.set_gap("NVDA", "-0.4")
        h.engine.run_cycle()  # 프리마켓 측정
        h.advance_to(et(2026, 12, 1, 9, 50))
        report = h.engine.run_cycle()
        assert "market:premarket-gap" in report.blocked
        assert report.buys == ()
    finally:
        h.close()


def test_engine_without_gap_data_keeps_trading():
    """프리/애프터 시세를 못 받아도 매매를 막지 않는다(기존 가드가 fail-closed 담당)."""
    h = EngineHarness(et(2026, 12, 1, 9, 0))
    try:
        h.engine.run_cycle()
        assert h.engine.gap_guard_state(DAY) is None
        h.advance_to(et(2026, 12, 1, 9, 50))
        report = h.engine.run_cycle()
        assert not any("premarket-gap" in item for item in report.blocked)
        assert len(report.buys) == 1  # 갭 자료가 없으면 평소대로 산다
    finally:
        h.close()


def test_engine_ignores_yesterdays_gap_state():
    h = EngineHarness(et(2026, 12, 1, 9, 0))
    try:
        h.set_gap("QQQ", "-2.4")
        h.engine.run_cycle()
        stored = h.repo.kv_get_json("premarket_gap")
        stored["trade_date"] = "2026-11-28"
        h.repo.kv_set_json("premarket_gap", stored)
        h.extended.clear()  # 개장 직후 재측정도 값이 없도록
        h.advance_to(et(2026, 12, 1, 9, 50))
        report = h.engine.run_cycle()
        assert not any("premarket-gap" in item for item in report.blocked)
    finally:
        h.close()


# ---------------------------------------------------------------- 웹 보드
def test_board_status_shows_pre_and_post_gap_and_guard():
    tmp = tempfile.TemporaryDirectory()
    base = Path(tmp.name)
    state_dir = base / "state"
    from alpha_shield.config import load_all, load_settings

    settings, strategy, guards = load_all(root=ROOT, mode="dry-run", data_dir=str(state_dir))
    clock = FixedClock(et(2026, 12, 1, 8, 40))
    now = clock.now()
    quotes = {}
    daily = {}
    intraday = {}
    for symbol in strategy.universe.symbols:
        quotes[symbol] = Quote(symbol, d("100"), now)
        daily[symbol] = make_daily([d("100")] * 220, last_day=date(2026, 11, 28))
        intraday[symbol] = make_intraday([100.0], 100, day=now.date())
    extended = {
        symbol: ExtendedQuote(symbol, "pre", d("100"), d("100"), now) for symbol in strategy.universe.symbols
    }
    extended["QQQ"] = ExtendedQuote("QQQ", "pre", d("98.4"), d("100"), now)  # -1.6%
    extended["NVDA"] = ExtendedQuote("NVDA", "pre", d("97.2"), d("100"), now)  # -2.8%
    market = InMemoryMarketData(
        quotes=quotes,
        daily=daily,
        intraday=intraday,
        futures={"NQ=F": d("-0.5")},
        closes={"^VIX": (d("17.0"), now)},
        extended=extended,
    )

    def repo_factory() -> Repo:
        return Repo(Database(settings.db_path))

    app = WebApp(
        settings=settings,
        strategy=strategy,
        guards=guards,
        repo_factory=repo_factory,
        market_data=market,
        engine_factory=lambda mode: None,
        calendar=StaticUsCalendar(ROOT / "config" / "market_calendar_2026.json"),
        clock=clock.now,
        token="t",
    )
    try:
        app.prime()
        body = app.status()
        rows = {row["symbol"]: row for row in body["universe"]}
        assert rows["NVDA"]["ext_session"] == "pre"
        assert rows["NVDA"]["ext_change_pct"] == "-2.80"
        assert rows["NVDA"]["gap_blocked"] is True
        assert rows["NVDA"]["status_label"] == "갭 급락 · 매수 금지"
        assert rows["AAPL"]["gap_blocked"] is False
        ext = body["extended"]
        assert ext["session"] == "pre"
        assert ext["label"] == "프리마켓"
        assert ext["index_gap_pct"] == "-1.60"
        assert ext["index_blocked"] is False
        assert ext["blocked"] == ["NVDA"]
        gap_view = body["guards"]["premarket_gap"]
        assert gap_view["status"] == "armed"  # 개장 전 — 개장 직후 차단 예정
        assert gap_view["index_symbol"] == "QQQ"
        assert gap_view["guard_window"] is False
        assert "NVDA" in gap_view["blocked"]

        # 지수가 -1.8% 이하로 더 밀리면 전 종목 차단으로 바뀐다
        market._extended["QQQ"] = ExtendedQuote("QQQ", "pre", d("98.0"), d("100"), now)
        app.feed.refresh_once()
        body = app.status()
        assert body["extended"]["index_blocked"] is True
        assert body["extended"]["index_gap_pct"] == "-2.00"
        assert body["guards"]["premarket_gap"]["status"] == "armed"
        assert "QQQ" in body["guards"]["premarket_gap"]["label"]
        for row in body["universe"]:
            assert row["gap_blocked"] is True
    finally:
        app.stop_feed()
        tmp.cleanup()


def test_board_hides_extended_quotes_during_regular_session():
    tmp = tempfile.TemporaryDirectory()
    base = Path(tmp.name)
    settings, strategy, guards = __import__(
        "alpha_shield.config", fromlist=["load_all"]
    ).load_all(root=ROOT, mode="dry-run", data_dir=str(base / "state"))
    clock = FixedClock(et(2026, 12, 1, 11, 0))
    now = clock.now()
    quotes = {symbol: Quote(symbol, d("100"), now) for symbol in strategy.universe.symbols}
    daily = {symbol: make_daily([d("100")] * 220, last_day=date(2026, 11, 28)) for symbol in strategy.universe.symbols}
    intraday = {symbol: make_intraday([100.0], 100, day=now.date()) for symbol in strategy.universe.symbols}
    market = InMemoryMarketData(
        quotes=quotes,
        daily=daily,
        intraday=intraday,
        futures={"NQ=F": d("0.2")},
        closes={"^VIX": (d("16.0"), now)},
        extended={"NVDA": ExtendedQuote("NVDA", "pre", d("97"), d("100"), now)},
    )
    app = WebApp(
        settings=settings,
        strategy=strategy,
        guards=guards,
        repo_factory=lambda: Repo(Database(settings.db_path)),
        market_data=market,
        engine_factory=lambda mode: None,
        calendar=StaticUsCalendar(ROOT / "config" / "market_calendar_2026.json"),
        clock=clock.now,
        token="t",
    )
    try:
        app.prime()
        body = app.status()
        assert body["extended"]["session"] == "regular"
        rows = {row["symbol"]: row for row in body["universe"]}
        assert rows["NVDA"]["ext_change_pct"] is None  # 정규장 중에는 프리 갭을 섞지 않는다
    finally:
        app.stop_feed()
        tmp.cleanup()


def test_guards_config_extended_defaults_and_override(tmp_path):
    guards = load_guards(ROOT / "config" / "guards.yaml")
    assert guards.extended.enabled is True
    assert guards.extended.symbol_gap_block_pct == d("2.5")
    assert guards.extended.index_gap_block_pct == d("1.8")
    assert guards.extended.block_minutes_after_open == 30


def test_board_clears_gap_block_after_opening_window():
    """개장 후 30분이 지나면 카드의 갭차단 표시와 방어막 상태가 풀린다."""
    tmp = tempfile.TemporaryDirectory()
    base = Path(tmp.name)
    from alpha_shield.config import load_all

    settings, strategy, guards = load_all(root=ROOT, mode="dry-run", data_dir=str(base / "state"))
    clock = FixedClock(et(2026, 12, 1, 10, 5))
    now = clock.now()
    quotes = {symbol: Quote(symbol, d("100"), now) for symbol in strategy.universe.symbols}
    daily = {
        symbol: make_daily([d("100")] * 220, last_day=date(2026, 11, 28))
        for symbol in strategy.universe.symbols
    }
    intraday = {
        symbol: make_intraday([100.0], 100, day=now.date()) for symbol in strategy.universe.symbols
    }
    market = InMemoryMarketData(
        quotes=quotes,
        daily=daily,
        intraday=intraday,
        futures={"NQ=F": d("0.1")},
        closes={"^VIX": (d("16.0"), now)},
        extended={"NVDA": ExtendedQuote("NVDA", "pre", d("97.0"), d("100"), now)},
    )
    app = WebApp(
        settings=settings,
        strategy=strategy,
        guards=guards,
        repo_factory=lambda: Repo(Database(settings.db_path)),
        market_data=market,
        engine_factory=lambda mode: None,
        calendar=StaticUsCalendar(ROOT / "config" / "market_calendar_2026.json"),
        clock=clock.now,
        token="t",
    )
    # 봇이 아침에 남긴 측정값(개장 전 프리마켓 -3%) — 10:05 에는 적용 창이 지났다
    repo = Repo(Database(settings.db_path))
    try:
        repo.kv_set_json(
            "premarket_gap",
            {
                "trade_date": "2026-12-01",
                "measured_at": et(2026, 12, 1, 9, 25).isoformat(),
                "index_symbol": "QQQ",
                "index_gap_pct": "-0.40",
                "index_blocked": False,
                "symbol_gaps": {"NVDA": "-3.00", "QQQ": "-0.40"},
                "blocked_symbols": ["NVDA"],
                "session": "pre",
            },
        )
    finally:
        repo.close()
    try:
        app.prime()
        body = app.status()
        rows = {row["symbol"]: row for row in body["universe"]}
        assert rows["NVDA"]["gap_blocked"] is False  # 적용 창 지남
        assert body["guards"]["premarket_gap"]["status"] == "pass"
        assert "지남" in body["guards"]["premarket_gap"]["label"]
    finally:
        app.stop_feed()
        tmp.cleanup()
