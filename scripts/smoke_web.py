"""web/엔진 스모크 테스트 — 결측·0거래량·QQQ 미조회 같은 최악 조건에서도 500/예외 0건 확인.

실행: cd autostock_work && python scripts/smoke_web.py
"""

from __future__ import annotations

import http.client
import json
import pathlib
import sys
import tempfile
import threading
from datetime import date, datetime, timedelta
from decimal import Decimal
from urllib.parse import urlparse

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from alpha_shield.broker import PaperBroker
from alpha_shield.calendar import StaticUsCalendar
from alpha_shield.clock import ET, FixedClock
from alpha_shield.config import load_all, load_settings
from alpha_shield.engine.loop import Engine
from alpha_shield.marketdata.base import InMemoryMarketData
from alpha_shield.models import Bar, Position, Quote
from alpha_shield.safety import AccountKillSwitch
from alpha_shield.state.db import Database
from alpha_shield.state.repo import Repo
from alpha_shield.web import WebApp, create_server

UNIVERSE = ["NVDA", "TSLA", "AMZN", "TSM", "AVGO", "QQQ", "AAPL", "GOOGL", "JPM", "CAT"]


def dec(value) -> Decimal:
    return Decimal(str(value))


def flat_daily(close="100", volume="0"):
    day = date(2026, 11, 30)
    return [
        Bar(
            timestamp=datetime.combine(day - timedelta(days=219 - idx), datetime.min.time(), tzinfo=ET),
            open=dec(close),
            high=dec(close),
            low=dec(close),
            close=dec(close),
            volume=dec(volume),
        )
        for idx in range(220)
    ]


def degenerate_market() -> InMemoryMarketData:
    """QQQ 시세 없음 · 0거래량 일봉 · 3봉짜리 분봉 · 시세 결측 종목 섞기."""
    now = datetime(2026, 12, 1, 10, 30, tzinfo=ET)
    quotes = {}
    daily = {}
    intraday = {}
    for idx, symbol in enumerate(UNIVERSE):
        if symbol == "QQQ":
            continue  # 지수 시세 결측 → 급락 가드가 조용히 꺼져야 한다
        if symbol == "CAT":
            continue  # 시세 자체 결측
        quotes[symbol] = Quote(symbol=symbol, last_price=dec(96 + idx), timestamp=now)
        daily[symbol] = flat_daily("100", "0")  # 거래량 0
        intraday[symbol] = [
            Bar(
                timestamp=now - timedelta(minutes=3 - k),
                open=dec("100"),
                high=dec("100"),
                low=dec("99"),
                close=dec("99"),
                volume=dec("0"),  # RVOL/VWAP 0 나누기 방어
            )
            for k in range(3)
        ]
    return InMemoryMarketData(
        quotes=quotes, daily=daily, intraday=intraday, futures={"NQ=F": None}, closes={}
    )


