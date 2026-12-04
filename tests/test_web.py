"""내장 웹 대시보드(`alpha_shield.web`) API 테스트.

실제 네트워크 없이 InMemoryMarketData 로 시세를 대신하고, 엔진은 스텁으로 바꾼다.
표준 라이브러리 http.client 로 진짜 HTTP 요청을 보내 라우팅·토큰·상태 코드를 검증한다.
"""

from __future__ import annotations

import http.client
import json
import pathlib
import threading
from datetime import date, datetime
from decimal import Decimal
from urllib.parse import urlparse

import pytest

from alpha_shield.calendar import StaticUsCalendar
from alpha_shield.cli import build_parser
from alpha_shield.clock import ET
from alpha_shield.config import load_all, load_settings
from alpha_shield.marketdata.base import InMemoryMarketData
from alpha_shield.models import Bar, CycleReport, OrderRequest, OrderResult, Position, Quote
from alpha_shield.safety import AccountKillSwitch
from alpha_shield.state.db import Database
from alpha_shield.state.repo import Repo
from alpha_shield.web import WebApp, create_server

from helpers import make_daily, make_intraday

ROOT = pathlib.Path(__file__).resolve().parents[1]
UNIVERSE = ["NVDA", "TSLA", "AMZN", "TSM", "AVGO", "QQQ", "AAPL", "GOOGL", "JPM", "CAT"]
TOKEN = "test-token"


def dec(value: object) -> Decimal:
    return Decimal(str(value))


def flat_daily(close: object = 100) -> list:
    return make_daily([close] * 220, last_day=date(2026, 11, 25))


def dip_daily() -> list:
    closes = [Decimal("100")] * 217 + [Decimal("99"), Decimal("98"), Decimal("97")]
    return make_daily(closes, last_day=date(2026, 11, 25))


def build_market(**overrides) -> InMemoryMarketData:
    now = datetime.now(tz=ET)
    quotes = {}
    daily = {}
    intraday = {}
    for index, symbol in enumerate(UNIVERSE):
        price = dec(97) if symbol == "NVDA" else dec(100 + index)
        quotes[symbol] = Quote(symbol=symbol, last_price=price, timestamp=now)
        daily[symbol] = dip_daily() if symbol == "NVDA" else flat_daily(price)
        if symbol == "NVDA":
            # 고가 200 스파이크(시가·종가 100)는 HOD 이상치 필터가 100 으로 대체해야 한다.
            bars = make_intraday([dec("100"), price, price], price, day=now.date())
            first = bars[0]
            bars[0] = Bar(
                timestamp=first.timestamp, open=dec("100"), high=dec("200"),
                low=dec("99.5"), close=dec("100"),
            )
            intraday[symbol] = bars
        else:
            intraday[symbol] = make_intraday(
                [price, price * dec("1.005"), price], price, day=now.date()
            )
    market = InMemoryMarketData(
        quotes=quotes,
        daily=daily,
        intraday=intraday,
        futures={"NQ=F": dec("-0.42")},
        closes={"^VIX": (dec("17.20"), now)},
    )
    for key, value in overrides.items():
        setattr(market, f"_{key}", value)
    return market


class StubEngine:
    def __init__(self, mode: str) -> None:
        self.mode = mode
        self.bootstrap_calls = 0
        self.cycles = 0
        self.broker = None

    def bootstrap(self) -> None:
        self.bootstrap_calls += 1

    def run_cycle(self) -> CycleReport:
        self.cycles += 1
        now = datetime.now(tz=ET)
        result = OrderResult(
            client_order_id=f"as-test-{self.mode}-{self.cycles}",
            status="DRY_RUN",
            message="dry-run: 주문을 전송하지 않았습니다",
        )
        return CycleReport(
            at=now,
            skipped="after-close",
            equity_usd=dec("380"),
            cash_usd=dec("380"),
            buys=(result,),
            blocked=("session:after-close",),
        )


class Harness:
    """앱 + 서버 + 저장소 팩토리를 한 묶음으로 만든다."""

    def __init__(self, tmp_path, env=None, market=None) -> None:
        self.state_dir = tmp_path / "state"
        self.settings = load_settings(env=dict(env or {}), root=ROOT, mode="dry-run", data_dir=str(self.state_dir))
        _settings, self.strategy, self.guards = load_all(root=ROOT, mode="dry-run", data_dir=str(self.state_dir))
        self.market = market or build_market()
        self.engines: dict[str, StubEngine] = {}

        def engine_factory(mode: str) -> StubEngine:
            if mode not in self.engines:
                self.engines[mode] = StubEngine(mode)
            return self.engines[mode]

        self.app = WebApp(
            settings=self.settings,
            strategy=self.strategy,
            guards=self.guards,
            repo_factory=self.repo,
            market_data=self.market,
            engine_factory=engine_factory,
            calendar=StaticUsCalendar(ROOT / "config" / "market_calendar_2026.json"),
            token=TOKEN,
        )
        self.app.prime()
        self.server = create_server(self.app, "127.0.0.1", 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def repo(self) -> Repo:
        return Repo(Database(self.settings.db_path))

    @property
    def base_url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}"

    def close(self) -> None:
        self.app.runner.stop(timeout=1)
        self.app.stop_feed()
        self.server.shutdown()
        self.server.server_close()

    def request(self, method: str, path: str, *, body=None, token: str | None = TOKEN, origin=None, content_type="application/json"):
        parsed = urlparse(self.base_url)
        conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=15)
        headers = {}
        if token is not None:
            headers["X-Alpha-Token"] = token
        if body is not None:
            headers["Content-Type"] = content_type
        if origin is not None:
            headers["Origin"] = origin
        payload = None if body is None else json.dumps(body).encode("utf-8")
        conn.request(method, path, body=payload, headers=headers)
        response = conn.getresponse()
        raw = response.read()
        status = response.status
        conn.close()
        data = json.loads(raw) if raw else {}
        return status, data


