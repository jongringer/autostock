"""프로세스 실행 진입점 — dry-run / paper / live."""

from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .broker import DryRunBroker, PaperBroker, TossBroker
from .broker.dryrun import DryRunKrBroker
from .broker.toss import TossKrBroker
from .broker.paper import PaperKrBroker, RepoPaperStore
from .calendar import StaticKrCalendar, StaticUsCalendar, TossKrCalendar, TossUsCalendar, build_calendar
from .clock import SystemClock
from .config import ConfigError, Settings, load_all, load_settings, load_strategy_kr
from .engine.alerts import Alerter, DecisionLog
from .engine.kr import KrEngine
from .engine.loop import Engine
from .marketdata import (
    CompositeMarketData,
    MacroCalendarError,
    NasdaqEarningsCalendar,
    SecFilingsProvider,
    TossClient,
    TossMarketData,
    YahooHeadlineProvider,
    YahooKrMarketData,
    YahooMarketData,
    load_macro_calendar,
)
from .net import RetryingTransport, UrllibTransport
from .reporting.ledger import export_ledger
from .safety import LiveOrdersDisabled, SafetyLock
from .state.db import Database
from .state.repo import Repo

LOG = logging.getLogger("alpha_shield")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="alpha-shield",
        description="ALPHA SHIELD v3.3 (6-1-F) 미국장 2슬롯 소수점 자동매매",
    )
    parser.add_argument("--version", action="version", version=f"alpha-shield {__version__}")
    parser.add_argument("--mode", choices=["dry-run", "paper", "live"], help="실행 모드 (기본: .env 의 ALPHA_MODE 또는 dry-run)")
    parser.add_argument("--config-root", default=None, help="프로젝트 루트 (기본: 자동 탐지)")
    parser.add_argument("--data-dir", default=None, help="상태 디렉터리 (기본: ./state)")
    parser.add_argument("--once", action="store_true", help="사이클 1회 후 종료")
    parser.add_argument("--loop", action="store_true", help="5분 주기로 계속 실행")
    parser.add_argument("--interval", type=int, default=300, help="사이클 간격(초, 기본 300)")
    parser.add_argument("--cycles", type=int, default=None, help="--loop 에서 최대 사이클 수")
    parser.add_argument("--check", action="store_true", help="설정·환경 점검만 하고 종료")
    parser.add_argument("--status", action="store_true", help="현재 포지션·주문·일일 상태 출력")
    parser.add_argument("--export-ledger", metavar="YYYY-MM", nargs="?", const="", help="거래 원장 CSV 내보내기")
    parser.add_argument("--reconcile", action="store_true", help="브로커 보유와 로컬 원장을 즉시 대조")
    parser.add_argument(
        "--reset-kill-switch",
        action="store_true",
        help="계좌 Kill Switch(Safe Halt·api-errors 등)와 state/halt.flag 를 해제하고 종료",
    )
    parser.add_argument("--web", action="store_true", help="봇 내장 웹 대시보드 실행 (기본 http://127.0.0.1:8080)")
    parser.add_argument("--auto-start", action="store_true", help="--web 실행과 동시에 매매 루프 자동 가동")
    parser.add_argument("--host", default="127.0.0.1", help="웹 대시보드 바인딩 주소 (기본 127.0.0.1 — 로컬 전용)")
    parser.add_argument("--port", type=int, default=8080, help="웹 대시보드 포트 (기본 8080)")
    parser.add_argument("--web-refresh", type=int, default=60, help="웹 대시보드 시세 갱신 주기(초, 기본 60)")
    parser.add_argument(
        "--market",
        choices=["us", "kr", "both"],
        default="us",
        help="실행 시장 (기본 us · kr 이면 코스피 엔진 · both 는 미국장 실행 + 웹에 두 시장 표시)",
    )
    return parser


def setup_logging(settings: Settings) -> None:
    level = getattr(logging, settings.log_level, logging.INFO)
    root = logging.getLogger()
    root.setLevel(level)
    if root.handlers:
        return
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(console)
    try:
        settings.log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            settings.log_dir / "alpha-shield.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8"
        )
        file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.addHandler(file_handler)
    except OSError as exc:  # pragma: no cover
        LOG.warning("파일 로그를 열 수 없습니다: %s", exc)