def main() -> int:
    failures: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        base = pathlib.Path(tmp)
        settings = load_settings(env={}, root=ROOT, mode="dry-run", data_dir=str(base / "state"))
        _settings, strategy, guards = load_all(root=ROOT, mode="dry-run", data_dir=str(base / "state"))
        market = degenerate_market()
        clock = FixedClock(datetime(2026, 12, 1, 10, 30, tzinfo=ET))

        def repo_factory() -> Repo:
            return Repo(Database(settings.db_path))

        repo = repo_factory()
        # 보유 포지션 1개(분봉 부족·거래량 0) → 급락 신호가 꺼진 채로 정상 판정
        repo.save_position(
            Position("NVDA", dec("0.5"), dec("110"), clock.now() - timedelta(hours=3), date(2026, 12, 1), dec("5"))
        )
        repo.close()

        broker = PaperBroker(dec("380"), slippage_bps=dec("0"), commission_bps=dec("0"), clock=clock.now)
        engine = Engine(
            mode="dry-run",
            strategy=strategy,
            guards_config=guards,
            repo=repo_factory(),
            broker=broker,
            market_data=market,
            calendar=StaticUsCalendar(ROOT / "config" / "market_calendar_2026.json"),
            clock=clock,
            halt_file=base / "halt.flag",
        )

        # 1) 실제 엔진 사이클 — 결측·0거래량에서도 예외 없이 끝나야 한다
        try:
            report = engine.run_cycle()
            print(f"engine.run_cycle OK · skipped={report.skipped} blocked={len(report.blocked)}")
        except Exception as exc:  # noqa: BLE001
            failures.append(f"engine.run_cycle 예외: {type(exc).__name__}: {exc}")

        app = WebApp(
            settings=settings,
            strategy=strategy,
            guards=guards,
            repo_factory=repo_factory,
            market_data=market,
            engine_factory=lambda mode: engine,
            calendar=StaticUsCalendar(ROOT / "config" / "market_calendar_2026.json"),
            token="smoke-token",
        )
        app.prime()

        # 2) 페이로드 직접 호출 — 캐시 상태에서도 예외 없음
        try:
            status = app.status()
            print(
                "app.status OK · universe=%d · crash=%s · buy_halt=%s"
                % (len(status["universe"]), status["guards"]["crash"]["active"], status["buy_halt"]["halted"])
            )
            assert status["guards"]["crash"]["active"] is False, "QQQ 결측이면 급락 아님"
            json.dumps(status, ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001
            failures.append(f"app.status 예외: {type(exc).__name__}: {exc}")

        try:
            kr = app.kr_status()
            print("app.kr_status OK" if kr.get("ok") or kr.get("enabled") is False else "app.kr_status 비정상")
            json.dumps(kr, ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001
            failures.append(f"app.kr_status 예외: {type(exc).__name__}: {exc}")

        # 3) Kill Switch 발동 시 배너
        repo = repo_factory()
        try:
            AccountKillSwitch(repo, guards.kill_switch).trip("api-errors", clock.now(), {"streak": 6})
        finally:
            repo.close()
        try:
            status = app.status()
            assert status["buy_halt"]["halted"] is True
            assert status["buy_halt"]["label"] == "이번 사이클 매수 정지 중 (Kill Switch: api-errors)"
            print("kill-switch banner OK:", status["buy_halt"]["label"])
        except Exception as exc:  # noqa: BLE001
            failures.append(f"kill switch banner 예외: {type(exc).__name__}: {exc}")

        # 4) 실제 HTTP — 화면·API·정적 파일
        server = create_server(app, "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address[:2]
        routes = [
            ("/", None),
            ("/board", None),
            ("/api/status", "smoke-token"),
            ("/api/board", "smoke-token"),
            ("/api/status?market=kr", "smoke-token"),
            ("/api/board?market=kr", "smoke-token"),
            ("/api/performance?period=all&market=us", "smoke-token"),
            ("/api/performance?period=today&market=kr", "smoke-token"),
            ("/api/health", None),
            ("/sw.js", None),
            ("/manifest.webmanifest", None),
            ("/icon.svg", None),
        ]
        try:
            for path, token in routes:
                conn = http.client.HTTPConnection(host, port, timeout=30)
                headers = {"X-Alpha-Token": token} if token else {}
                conn.request("GET", path, headers=headers)
                response = conn.getresponse()
                body = response.read()
                conn.close()
                ok = response.status == 200 and body
                if path.startswith("/api/"):
                    try:
                        payload = json.loads(body.decode("utf-8"))
                        # KR 미설정(dry-run)은 ok=false + enabled=false 가 정상 응답이다
                        if payload.get("enabled") is False or payload.get("error") == "kr-disabled":
                            ok = ok
                        else:
                            ok = ok and payload.get("ok") is not False
                    except Exception:  # noqa: BLE001
                        ok = False
                print(f"{path:44s} -> {response.status} {'OK' if ok else 'FAIL'}")
                if not ok:
                    failures.append(f"HTTP {path} status={response.status}")
                if path == "/api/board" and response.status == 200:
                    payload = json.loads(body.decode("utf-8"))
                    if "buy_halt" not in payload:
                        failures.append("/api/board 응답에 buy_halt 없음")
        finally:
            app.runner.stop(timeout=1)
            app.stop_feed()
            server.shutdown()
            server.server_close()

    print()
    if failures:
        print("실패", len(failures), "건")
        for item in failures:
            print(" -", item)
        return 1
    print("SMOKE OK — 예외/500/JSON 오류 0건")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