@pytest.fixture
def harness(tmp_path):
    h = Harness(tmp_path)
    try:
        yield h
    finally:
        h.close()


# ---------------------------------------------------------------- 화면·상태
def _get_html(harness, path: str) -> tuple[int, str]:
    parsed = urlparse(harness.base_url)
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=10)
    conn.request("GET", path)
    response = conn.getresponse()
    html = response.read().decode("utf-8")
    conn.close()
    return response.status, html


def test_root_serves_board_with_token(harness):
    """PWA start_url("/")로 열어도 최신 성과판(TOSS자동매매)이 떠야 한다."""
    status, html = _get_html(harness, "/")
    assert status == 200
    assert "TOSS자동매매" in html
    assert "TERMUX 대기중" in html
    assert "10종목 유니버스 판정" not in html  # 콕핏 전용 문구가 나오면 구버전 화면
    assert "__ALPHA_TOKEN__" not in html
    assert TOKEN in html


def test_index_and_performance_serve_same_board(harness):
    status_root, root = _get_html(harness, "/")
    status_index, index = _get_html(harness, "/index.html")
    status_perf, perf = _get_html(harness, "/performance")
    assert (status_root, status_index, status_perf) == (200, 200, 200)
    assert root == index == perf


def test_cockpit_is_served_at_cockpit(harness):
    """운용 제어판(올인원 콕핏)은 "/cockpit" 에서만 연다."""
    status, html = _get_html(harness, "/cockpit")
    assert status == 200
    assert "올인원 봇 콕핏" in html
    assert "10종목 유니버스 판정" in html
    assert "킬스위치" in html
    assert "Pretendard" in html
    assert "돌파(80%)" in html
    assert "거래량 돌파 충족" in html
    assert TOKEN in html


def test_status_requires_token(harness):
    status, body = harness.request("GET", "/api/status", token=None)
    assert status == 401
    assert body["error"] == "unauthorized"


def test_status_payload_shape(harness):
    status, body = harness.request("GET", "/api/status")
    assert status == 200
    assert body["ok"] is True
    assert body["mode"] == "dry-run"
    assert body["account"]["equity_usd"] == "380.00"
    assert body["account"]["buffer_usd"] == "57.00"  # max(380*15%, 55)
    slots = body["slots"]
    assert (slots["total"], slots["used"], slots["free"]) == (2, 0, 2)
    # 동적 시드: $380 -> 버퍼 57.00 · 슬롯 161.50 · 1차 80.75
    assert slots["tier"] == {"entry_usd": "80.75", "cap_usd": "161.50"}
    assert slots["sizing"]["mode"] == "dynamic_proportional"
    assert slots["sizing"]["buffer_usd"] == "57.00"
    assert slots["sizing"]["usable_usd"] == "323.00"
    assert slots["sizing"]["slot_cap_usd"] == "161.50"
    assert slots["sizing"]["entry_usd"] == "80.75"
    assert slots["sizing"]["add_usd"] == "80.75"
    assert slots["sizing"]["breakout_entry_usd"] == "129.20"
    assert len(body["universe"]) == 10
    assert {item["symbol"] for item in body["universe"]} == set(UNIVERSE)
    assert set(body["guards"]) == {
        "market",
        "session",
        "events",
        "filings",
        "news",
        "macro",
        "data",
        "account",
        "kill_switch",
        "crash",
        "premarket_gap",
    }
    assert body["extended"]["session"] in ("", "pre", "post", "regular", "overnight")
    assert body["extended"]["index_symbol"] == "QQQ"
    for row in body["universe"]:
        assert "ext_change_pct" in row and "gap_blocked" in row
    assert body["guards"]["crash"]["index_symbol"] == "QQQ"
    assert body["guards"]["crash"]["tight_stop_pct"] == "3"
    assert body["guards"]["crash"]["active"] is False
    assert body["kill_switch"]["active"] is False
    assert body["account_rules"]["settlement"] == "cash"
    assert body["safety"]["live_allowed"] is False
    assert body["safety"]["armed"] is False
    assert "KST" in body["clock"]["kst"]


def test_universe_indicators_and_ready_candidate(harness):
    _status, body = harness.request("GET", "/api/status")
    rows = {item["symbol"]: item for item in body["universe"]}
    nvda = rows["NVDA"]
    assert nvda["status"] == "ready"
    assert nvda["status_label"] == "진입 조건 충족"
    assert Decimal(nvda["rsi2"]) <= Decimal("15")
    assert Decimal(nvda["drawdown_pct"]) < Decimal("-2")
    assert Decimal(nvda["score"]) > 0
    assert nvda["change_pct"] is not None  # 일봉이 늦게 와도 등락률이 채워진다
    assert nvda["sma200"] is not None and nvda["threshold_pct"] is not None
    waiting = rows["AAPL"]
    assert waiting["status"] == "waiting"
    assert waiting["status_label"] != "진입 조건 충족"


