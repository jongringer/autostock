"""웹 대시보드 코스피(KR) API — /api/status · /api/performance?market=kr · /api/cashflows."""

from __future__ import annotations

import http.client
import json
import pathlib
import threading
from datetime import date, datetime, timedelta
from decimal import Decimal
from urllib.parse import urlparse

import pytest

from alpha_shield.calendar import StaticKrCalendar, StaticUsCalendar
from alpha_shield.clock import KST
from alpha_shield.config import load_all, load_settings, load_strategy_kr
from alpha_shield.marketdata.base import InMemoryMarketData
from alpha_shield.models import Bar, CycleReport, Quote
from alpha_shield.state.db import Database
from alpha_shield.state.repo import Repo
from alpha_shield.web import WebApp, create_server

from helpers import make_daily, make_intraday

ROOT = pathlib.Path(__file__).resolve().parents[1]
TOKEN = "test-token"
US_UNIVERSE = ["NVDA", "TSLA", "AMZN", "TSM", "AVGO", "QQQ", "AAPL", "GOOGL"]


def d(value: object) -> Decimal:
    return Decimal(str(value))


def now_kst() -> datetime:
    # 한국장 정규장 한가운데로 고정해 세션 판정이 흔들리지 않게 한다.
    return datetime(2026, 12, 1, 10, 30, tzinfo=KST)


def flat_daily(close: object) -> list[Bar]:
    return make_daily([close] * 220, last_day=date(2026, 11, 30))


class StubEngine:
    def __init__(self, mode: str) -> None:
        self.mode = mode

    def bootstrap(self) -> None:
        return None

    def run_cycle(self) -> CycleReport:
        return CycleReport(at=now_kst(), skipped="after-close", currency="USD")


def build_us_market() -> InMemoryMarketData:
    quotes, daily, intraday = {}, {}, {}
    stamp = now_kst() - timedelta(seconds=5)
    for index, symbol in enumerate(US_UNIVERSE):
        price = d(100 + index)
        quotes[symbol] = Quote(symbol=symbol, last_price=price, timestamp=stamp)
        daily[symbol] = flat_daily(price)
        intraday[symbol] = make_intraday([price, price, price], price, day=stamp.date())
    return InMemoryMarketData(quotes=quotes, daily=daily, intraday=intraday, futures={"NQ=F": d("0.1")})


def build_kr_market() -> InMemoryMarketData:
    quotes, daily, intraday = {}, {}, {}
    stamp = now_kst() - timedelta(seconds=5)
    prices = {
        "005930": "71000",
        "000660": "200000",
        "005380": "240000",
        "000270": "110000",
        "035420": "220000",
        "035720": "50000",
        "068270": "180000",
        "373220": "420000",
        "005490": "330000",
        "105560": "90000",
    }
    for index, symbol in enumerate(prices):
        price = d(prices[symbol])
        quotes[symbol] = Quote(symbol=symbol, last_price=price, timestamp=stamp, currency="KRW")
        daily[symbol] = flat_daily(price)
        intraday[symbol] = make_intraday([price, price * d("1.004"), price], price, day=stamp.date())
    return InMemoryMarketData(quotes=quotes, daily=daily, intraday=intraday)