def build_engine(settings: Settings, strategy, guards, repo: Repo, root: Path) -> Engine:
    transport = RetryingTransport(UrllibTransport())
    yahoo = YahooMarketData(transport)
    clock = SystemClock()

    toss_client = None
    crosscheck = None
    if settings.normalized_mode == "live":
        if not settings.toss_client_id or not settings.toss_client_secret:
            raise ConfigError("live 모드에는 TOSS_CLIENT_ID / TOSS_CLIENT_SECRET 이 필요합니다")
        toss_client = TossClient(
            settings.toss_client_id,
            settings.toss_client_secret,
            settings.token_path,
            base_url=settings.toss_base_url,
            account_seq=settings.toss_account_seq,
            transport=transport,
        )
        calendar = TossUsCalendar(toss_client, StaticUsCalendar(root / "config"))
        market_data = CompositeMarketData(TossMarketData(toss_client), yahoo)

        def _yahoo_crosscheck(symbol: str):
            """이상 틱 가드 보조 시세 — 토스 1차 시세와 독립된 Yahoo 공개 시세."""
            try:
                quote = yahoo.quotes([symbol]).get(symbol)
            except Exception:  # noqa: BLE001 - 보조 소스 실패는 미확인
                return None
            return None if quote is None else quote.last_price

        crosscheck = _yahoo_crosscheck

        safety = SafetyLock(settings.live_orders_env, settings.armed_file)
        safety.assert_live()
        broker = TossBroker(
            toss_client,
            safety,
            min_order_usd=strategy.capital.min_order_usd,
            session_provider=lambda now: calendar.session_on(now.date()),
            fractional_close_buffer_min=guards.session.fractional_close_buffer_min,
            allow_fractional_premarket_sell=settings.allow_fractional_premarket_sell,
            clock=clock.now,
        )
    else:
        calendar = StaticUsCalendar(root / "config")
        market_data = yahoo
        if settings.normalized_mode == "paper":
            broker = PaperBroker(
                settings.paper_starting_cash,
                slippage_bps=strategy.paper.slippage_bps,
                commission_bps=strategy.paper.commission_bps,
                store=RepoPaperStore(repo),
                clock=clock.now,
            )
        else:
            broker = DryRunBroker(settings.paper_starting_cash, clock=clock.now)

    earnings = NasdaqEarningsCalendar(transport, cache_seconds=guards.events.earnings_cache_seconds)
    filings = SecFilingsProvider(transport, settings.sec_user_agent)
    news = YahooHeadlineProvider(
        transport,
        guards.news.feed_url,
        limit=guards.news.lookback_items,
    )
    macro_path = Path(guards.macro.calendar_file)
    if not macro_path.is_absolute():
        macro_path = root / macro_path
    try:
        macro_calendar = load_macro_calendar(macro_path, guards.macro.drawdown_boost_pct)
    except MacroCalendarError as exc:
        LOG.error("%s — 거시 가드 fail-closed 로 동작합니다", exc)
        macro_calendar = None

    alerter = Alerter(
        settings.log_dir / "alerts.jsonl",
        webhook_url=settings.alert_webhook_url,
        transport=transport,
        clock=clock.now,
    )
    decision_log = DecisionLog(settings.log_dir / f"decisions-{clock.now().date().isoformat()}.jsonl")
    return Engine(
        mode=settings.normalized_mode,
        strategy=strategy,
        guards_config=guards,
        repo=repo,
        broker=broker,
        market_data=market_data,
        calendar=calendar,
        clock=clock,
        halt_file=settings.halt_file,
        alerter=alerter,
        decision_log=decision_log,
        earnings_provider=earnings,
        filings_provider=filings,
        news_provider=news,
        macro_calendar=macro_calendar,
        allow_fractional_premarket_sell=settings.allow_fractional_premarket_sell,
        tick_crosscheck=crosscheck,
    )


def kr_data_dir(settings: Settings) -> Path:
    """코스피 원장 폴더 — 미국장과 DB·상태 파일을 섮지 않게 분리한다."""
    return settings.data_dir / "kr"