def test_market_guards_reflect_snapshot(harness):
    _status, body = harness.request("GET", "/api/status")
    market = body["guards"]["market"]
    assert market["status"] == "pass"
    assert market["nq_change_pct"] == "-0.42"
    assert market["vix"] == "17.2"
    assert body["guards"]["data"]["status"] == "pass"
    assert body["guards"]["macro"]["status"] in ("pass", "boost", "unknown")


# ---------------------------------------------------------------- 제어
def test_control_start_and_stop_loop(harness):
    status, body = harness.request("POST", "/api/control", body={"action": "start", "mode": "paper"})
    assert status == 200
    assert body["ok"] is True
    assert harness.app.runner.state.mode == "paper"
    assert harness.engines["paper"].bootstrap_calls == 1

    _status, body = harness.request("GET", "/api/status")
    assert body["runner"]["state"] in ("running", "stopped")
    assert body["mode"] == "paper"

    status, body = harness.request("POST", "/api/control", body={"action": "stop"})
    assert status == 200
    assert body["runner"]["state"] == "stopped"


def test_live_start_is_blocked_by_double_lock(harness):
    status, body = harness.request("POST", "/api/control", body={"action": "start", "mode": "live"})
    assert status == 403
    assert body["error"] == "live-locked"
    assert "LIVE_ORDERS" in body["detail"]
    assert "live" not in harness.engines


def test_live_start_still_blocked_without_toss_credentials(tmp_path):
    env = {"LIVE_ORDERS": "true"}
    harness = Harness(tmp_path, env=env)
    try:
        harness.settings.armed_file.parent.mkdir(parents=True, exist_ok=True)
        harness.settings.armed_file.write_text("armed\n", encoding="utf-8")
        status, body = harness.request("POST", "/api/control", body={"action": "start", "mode": "live"})
        assert status == 403
        assert body["error"] == "live-locked"
        assert "TOSS_CLIENT_ID" in body["detail"]
        # 상태에는 잠금 해제 여부가 정확히 드러난다
        _status, state = harness.request("GET", "/api/status")
        assert state["safety"]["live_orders_env"] is True
        assert state["safety"]["armed"] is True
        assert state["safety"]["live_block_reason"].startswith("TOSS_CLIENT_ID")
    finally:
        harness.close()


def test_halt_toggle_writes_and_removes_flag(harness):
    flag = harness.settings.halt_file
    assert not flag.exists()
    status, body = harness.request("POST", "/api/control", body={"action": "halt-on"})
    assert status == 200
    assert flag.exists()
    _status, state = harness.request("GET", "/api/status")
    assert state["safety"]["halted"] is True
    assert "웹 대시보드 킬스위치" in state["safety"]["halt_reason"]

    status, body = harness.request("POST", "/api/control", body={"action": "halt-off"})
    assert status == 200
    assert not flag.exists()
    _status, state = harness.request("GET", "/api/status")
    assert state["safety"]["halted"] is False


def test_run_once_returns_cycle_report(harness):
    status, body = harness.request("POST", "/api/run-once", body={})
    assert status == 200
    assert body["ok"] is True
    report = body["report"]
    assert report["skipped"] == "after-close"
    assert report["equity_usd"] == "380.00"
    assert report["orders"] == 1
    assert harness.app.runner.state.cycles == 1

    _status, again = harness.request("POST", "/api/run-once", body={"mode": "dry-run"})
    assert again["ok"] is True
    assert harness.app.runner.state.cycles == 2


def test_run_once_live_is_locked(harness):
    status, body = harness.request("POST", "/api/run-once", body={"mode": "live"})
    assert status == 403
    assert body["error"] == "live-locked"


def test_unknown_action_and_mode_are_rejected(harness):
    status, body = harness.request("POST", "/api/control", body={"action": "explode"})
    assert status == 400
    assert body["error"] == "unknown-action"

    status, body = harness.request("POST", "/api/control", body={"action": "start", "mode": "turbo"})
    assert status == 400
    assert body["error"] == "invalid-mode"


def test_post_rejects_foreign_origin_and_missing_token(harness):
    status, body = harness.request(
        "POST", "/api/control", body={"action": "halt-on"}, origin="https://evil.example"
    )
    assert status == 403
    assert body["error"] == "bad-origin"
    assert not harness.settings.halt_file.exists()

    status, body = harness.request("POST", "/api/control", body={"action": "halt-on"}, token=None)
    assert status == 401

    status, body = harness.request(
        "POST", "/api/control", body={"action": "halt-on"}, content_type="text/plain"
    )
    assert status == 415


def test_unknown_path_is_404(harness):
    status, body = harness.request("GET", "/api/nope")
    assert status == 404
    assert body["error"] == "not-found"