class Harness:
    def __init__(self, tmp_path) -> None:
        self.state_dir = tmp_path / "state"
        self.settings = load_settings(env={}, root=ROOT, mode="dry-run", data_dir=str(self.state_dir))
        _settings, self.strategy, self.guards = load_all(root=ROOT, mode="dry-run", data_dir=str(self.state_dir))
        self.kr_strategy = load_strategy_kr()
        self.kr_db = self.state_dir / "kr" / "alpha_shield.db"
        self.app = WebApp(
            settings=self.settings,
            strategy=self.strategy,
            guards=self.guards,
            repo_factory=self.repo,
            market_data=build_us_market(),
            engine_factory=lambda mode: StubEngine(mode),
            calendar=StaticUsCalendar(ROOT / "config" / "market_calendar_2026.json"),
            clock=now_kst,
            token=TOKEN,
            kr_strategy=self.kr_strategy,
            kr_repo_factory=self.kr_repo,
            kr_market_data=build_kr_market(),
            kr_calendar=StaticKrCalendar(ROOT / "config" / "kr_market_calendar_2026.json"),
        )
        self.app.prime()
        self.server = create_server(self.app, "127.0.0.1", 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def repo(self) -> Repo:
        return Repo(Database(self.settings.db_path))

    def kr_repo(self) -> Repo:
        return Repo(Database(self.kr_db))

    @property
    def base_url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}"

    def close(self) -> None:
        self.app.runner.stop(timeout=1)
        self.app.stop_feed()
        self.server.shutdown()
        self.server.server_close()

    def request(self, method: str, path: str, *, body=None, token: str | None = TOKEN, origin: str | None = None):
        parsed = urlparse(self.base_url)
        conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=15)
        headers = {}
        if token is not None:
            headers["X-Alpha-Token"] = token
        if body is not None:
            headers["Content-Type"] = "application/json"
        if origin is not None:
            headers["Origin"] = origin
        payload = None if body is None else json.dumps(body).encode("utf-8")
        conn.request(method, path, body=payload, headers=headers)
        response = conn.getresponse()
        raw = response.read()
        status = response.status
        conn.close()
        return status, (json.loads(raw) if raw else {})

    def page(self) -> str:
        parsed = urlparse(self.base_url)
        conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=10)
        conn.request("GET", "/performance")
        response = conn.getresponse()
        html = response.read().decode("utf-8")
        conn.close()
        return html


@pytest.fixture()
def harness(tmp_path):
    h = Harness(tmp_path)
    try:
        yield h
    finally:
        h.close()


def test_status_includes_kospi_block(harness):
    status, body = harness.request("GET", "/api/status")
    assert status == 200
    kr = body["kr"]
    assert kr["ok"] is True
    assert kr["market"] == "KR"
    assert kr["currency"] == "KRW"
    assert len(kr["universe"]) == 10
    assert {item["symbol"] for item in kr["universe"]} == {
        "005930", "000660", "005380", "000270", "035420", "035720", "068270", "373220", "005490", "105560"
    }
    assert kr["universe"][0]["name"] == "삼성전자"
    assert kr["slots"]["total"] == 2
    sizing = kr["slots"]["sizing"]
    assert sizing["mode"] == "dynamic_proportional_krw"
    assert sizing["min_order_krw"] == "1000"
    examples = kr["sizing_examples"]
    assert examples["1000000"]["entry_krw"] == "212500"
    assert examples["3000000"]["entry_krw"] == "637500"
    assert examples["10000000"]["entry_krw"] == "2125000"
    assert kr["session"]["entry_allowed"] is True
    assert "09:00~15:20" in kr["session"]["detail"]


def test_status_market_kr_returns_kr_only(harness):
    status, body = harness.request("GET", "/api/status?market=kr")
    assert status == 200
    assert body["market"] == "KR"
    assert body["currency"] == "KRW"
    assert "universe" in body


def test_kr_dry_run_starts_at_zero(harness):
    status, body = harness.request("GET", "/api/status?market=kr")
    assert body["account"]["equity_usd"] == "0.00"
    assert body["account"]["cash_usd"] == "0.00"
    assert body["slots"]["used"] == 0
    assert body["slots"]["free"] == 2
    assert body["slots"]["sizing"]["buffer_krw"] == "100000"   # 최소 버퍼
    assert body["slots"]["sizing"]["entry_krw"] == "0"