def build_kr_engine(settings: Settings, strategy, guards, repo: Repo, root: Path) -> KrEngine:
    """코스피 엔진 — 같은 계좌의 원화 예수금·정수 1주 주문."""
    transport = RetryingTransport(UrllibTransport())
    yahoo = YahooKrMarketData(YahooMarketData(transport))
    clock = SystemClock()
    if settings.normalized_mode == "live":
        if not settings.toss_client_id or not settings.toss_client_secret:
            raise ConfigError("live 모드에는 TOSS_CLIENT_ID / TOSS_CLIENT_SECRET 이 필요합니다")
        toss_client = TossClient(
            settings.toss_client_id,
            settings.toss_client_secret,
            settings.token_path,
            base_url=settings.toss_base_url,
            account_seq=settings.toss_account_seq,
            transport=transport,
        )
        static = StaticKrCalendar(root / "config" / "kr_market_calendar_2026.json")
        calendar = TossKrCalendar(toss_client, fallback=static)
        market_data = TossMarketData(toss_client)
        safety = SafetyLock(settings.live_orders_env, settings.armed_file)
        safety.assert_live()
        broker = TossKrBroker(
            toss_client,
            safety,
            min_order_krw=strategy.capital.min_order_krw,
            session_provider=lambda now: calendar.session_on(now.astimezone(calendar_timezone()).date()),
            clock=clock.now,
        )
    else:
        calendar = StaticKrCalendar(root / "config" / "kr_market_calendar_2026.json")
        market_data = yahoo
        if settings.normalized_mode == "paper":
            broker = PaperKrBroker(
                strategy.paper.starting_cash_krw,
                slippage_bps=strategy.paper.slippage_bps,
                commission_bps=strategy.paper.commission_bps,
                tax_bps=strategy.paper.tax_bps,
                store=RepoPaperStore(repo, key="paper_state_kr"),
                clock=clock.now,
            )
        else:
            broker = DryRunKrBroker(strategy.paper.starting_cash_krw, clock=clock.now)
    alerter = Alerter(
        settings.log_dir / "alerts-kr.jsonl",
        webhook_url=settings.alert_webhook_url,
        transport=transport,
        clock=clock.now,
    )
    decision_log = DecisionLog(settings.log_dir / f"decisions-kr-{clock.now().strftime('%Y-%m-%d')}.jsonl")
    return KrEngine(
        mode=settings.normalized_mode,
        strategy=strategy,
        guards_config=guards,
        repo=repo,
        broker=broker,
        market_data=market_data,
        calendar=calendar,
        clock=clock,
        halt_file=settings.halt_file,
        alerter=alerter,
        decision_log=decision_log,
    )


def calendar_timezone():
    from .clock import KST

    return KST


def clock_today(engine):
    from .clock import kst_date

    return kst_date(engine.clock.now())