# ---------------------------------------------------------------- 데이터 표시
def test_positions_and_orders_are_rendered(harness):
    now = datetime.now(tz=ET)
    repo = harness.repo()
    try:
        repo.save_position(
            Position(
                symbol="NVDA",
                qty=dec("0.5"),
                avg_price=dec("100"),
                entry_at=now,
                first_entry_date=date(2026, 11, 20),
                tp_target_pct=dec("8"),
                entry_vix=dec("16.5"),
            )
        )
        repo.record_order(
            OrderRequest(
                symbol="NVDA", side="BUY", client_order_id="as-test-1", amount_usd=dec("50"), reason="entry"
            ),
            OrderResult(
                client_order_id="as-test-1",
                status="FILLED",
                filled_qty=dec("0.5"),
                avg_price=dec("100"),
                filled_amount=dec("50"),
            ),
            mode="paper",
            created_at=now,
        )
    finally:
        repo.close()

    _status, body = harness.request("GET", "/api/status")
    assert body["slots"]["used"] == 1
    assert body["slots"]["free"] == 1
    position = body["positions"][0]
    assert position["symbol"] == "NVDA"
    assert Decimal(position["tp_target_pct"]) == dec("8")
    assert Decimal(position["tp_price"]) == dec("108")
    assert Decimal(position["stop_loss_pct"]) == dec("5")
    assert Decimal(position["stop_price"]) == dec("95")
    assert Decimal(position["pnl_pct"]) == dec("-3")  # 97 vs 100
    assert body["orders"][0]["symbol"] == "NVDA"
    assert body["orders"][0]["side"] == "BUY"


def test_market_data_failure_degrades_gracefully(tmp_path):
    class BrokenMarket(InMemoryMarketData):
        def quotes(self, symbols):
            raise RuntimeError("yahoo down")

        def daily_bars(self, symbol, count=250):
            raise RuntimeError("yahoo down")

        def intraday_bars(self, symbol, minutes=390):
            raise RuntimeError("yahoo down")

        def futures_change_pct(self, symbol):
            raise RuntimeError("yahoo down")

        def last_price(self, symbol):
            raise RuntimeError("yahoo down")

    harness = Harness(tmp_path, market=BrokenMarket())
    try:
        status, body = harness.request("GET", "/api/status")
        assert status == 200
        assert body["ok"] is True
        assert body["guards"]["market"]["status"] == "unknown"
        assert body["guards"]["data"]["status"] == "block"
        assert all(item["status"] == "nodata" for item in body["universe"])
        assert "시세 수집 중" in body["universe_note"] or "일부 시세 실패" in body["universe_note"]
    finally:
        harness.close()


def test_halt_off_also_resets_account_kill_switch(harness):
    """웹에서 해제(halt-off)를 누르면 계좌 Kill Switch(api-errors)도 함께 풀린다."""
    repo = harness.repo()
    try:
        kill = AccountKillSwitch(repo, harness.guards.kill_switch)
        kill.trip("api-errors", datetime.now(tz=ET), {"streak": 6})
        assert kill.active is True
    finally:
        repo.close()
    status, body = harness.request("POST", "/api/control", body={"action": "halt-off"})
    assert status == 200 and body["ok"] is True
    repo = harness.repo()
    try:
        kill = AccountKillSwitch(repo, harness.guards.kill_switch)
        assert kill.active is False
        assert kill.api_error_streak() == 0  # 남아 있으면 한 번 실패로 곧바로 재발동한다
    finally:
        repo.close()


def test_status_exposes_buy_halt_banner_when_kill_switch_trips(harness):
    """Kill Switch 발동 중이면 /api/status(및 /api/board) 최상단 배너 정보가 내려온다."""
    status, body = harness.request("GET", "/api/status")
    assert status == 200
    assert body["buy_halt"] == {
        "halted": False, "kind": None, "reason": None, "label": "",
        "since": None, "detail": {},
    }

    repo = harness.repo()
    try:
        kill = AccountKillSwitch(repo, harness.guards.kill_switch)
        kill.trip("api-errors", datetime.now(tz=ET), {"streak": 6})
    finally:
        repo.close()

    for path in ("/api/status", "/api/board"):
        status, body = harness.request("GET", path)
        assert status == 200
        halt = body["buy_halt"]
        assert halt["halted"] is True
        assert halt["kind"] == "kill-switch"
        assert halt["reason"] == "api-errors"
        assert halt["label"] == "이번 사이클 매수 정지 중 (Kill Switch: api-errors)"
        assert body["kill_switch"]["active"] is True


def test_status_survives_corrupted_kill_switch_state(harness):
    """kv 값이 깨져 있어도 보드 API 가 500 으로 죽지 않는다."""
    repo = harness.repo()
    try:
        repo.kv_set_json("kill_switch", {"active": True, "reason": "api-errors", "at": "not-a-date", "detail": {}})
        repo.kv_set("api_error_last_at", "junk")
        repo.kv_set("api_last_success_at", "")
        repo.kv_set_json("api_error_times", ["bad", 123, None])
    finally:
        repo.close()

    status, body = harness.request("GET", "/api/status")
    assert status == 200
    assert body["buy_halt"]["halted"] is True
    assert body["kill_switch"]["at"] is None
    assert body["kill_switch"]["api_last_error_at"] is None
    assert body["kill_switch"]["api_last_success_at"] is None
    assert body["kill_switch"]["api_error_streak"] == 0


def test_kill_switch_view_reports_api_error_window(harness):
    status, body = harness.request("GET", "/api/status")
    assert status == 200
    view = body["kill_switch"]
    assert view["api_error_window_seconds"] == 300
    assert view["auto_recovery_minutes"] == 30
    assert view["api_error_streak"] == 0


def test_board_html_renders_kill_switch_halt_banner(harness):
    """시그널 보드 최상단 매수 정지 배너가 화면·스크립트에 실려 있어야 한다."""
    status, html = _get_html(harness, "/")
    assert status == 200
    assert 'id="haltBanner-us"' in html
    assert 'id="haltBanner-kr"' in html
    assert "function renderHaltBanner" in html
    assert "이번 사이클 매수 정지 중" in html

    status, sw = _get_html(harness, "/sw.js")
    assert status == 200
    assert "toss-board-v34" in sw