def test_krw_deposit_moves_kr_seed(harness):
    _status, before = harness.request("GET", "/api/performance?period=all&market=us")
    status, body = harness.request(
        "POST", "/api/cashflows", body={"currency": "KRW", "kind": "DEPOSIT", "amount": "1000000", "note": "원화 입금"}
    )
    assert status == 200
    assert body["ok"] is True
    assert body["cashflow"]["currency"] == "KRW"
    assert "1,000,000원" in body["message"]

    status, kr = harness.request("GET", "/api/status?market=kr")
    assert kr["account"]["equity_usd"] == "1000000.00"
    assert kr["account"]["cash_usd"] == "1000000.00"
    assert kr["slots"]["sizing"]["buffer_krw"] == "150000"
    assert kr["slots"]["sizing"]["slot_cap_krw"] == "425000"
    assert kr["slots"]["sizing"]["entry_krw"] == "212500"

    # 원화 입금은 미국장 달러 원장을 건드리지 않는다 (미국장 원장은 그대로)
    status, us_flows = harness.request("GET", "/api/performance?period=all&market=us")
    assert us_flows["performance"]["currency"] == "USD"
    assert us_flows["performance"]["deposits_usd"] == before["performance"]["deposits_usd"]


def test_krw_performance_endpoint(harness):
    harness.request("POST", "/api/cashflows", body={"currency": "KRW", "kind": "DEPOSIT", "amount": "3000000"})
    status, body = harness.request("GET", "/api/performance?period=all&market=kr")
    assert status == 200
    perf = body["performance"]
    assert perf["currency"] == "KRW"
    assert perf["market"] == "KR"
    assert perf["equity_usd"] == "3000000.00"
    assert perf["net_contributed_usd"] == "3000000.00"
    assert perf["pnl_usd"] == "0.00"
    assert perf["currency"] == "KRW"
    assert perf["cashflows"][0]["currency"] == "KRW"
    assert body["performance"]["sizing"]["entry_krw"] == "637500"
    assert body["performance"]["status"]["market"] == "KR"


def test_usd_deposit_still_works_through_cashflows(harness):
    status, body = harness.request(
        "POST", "/api/cashflows", body={"currency": "USD", "kind": "DEPOSIT", "amount": "380", "note": "달러"}
    )
    assert status == 200
    assert body["cashflow"]["currency"] == "USD"
    status, perf = harness.request("GET", "/api/performance?period=all&market=us")
    # dry-run 기본 자금 $380(최초 잔고 기록) + 컨펌한 $380 = 원금 $760, 총자산도 함께 커진다
    assert perf["performance"]["deposits_usd"] == "760.00"
    assert perf["performance"]["equity_usd"] == "760.00"
    assert perf["performance"]["pnl_usd"] == "0.00"


def test_legacy_cashflow_endpoint_defaults_to_usd(harness):
    status, body = harness.request("POST", "/api/cashflow", body={"kind": "DEPOSIT", "amount_usd": "100"})
    assert status == 200
    assert body["cashflow"]["currency"] == "USD"


def test_cashflows_rejects_bad_currency(harness):
    status, body = harness.request(
        "POST", "/api/cashflows", body={"currency": "JPY", "kind": "DEPOSIT", "amount": "100"}
    )
    assert status == 400
    assert body["error"] == "bad-currency"


def test_cashflows_rejects_foreign_origin(harness):
    status, body = harness.request(
        "POST", "/api/cashflows", body={"currency": "KRW", "amount": "1000"}, token=None, origin="https://evil.example"
    )
    assert status == 401


def test_page_has_market_switch_and_deposit_confirm_buttons(harness):
    html = harness.page()
    assert "🇺🇸 미국장" in html
    assert "🇰🇷 코스피" in html
    assert "🌐 통합" in html
    assert "달러" in html and "입금" in html and "컨펌" in html
    assert "원화" in html
    assert "data-deposit=\"USD\"" in html
    assert "data-deposit=\"KRW\"" in html
    assert "코스피 대형주 10종목" in html
    assert "원화 동적 시드" in html
    assert "005930" in html
    # 기본 상태는 0 — 가짜 데모 숫자를 쓰지 않는다
    assert "0원" in html or "$0.00" in html