def print_check(settings: Settings, strategy, guards) -> None:
    print("=== ALPHA SHIELD v3.4 점검 ===")
    print(json.dumps(settings.as_safe_dict(), ensure_ascii=False, indent=2))
    print(f"유니버스: {', '.join(f'{symbol}({weight})' for symbol, weight in strategy.universe.weights.items())}")
    print(f"자금: {strategy.capital.slots}슬롯 · {strategy.capital.describe_sizing()}")
    print(
        f"버퍼: max(자산x{strategy.capital.cash_buffer_pct:.0%}, ${strategy.capital.cash_buffer_min_usd})"
        f" / 최소주문 ${strategy.capital.min_order_usd}"
    )
    print(
        f"진입: HOD -{strategy.entry.atr_drawdown_multiple}xATR({strategy.entry.atr_period})%, "
        f"RSI({strategy.entry.rsi_period})<={strategy.entry.rsi_max}, SMA{strategy.entry.sma_period}x"
        f"{strategy.entry.sma_floor_ratio}"
    )
    print(
        f"거래량: 지지 {strategy.entry.volume_spike_multiple}x(점수 x{strategy.entry.volume_score_boost}) / "
        f"음봉차단 {strategy.entry.volume_dump_block_multiple}x / "
        f"돌파 {'ON' if strategy.entry.breakout_enabled else 'OFF'}({strategy.entry.breakout_volume_multiple}x, "
        f"+{strategy.entry.breakout_min_surge_pct}%, HOD±{strategy.entry.breakout_near_hod_pct}%, "
        f"RSI<={strategy.entry.breakout_rsi_max})"
    )
    print(
        f"청산: 손절 max(-{strategy.exit.stop_loss_pct}%, -{strategy.exit.stop_loss_atr_multiple}xATR%)"
        f"(상한 -{strategy.exit.stop_loss_max_pct}%) / 물타기 -{strategy.exit.stop_loss_added_pct}% / "
        f"돌파 -{strategy.exit.stop_loss_breakout_pct}% / "
        f"익절 VIX<{strategy.exit.take_profit_vix_low} +{strategy.exit.take_profit_low_vix_pct}% "
        f"아니면 +{strategy.exit.take_profit_high_vix_pct}% / {strategy.exit.time_exit_trading_days}거래일 / "
        f"조기 트레일링 +{strategy.exit.early_trailing_trigger_pct}% (고점 -{strategy.exit.trailing_drawdown_pct}%)"
    )
    print(
        f"급락 방어: 패닉셀 {strategy.exit.panic_dump_drop_pct}%↓+RVOL{strategy.exit.panic_dump_rvol}x / "
        f"지수 -{strategy.exit.market_crash_index_pct}%↓·VIX {strategy.exit.market_crash_vix}↑ → 매수정지·손절 -{strategy.exit.market_crash_stop_pct}% / "
        f"VWAP붕괴 {strategy.exit.vwap_breakdown_pnl_pct}%↓·고점 -{strategy.exit.vwap_breakdown_hod_pct}%↓·{strategy.exit.vwap_breakdown_bars}봉"
    )
    print(f"가드: NQ -{guards.market.nq_block_pct}% / VIX {guards.market.vix_block} / 시세지연 {guards.data.max_quote_age_seconds}s")
    print(
        f"연장시간: 프리 04:00~09:30 · 애프터 16:00~20:00 · 야간(23/5) 21:00~03:55 ET"
        f" / 갭 가드 {'ON' if guards.extended.enabled else 'OFF'} — 종목 ≤ -{guards.extended.symbol_gap_block_pct}% · "
        f"{guards.extended.index_symbol} ≤ -{guards.extended.index_gap_block_pct}% → 개장 후 "
        f"{guards.extended.block_minutes_after_open}분 신규 매수 정지"
    )
    print(
        f"계좌: {guards.account.settlement} / PDT {guards.account.pdt_day_trade_limit}회(5영업일, "
        f"${guards.account.pdt_min_equity_usd} 미만) / Kill Switch 일손실 -{guards.kill_switch.daily_loss_pct}% "
        f"· MDD -{guards.kill_switch.mdd_pct}% · API {guards.kill_switch.api_error_window_seconds}초 내 "
        f"{guards.kill_switch.api_error_threshold}회({guards.kill_switch.api_error_recovery_minutes}분 무오류 시 자동해제)"
    )
    print(f"프리마켓 소수점 매도: {'허용' if settings.allow_fractional_premarket_sell else '미지원(09:30~09:32 예약 큐)'}")
    lock = SafetyLock(settings.live_orders_env, settings.armed_file)
    print(f"이중 안전잠금: {json.dumps(lock.describe(), ensure_ascii=False)}")
    if settings.normalized_mode == "live" and not lock.live_allowed:
        print("!! live 모드지만 이중 잠금이 풀리지 않았습니다 — 실주문이 거부됩니다.")