def test_board_html_shows_relaxed_entry_criteria(harness):
    """성과판 규칙표·근접도 점수는 12-03 1번 완화안(-0.40×ATR · RSI(2)≤30 · SMA200×0.90)을 보여야 한다.

    2026-12-04 노트북 커밋이 예전 문구(-0.52×ATR · RSI(2)≤20 · SMA200×0.95)로 덮어써서
    화면과 config 가 어긋났던 회귀를 막는다.
    """
    status, html = _get_html(harness, "/")
    assert status == 200
    assert "-0.40×ATR 눌림 · RSI(2) ≤ 30 · SMA200×0.90 이상" in html
    assert "-0.52×ATR" not in html
    assert "RSI(2) ≤ 20" not in html
    assert "SMA200×0.95" not in html
    assert "const rsiScore = rsi <= 30 ? 30" in html


def test_board_html_and_config_entry_criteria_agree():
    """성과판 문구와 config/strategy.yaml 의 진입 파라미터가 같은 완화안을 가리켜야 한다."""
    settings, strategy, _guards = load_all(root=ROOT, mode="dry-run", data_dir=str(ROOT / "state"))
    entry = strategy.entry
    index_html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    assert entry.atr_drawdown_multiple == Decimal("0.40")
    assert entry.rsi_max == Decimal("30")
    assert entry.sma_floor_ratio == Decimal("0.90")
    assert entry.signal_redelivery_rsi_max == Decimal("35")
    assert "-0.40×ATR 눌림 · RSI(2) ≤ 30 · SMA200×0.90 이상" in index_html


def test_board_html_renders_extended_gap_ui(harness):
    """프리·애프터 갭 요약줄과 카드 배지(PRE/POST)가 화면에 실려 있어야 한다."""
    status, html = _get_html(harness, "/")
    assert status == 200
    assert 'id="extBar-us"' in html
    assert "function renderExtendedBar" in html
    assert "ext-pill" in html
    assert "갭차단" in html
    assert "프리·애프터 갭 가드" in html


def test_cli_exposes_web_options():
    args = build_parser().parse_args(["--web", "--host", "0.0.0.0", "--port", "9090", "--web-refresh", "30"])
    assert args.web is True
    assert args.reset_kill_switch is False
    assert build_parser().parse_args(["--reset-kill-switch"]).reset_kill_switch is True
    assert args.host == "0.0.0.0"
    assert args.port == 9090
    assert args.web_refresh == 30
    defaults = build_parser().parse_args([])
    assert defaults.web is False
    assert defaults.host == "127.0.0.1"
    assert defaults.port == 8080


# ---------------------------------------------------------------- 성과판 API
def test_performance_endpoint_returns_board(harness):
    status, body = harness.request("GET", "/api/performance?period=all")
    assert status == 200
    perf = body["performance"]
    assert perf["mode"] == "dry-run"
    assert Decimal(perf["equity_usd"]) == Decimal("380")
    assert Decimal(perf["net_contributed_usd"]) == Decimal("380")  # 기본 시작금이 원금으로 기록된다
    assert Decimal(perf["pnl_usd"]) == Decimal("0")
    assert perf["mdd"]["current_pct"] is not None
    assert perf["sizing"]["entry_usd"] == "80.75"
    assert "curve" in perf and "cashflows" in perf
    assert len(perf["status"]["universe"]) == 10


def test_performance_accepts_period_month(harness):
    status, body = harness.request("GET", "/api/performance?period=month")
    assert status == 200
    assert body["performance"]["period"] == "month"
    status, body = harness.request("GET", "/api/performance?period=30d")
    assert status == 200
    assert body["performance"]["period"] == "days:30"


def test_performance_rejects_unknown_period(harness):
    status, body = harness.request("GET", "/api/performance?period=lastyear")
    assert status == 400
    assert body["error"] == "bad-period"


def test_cashflow_endpoint_records_deposit_and_withdrawal(harness):
    # 첫 조회에서 기존 잔고 $380 이 원금으로 잡힌다
    _s, first = harness.request("GET", "/api/performance")
    assert Decimal(first["performance"]["net_contributed_usd"]) == Decimal("380")
    status, body = harness.request("POST", "/api/cashflow", body={"kind": "DEPOSIT", "amount_usd": "1000", "note": "추가 입금"})
    assert status == 200
    assert body["cashflow"]["kind"] == "DEPOSIT"
    status, body = harness.request("POST", "/api/cashflow", body={"kind": "출금", "amount_usd": 80})
    assert status == 200
    assert body["cashflow"]["kind"] == "WITHDRAWAL"
    _status, perf = harness.request("GET", "/api/performance")
    assert Decimal(perf["performance"]["net_contributed_usd"]) == Decimal("1300")  # 380 + 1000 - 80
    flows = perf["performance"]["cashflows"]
    assert len(flows) == 3
    status, body = harness.request("POST", "/api/cashflow", body={"action": "delete", "id": flows[0]["id"]})
    assert status == 200
    _status, perf = harness.request("GET", "/api/performance")
    assert Decimal(perf["performance"]["net_contributed_usd"]) == Decimal("1380")