def print_reset_kill_switch(settings: Settings, guards, repo: Repo, kr_repo_factory=None) -> None:
    """계좌 Kill Switch(Safe Halt)와 수동 킬스위치(state/halt.flag)를 해제한다."""
    from .safety import AccountKillSwitch, HaltSwitch

    now = SystemClock().now()
    for label, factory_or_repo in (
        ("미국장", repo),
        ("코스피", kr_repo_factory() if kr_repo_factory is not None else None),
    ):
        if factory_or_repo is None:
            continue
        try:
            kill = AccountKillSwitch(factory_or_repo, guards.kill_switch)
            before = kill.describe()
            if before.get("active"):
                print(f"[{label}] 계좌 Kill Switch 해제 — 원인: {before.get('reason') or '-'} (발동 {before.get('at')})")
            else:
                print(f"[{label}] 계좌 Kill Switch 는 이미 대기 상태였습니다.")
            kill.reset(now)
        finally:
            if label == "코스피" and factory_or_repo is not None:
                factory_or_repo.close()

    halt = HaltSwitch(settings.halt_file)
    if halt.halted:
        print(f"수동 킬스위치(state/halt.flag) 해제 — 내용: {halt.reason()}")
        try:
            halt.path.unlink()
        except OSError as exc:
            print(f"!! halt.flag 를 지우지 못했습니다: {exc}")
    else:
        print("수동 킬스위치(state/halt.flag)는 걸려 있지 않았습니다.")

    lock = SafetyLock(settings.live_orders_env, settings.armed_file)
    print(f"이중 안전잠금: {json.dumps(lock.describe(), ensure_ascii=False)}")
    if not lock.live_allowed:
        print("참고: 실주문은 LIVE_ORDERS=true 와 state/ARMED 가 모두 있어야 열립니다(자동으로 풀지 않음).")
    print("해제 완료 — 봇이 실행 중이면 다음 사이클부터 신규 주문 판단을 다시 합니다.")