def test_cashflow_endpoint_validates(harness):
    status, body = harness.request("POST", "/api/cashflow", body={"kind": "DEPOSIT", "amount_usd": "-5"})
    assert status == 400
    status, body = harness.request("POST", "/api/cashflow", body={"kind": "DEPOSIT", "amount_usd": "abc"})
    assert status == 400
    status, body = harness.request("POST", "/api/cashflow", body={"kind": "TRANSFER", "amount_usd": "10"})
    assert status == 400
    status, body = harness.request("POST", "/api/cashflow", body={"action": "delete", "id": 999})
    assert status == 404


def test_cashflow_reset_baseline_clears_stale_test_records(harness):
    # 첫 조회에서 기존 잔고 $380 이 원금으로 잡힌다
    _s, first = harness.request("GET", "/api/performance")
    assert Decimal(first["performance"]["net_contributed_usd"]) == Decimal("380")
    # 예전에 남은 테스트 입금 $1,700 이 원금에 같이 들어가 있는 상태
    harness.request("POST", "/api/cashflow", body={"kind": "DEPOSIT", "amount_usd": "1700"})
    _s, perf = harness.request("GET", "/api/performance")
    assert Decimal(perf["performance"]["net_contributed_usd"]) == Decimal("2080")
    status, body = harness.request("POST", "/api/cashflows", body={"action": "reset_baseline", "amount": "380"})
    assert status == 200
    assert body["ok"] is True
    assert body["reset"]["currency"] == "USD"
    _s, perf = harness.request("GET", "/api/performance")
    assert Decimal(perf["performance"]["net_contributed_usd"]) == Decimal("380")
    assert Decimal(perf["performance"]["pnl_usd"]) == Decimal("0")
    assert Decimal(perf["performance"]["lifetime_pnl_usd"]) == Decimal("0")
    assert len(perf["performance"]["cashflows"]) == 1
    assert perf["performance"]["cashflows"][0]["source"] == "initial"


def test_cashflow_reset_baseline_rejects_zero_and_bad_currency(harness):
    status, body = harness.request("POST", "/api/cashflows", body={"action": "reset_baseline", "amount": "0"})
    assert status == 409
    assert body["error"] == "no-equity"
    status, _body = harness.request("POST", "/api/cashflows", body={"action": "reset_baseline", "amount": "10", "currency": "EUR"})
    assert status == 400


def test_cashflow_blocks_unknown_origin(harness):
    # 남의 사이트에서 온 요청은 토큰이 없으면 거부한다 (같은 출처·본인 Pages 는 허용)
    status, body = harness.request("POST", "/api/cashflow", token=None, origin="https://evil.example",
                                   body={"kind": "DEPOSIT", "amount_usd": "10"})
    assert status == 401


def test_performance_allows_github_pages_origin(harness):
    status, body = harness.request(
        "GET", "/api/performance", token=None, origin="https://jongringer.github.io"
    )
    assert status == 200
    assert body["ok"] is True


def test_performance_blocks_unknown_origin(harness):
    status, _body = harness.request("GET", "/api/performance", token=None, origin="https://evil.example")
    assert status == 401


def test_performance_page_and_pwa_assets_served(harness):
    import http.client
    from urllib.parse import urlparse

    parsed = urlparse(harness.base_url)
    for path, needle in (
        ("/performance", "toss자동매매"),
        ("/performance", "달러 입금"),
        ("/simulator.html", "ALPHA SHIELD"),
        ("/manifest.webmanifest", "\"display\": \"standalone\""),
        ("/performance/manifest.webmanifest", "\"display\": \"standalone\""),
        ("/sw.js", "toss-board"),
        ("/icon.svg", "<svg"),
    ):
        conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=10)
        conn.request("GET", path)
        response = conn.getresponse()
        body = response.read().decode("utf-8", "replace")
        conn.close()
        assert response.status == 200, path
        assert needle in body, path


def test_performance_endpoint_allows_same_origin(harness):
    # 봇이 직접 서빙한 /performance 화면은 토큰·Origin 없이 같은 출처로 읽는다
    status, body = harness.request("GET", "/api/performance", token=None)
    assert status == 200
    assert body["ok"] is True


def test_live_readonly_web_reads_external_loop_db(tmp_path):
    from datetime import timedelta
    from alpha_shield.reporting.performance import record_cashflow, sync_equity
    from alpha_shield.web import performance_view

    state_dir = tmp_path / "state"
    settings = load_settings(env={"ALPHA_MODE": "live"}, root=ROOT, mode="live", data_dir=str(state_dir))
    _s, strategy, guards = load_all(root=ROOT, mode="live", data_dir=str(state_dir))
    now = datetime.now(tz=ET)
    t0 = now - timedelta(minutes=10)
    repo = Repo(Database(settings.db_path))
    try:
        record_cashflow(repo, at=t0, kind="DEPOSIT", amount_usd=dec("1000"), source="initial")
        sync_equity(repo, equity_usd=dec("1000"), cash_usd=dec("1000"), now=t0, mode="live")
        repo.save_position(
            Position(
                symbol="NVDA",
                qty=dec("2"),
                avg_price=dec("95"),
                entry_at=now,
                first_entry_date=now.date(),
                tp_target_pct=dec("8"),
            )
        )
        sync_equity(repo, equity_usd=dec("1004"), cash_usd=dec("810"), now=now, mode="live")
    finally:
        repo.close()

    app = WebApp(
        settings=settings,
        strategy=strategy,
        guards=guards,
        repo_factory=lambda: Repo(Database(settings.db_path)),
        market_data=build_market(),
        engine_factory=lambda m: StubEngine(m),
        token=TOKEN,
    )
    app.prime()
    status = app.status()
    assert status["account"]["source"] == "live-readonly"
    assert status["account"]["cash_usd"] == "810.00"
    assert status["account"]["equity_usd"] == "1004.00"

    perf = performance_view(app)["performance"]
    assert perf["equity_usd"] == "1004.00"
    assert perf["pnl_usd"] == "4.00"