def print_status(repo: Repo) -> None:
    positions = repo.positions()
    print(f"포지션 {len(positions)}건")
    for position in positions:
        print(
            f"  {position.symbol}: qty={position.qty} avg={position.avg_price} "
            f"TP={position.tp_target_pct}% adds={position.add_count} entry={position.first_entry_date}"
        )
    print("최근 주문 10건")
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    recent = repo.orders_since(epoch)[-10:]
    for record in recent:
        print(
            f"  {record.created_at.isoformat()} {record.side:4} {record.symbol:6} "
            f"{record.status:14} qty={record.filled_qty} avg={record.avg_price} {record.reason}"
        )
    print(f"테이블: {repo.table_counts()}")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = Path(args.config_root).resolve() if args.config_root else None
    try:
        settings, strategy, guards = load_all(root=root, mode=args.mode, data_dir=args.data_dir)
        setup_logging(settings)
    except ConfigError as exc:
        print(f"설정 오류: {exc}", file=sys.stderr)
        return 2

    repo = Repo(Database(settings.db_path))
    kr_strategy = None
    if args.web or args.check or args.reset_kill_switch or args.market in ("kr", "both"):
        try:
            kr_strategy = load_strategy_kr(
                (root / "config" / "strategy_kr.yaml") if root is not None else None
            )
        except ConfigError as exc:
            print(f"코스피 설정 오류: {exc}", file=sys.stderr)
            return 2
    kr_db = kr_data_dir(settings) / "alpha_shield.db"

    def kr_repo_factory() -> Repo:
        return Repo(Database(kr_db))

    try:
        if args.reset_kill_switch:
            print_reset_kill_switch(settings, guards, repo, kr_repo_factory if kr_strategy is not None else None)
            return 0
        if args.check:
            print_check(settings, strategy, guards)
            if kr_strategy is not None:
                print("--- 코스피 (ALPHA_SHIELD KR) ---")
                print(f"유니버스: {', '.join(f'{kr_strategy.name(code)}({code})' for code in kr_strategy.universe.symbols)}")
                print(f"자금: {kr_strategy.capital.slots}슬롯 · {kr_strategy.capital.describe_sizing()}")
                print(f"세션: {kr_strategy.session.describe()}")
                for equity in ("1000000", "3000000", "10000000"):
                    plan = kr_strategy.capital.sizing(__import__("decimal").Decimal(equity))
                    print(
                        f"  {int(equity):,}원 -> 버퍼 {int(plan.buffer_krw):,} · 운용 {int(plan.usable_krw):,} "
                        f"· 슬롯 {int(plan.slot_cap_krw):,} · 1차 {int(plan.entry_krw):,} · 물타기 {int(plan.add_krw):,}"
                    )
            return 0
        if args.status:
            print_status(repo)
            return 0
        if args.export_ledger is not None:
            month = args.export_ledger or None
            path = export_ledger(repo, settings.root / "ledger", month)
            print(f"원장 내보내기 완료: {path}")
            return 0

        if args.web:
            from .web import WebApp, serve

            transport = RetryingTransport(UrllibTransport())
            yahoo = YahooMarketData(transport)
            calendar = build_calendar(settings.normalized_mode, None, settings.root)

            def repo_factory() -> Repo:
                # 요청·엔진마다 별도 SQLite 연결 (스레드 간 공유 금지)
                return Repo(Database(settings.db_path))

            def engine_factory(mode: str) -> Engine:
                scoped = load_settings(root=settings.root, mode=mode, data_dir=str(settings.data_dir))
                return build_engine(scoped, strategy, guards, repo_factory(), settings.root)

            app = WebApp(
                settings=settings,
                strategy=strategy,
                guards=guards,
                repo_factory=repo_factory,
                market_data=yahoo,
                engine_factory=engine_factory,
                calendar=calendar,
                interval=args.interval,
                refresh_seconds=float(args.web_refresh),
                kr_strategy=kr_strategy,
                kr_repo_factory=kr_repo_factory if kr_strategy is not None else None,
                kr_market_data=YahooKrMarketData(yahoo) if kr_strategy is not None else None,
            )
            if args.auto_start:
                import threading

                def _auto_start_runner() -> None:
                    try:
                        app.runner.start(settings.normalized_mode)
                        LOG.info("자동 시작 완료 (mode=%s)", settings.normalized_mode)
                    except Exception as exc:  # noqa: BLE001 - 웹 서버는 유지하고 화면에 원인 표시
                        LOG.exception("자동 시작 실패 (mode=%s): %s", settings.normalized_mode, exc)
                        app.runner.state.last_error = f"자동 시작 실패: {exc}"

                threading.Thread(target=_auto_start_runner, name="alpha-auto-start", daemon=True).start()
            serve(app, args.host, args.port)
            return 0

        if args.market == "kr":
            kr_engine = build_kr_engine(settings, kr_strategy, guards, kr_repo_factory(), settings.root)
            if args.reconcile:
                account = kr_engine.broker.account()
                kr_engine._reconcile(account, clock_today(kr_engine), kr_engine.clock.now(), force=True)
                print(json.dumps(kr_engine.repo.kv_get_json("kr_reconcile_state"), ensure_ascii=False, indent=2))
                return 0
            if args.loop:
                kr_engine.run_forever(interval_seconds=args.interval, max_cycles=args.cycles)
                return 0
            report = kr_engine.run_cycle()
            print(
                json.dumps(
                    {
                        "market": "KR",
                        "at": report.at.isoformat(),
                        "skipped": report.skipped,
                        "equity_krw": str(report.equity_usd),
                        "cash_krw": str(report.cash_usd),
                        "sells": [result.status for result in report.sells],
                        "buys": [result.status for result in report.buys],
                        "blocked": list(report.blocked),
                        "notes": list(report.notes),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        engine = build_engine(settings, strategy, guards, repo, settings.root)
        if args.reconcile:
            engine.bootstrap()
            state = repo.kv_get_json("reconcile_state")
            print(json.dumps(state, ensure_ascii=False, indent=2))
            return 0
        engine.bootstrap()
        if args.loop:
            engine.run_forever(interval_seconds=args.interval, max_cycles=args.cycles)
            return 0
        report = engine.run_cycle()
        print(
            json.dumps(
                {
                    "at": report.at.isoformat(),
                    "skipped": report.skipped,
                    "equity_usd": str(report.equity_usd),
                    "cash_usd": str(report.cash_usd),
                    "sells": [result.status for result in report.sells],
                    "buys": [result.status for result in report.buys],
                    "blocked": list(report.blocked),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    except LiveOrdersDisabled as exc:
        print(f"실주문 잠금: {exc}", file=sys.stderr)
        return 3
    except ConfigError as exc:
        print(f"설정 오류: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("중단되었습니다.")
        return 130
    finally:
        repo.close()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