def test_runner_fast_defense_interval(tmp_path):
    from alpha_shield.engine.loop import resolve_loop_interval
    from alpha_shield.web import Runner

    class DummyRepo:
        def __init__(self, positions):
            self._positions = positions

        def positions(self):
            return list(self._positions)

    class DummyEngine:
        def __init__(self, positions):
            self.repo = DummyRepo(positions)

    empty_engine = DummyEngine([])
    holding_engine = DummyEngine([object()])
    assert resolve_loop_interval(empty_engine, 300, 15, skipped=None) == 300
    assert resolve_loop_interval(holding_engine, 300, 15, skipped=None) == 15
    assert resolve_loop_interval(holding_engine, 300, 15, skipped="after-hours") == 300

    runner = Runner(lambda m: StubEngine(m), interval=300, fast_interval=15)
    assert runner.state.as_dict(runner.interval, runner.fast_interval)["fast_interval_seconds"] == 15
    assert runner.state.as_dict(runner.interval, runner.fast_interval)["active_interval_seconds"] == 300


def test_live_mode_with_no_account_defaults_to_zero_not_paper_cash(tmp_path):
    from alpha_shield.web import performance_view

    state_dir = tmp_path / "state"
    settings = load_settings(env={"ALPHA_MODE": "live"}, root=ROOT, mode="live", data_dir=str(state_dir))
    _s, strategy, guards = load_all(root=ROOT, mode="live", data_dir=str(state_dir))
    app = WebApp(
        settings=settings,
        strategy=strategy,
        guards=guards,
        repo_factory=lambda: Repo(Database(settings.db_path)),
        market_data=build_market(),
        engine_factory=lambda m: StubEngine(m),
        token=TOKEN,
    )
    perf = performance_view(app)["performance"]
    assert perf["mode"] == "live"
    assert perf["equity_usd"] == "0.00"
    assert perf["cash_usd"] == "0.00"


def test_live_first_connect_rebases_stale_capital(tmp_path):
    """처음 토스 계좌를 연결했는데 지난 테스트 입금이 원금에 남아 누적 수익이 -$1,700 으로 보이던 문제."""
    from datetime import datetime

    from alpha_shield.reporting.performance import record_cashflow
    from alpha_shield.web import performance_view

    state_dir = tmp_path / "state"
    settings = load_settings(env={"ALPHA_MODE": "live"}, root=ROOT, mode="live", data_dir=str(state_dir))
    _s, strategy, guards = load_all(root=ROOT, mode="live", data_dir=str(state_dir))
    app = WebApp(
        settings=settings,
        strategy=strategy,
        guards=guards,
        repo_factory=lambda: Repo(Database(settings.db_path)),
        market_data=build_market(),
        engine_factory=lambda m: StubEngine(m),
        token=TOKEN,
    )
    now = datetime.now(tz=ET)
    repo = Repo(Database(settings.db_path))
    try:
        record_cashflow(repo, at=now, kind="DEPOSIT", amount_usd=dec("1700"), note="지난 테스트")
        record_cashflow(repo, at=now, kind="DEPOSIT", amount_usd=dec("425.44"), source="initial")
    finally:
        repo.close()
    app._account_view = lambda repo, snapshot, mode: {  # type: ignore[method-assign]
        "equity_usd": "425.44", "cash_usd": "425.44", "positions_value": "0",
        "buffer_usd": "63.82", "spendable_usd": "361.62", "source": "live",
    }
    perf = performance_view(app)["performance"]
    assert perf["mode"] == "live"
    assert perf["equity_usd"] == "425.44"
    assert perf["net_contributed_usd"] == "425.44"
    assert perf["pnl_usd"] == "0.00"
    assert perf["lifetime_pnl_usd"] == "0.00"
    assert perf["lifetime_pnl_pct"] == "0.00"
    assert len(perf["cashflows"]) == 1


def test_app_auto_start_uses_runner_start(tmp_path):
    state_dir = tmp_path / "state"
    settings = load_settings(env={"ALPHA_MODE": "paper"}, root=ROOT, mode="paper", data_dir=str(state_dir))
    _s, strategy, guards = load_all(root=ROOT, mode="paper", data_dir=str(state_dir))
    app = WebApp(
        settings=settings,
        strategy=strategy,
        guards=guards,
        repo_factory=lambda: Repo(Database(settings.db_path)),
        market_data=build_market(),
        engine_factory=lambda m: StubEngine(m),
        token=TOKEN,
    )
    app.prime()
    app.runner.start("paper")
    try:
        assert app.runner.running
        assert app.runner.state.mode == "paper"
    finally:
        app.runner.stop(timeout=2.0)


def test_performance_page_injects_session_token(harness):
    parsed = urlparse(harness.base_url)
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=10)
    conn.request("GET", "/performance")
    response = conn.getresponse()
    html = response.read().decode("utf-8")
    conn.close()
    assert response.status == 200
    assert "botToggleBtn" in html
    assert TOKEN in html
    assert "__ALPHA_TOKEN__" not in html


def test_control_set_interval_supports_one_second_and_persists(tmp_path):
    state_dir = tmp_path / "state"
    settings = load_settings(env={"ALPHA_MODE": "paper"}, root=ROOT, mode="paper", data_dir=str(state_dir))
    _s, strategy, guards = load_all(root=ROOT, mode="paper", data_dir=str(state_dir))

    def make_app():
        return WebApp(
            settings=settings,
            strategy=strategy,
            guards=guards,
            repo_factory=lambda: Repo(Database(settings.db_path)),
            market_data=build_market(),
            engine_factory=lambda m: StubEngine(m),
            token=TOKEN,
        )

    app = make_app()
    code, body = app.control({"action": "set-interval", "interval_seconds": 10, "fast_interval_seconds": 1})
    assert code == 200
    assert body["ok"] is True
    assert body["runner"]["interval_seconds"] == 10
    assert body["runner"]["fast_interval_seconds"] == 1

    # 새 WebApp 기동 시 DB에 저장된 주기가 그대로 복원되어야 한다
    app2 = make_app()
    assert app2.runner.interval == 10
    assert app2.runner.fast_interval == 1


def test_day_night_theme_toggle_in_webui_and_docs(harness):
    # Built-in web dashboard (webui.py)
    parsed = urlparse(harness.base_url)
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=10)
    conn.request("GET", f"/?token={TOKEN}")
    response = conn.getresponse()
    html = response.read().decode("utf-8")
    conn.close()
    assert response.status == 200
    assert "themeToggleBtn" in html
    assert 'data-theme="day"' in html
    assert 'data-theme="night"' in html
    assert "alpha_theme" in html

    # Static PWA docs/index.html
    index_html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    assert "themeToggleBtn" in index_html
    assert 'data-theme="day"' in index_html
    assert 'data-theme="night"' in index_html
    assert "alpha_theme" in index_html
    assert "#FAF7F2" in index_html


def test_perf_default_unit_is_usd():
    """누적 토탈 수익·수익 곡선의 기본 통화는 달러($)여야 한다(사용자 요청).

    원/코스피/통합으로 직접 바꾸는 토글은 그대로 남고, 초기 디폴트만 달러다.
    """
    index_html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    assert 'data-unit="usd" class="on"' in index_html
    assert 'data-unit="krw" class="on"' not in index_html
    assert 'data-cur="usd" class="on"' in index_html
    assert 'data-cur="krw" class="on"' not in index_html
    assert 'id="totalPnl">$0.00<' in index_html
    assert 'currency: "usd"' in index_html
    assert 'unit: "usd"' in index_html
    # 사용자가 직접 바꾸는 토글 버튼은 유지
    assert 'data-unit="krw"' in index_html
    assert 'data-cur="krw"' in index_html
    assert 'data-cur="pct"' in index_html


def test_sqlite_connection_works_across_worker_threads(tmp_path):
    """웹 스레드에서 생성한 Repo/Database 를 백그라운드 루프 스레드에서 사용해도 충돌하지 않아야 한다."""
    import threading

    db = Database(tmp_path / "thread_test.db")
    db.initialize()
    repo = Repo(db)
    errors: list[Exception] = []

    def worker():
        try:
            repo.kv_set("thread_check", "ok")
            assert repo.kv_get("thread_check") == "ok"
            assert repo.positions() == []
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    t = threading.Thread(target=worker)
    t.start()
    t.join(timeout=5)
    repo.close()
    assert not errors, f"cross-thread SQLite failed: {errors!r}"


def test_http_response_decompresses_gzip_and_deflate():
    import gzip
    import zlib
    from alpha_shield.net import HttpResponse

    raw_json = b'{"result":{"cashBuyingPower":"425.00"}}'
    gz = HttpResponse(status=200, headers={"Content-Encoding": "gzip"}, body=gzip.compress(raw_json))
    assert gz.json() == {"result": {"cashBuyingPower": "425.00"}}
    assert '"425.00"' in gz.text()

    # Content-Encoding 헤더가 없어도 gzip 매직 바이트(\x1f\x8b)면 자동 해제되어야 한다
    gz_no_header = HttpResponse(status=400, headers={}, body=gzip.compress(b'{"error":{"message":"ok"}}'))
    assert gz_no_header.json() == {"error": {"message": "ok"}}

    df = HttpResponse(status=200, headers={"Content-Encoding": "deflate"}, body=zlib.compress(raw_json))
    assert df.json() == {"result": {"cashBuyingPower": "425.00"}}


def test_web_sync_live_broker_positions_uses_snapshot_vix(harness):
    from decimal import Decimal as d
    from alpha_shield.models import AccountState, PositionView
    from alpha_shield.web import MarketSnapshot

    account = AccountState(
        cash_usd=d("244.62"),
        equity_usd=d("425.65"),
        positions={
            "AAPL": PositionView(symbol="AAPL", qty=d("0.260623"), avg_price=d("346.59"), last_price=d("347.10")),
        },
        as_of=harness.app.clock(),
    )
    snap = MarketSnapshot(vix=d("16.5"))
    repo = harness.app.repo_factory()
    try:
        harness.app._sync_live_broker_positions(repo, account, snap, {"AAPL": d("347.10")})
        pos = repo.position("AAPL")
        assert pos is not None
        assert pos.qty == d("0.260623")
        assert pos.tp_target_pct == d("8.0")
    finally:
        repo.close()




