"""봇 내장 웹 대시보드 — 표준 라이브러리 `http.server` 만 쓴다.

`python -m alpha_shield --web` 로 뜨고, 기본은 127.0.0.1:8080 (로컬 전용).

- `GET  /`               : 한글 반응형 대시보드 (크고 선명한 글씨)
- `GET  /api/status`     : 요약·방어막·8종목 판정·보유 슬롯·주문/알림 로그
- `POST /api/control`    : 시작(dry-run/paper) · 정지 · 킬스위치 ON/OFF
- `POST /api/run-once`   : 사이클 1회 즉시 실행

안전 원칙은 CLI 와 같다. 실주문은 `LIVE_ORDERS=true` 환경변수와 `state/ARMED` 파일이
모두 있을 때만 열리고, 웹의 live 버튼도 그 두 조건이 충족될 때만 활성화된다.
웹은 ARMED 파일을 만들지 않는다.
"""

from __future__ import annotations

import json
import logging
import secrets
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import unquote, urlparse

from . import __version__
from .broker.dryrun import DryRunBroker
from .broker.paper import PaperBroker, PaperKrBroker, RepoPaperStore
from .calendar import KrSessionGuard, SessionGuard, StaticKrCalendar, StaticUsCalendar
from .clock import ET, KST, et_date, now_et, to_kst
from .config import ConfigError, GuardsConfig, KrStrategyConfig, Settings, StrategyConfig
from .engine.loop import DEFAULT_FAST_INTERVAL_SECONDS, resolve_loop_interval
from .indicators import (
    KR_AUCTION_WINDOW,
    atr_pct,
    live_closes,
    robust_intraday_high,
    session_vwap,
    sma,
    today_regular_bars,
    volume_metrics,
    wilder_rsi,
)
from .engine.manual_sync import (
    adopt_broker_positions,
    apply_manual_adjustments,
    describe_mismatches,
    detect_manual_changes,
    recent_order_symbols,
)
from .engine.reconcile import reconcile
from .guards.account import AccountRegulationGuard
from .guards.gap import GapGuardState, gap_state_from_dict, in_open_block_window
from .marketdata.macro import MacroCalendarError, load_macro_calendar
from .models import Bar, CycleReport, ExtendedQuote, Position, Quote
from .numeric import ZERO, dec, pct4
from .reporting.performance import (
    KV_CASH_ANCHOR,
    ensure_initial_deposit,
    reconcile_capital_basis,
    record_cashflow,
    reset_capital_basis,
    summarize as performance_summary,
    sync_equity,
)
from .safety import AccountKillSwitch, HaltSwitch, LiveOrdersDisabled, SafetyLock
from .state.repo import Repo
from .strategy.crash import market_crash_state
from .strategy.entry import SymbolInputs, breakout_window_open, entry_threshold_pct, evaluate_entry
from .strategy.exit import hold_days, stop_loss_pct, vix_take_profit_pct
from .strategy.slots import free_slots
from .webui import PAGE

LOG = logging.getLogger(__name__)

CRASH_INDEX_SYMBOL = "QQQ"

STATUS_REASONS = {
    "ok": "진입 조건 충족",
    "breakout": "거래량 돌파 충족",
    "breakout-below-vwap": "VWAP 하단 돌파 차단",
    "breakout-overextended": "당일 과열(+5% 초과) 돌파 차단",
    "breakout-window-closed": "돌파 진입 시한(14:00 ET) 경과",
    "volume-dump-block": "대량음봉 급락 차단",
    "no-dip": "눌림 부족",
    "rsi-too-high": "RSI(2) 높음",
    "chase-block": "추격 차단(눌림 있는데 RSI≥70)",
    "below-sma-floor": "SMA200×0.93 미달",
    "abnormal-crash": "비정상 급락(당일 매수 제외)",
    "rsi-unavailable": "RSI 결측",
    "sma200-unavailable": "SMA200 결측",
    "hod-unavailable": "장중고점 결측",
    "invalid-price": "가격 이상",
    "quote-missing": "시세 없음",
    "premarket-gap": "갭 급락 · 매수 금지",
    "quote-stale": "시세 지연",
    "quote-timestamp-missing": "시세 시각 없음",
    "daily-bars-stale": "일봉 지연",
    "no-data": "데이터 없음",
}

SESSION_LABELS = {
    "market-holiday": "휴장일",
    "before-open": "개장 전",
    "after-close": "장 마감",
    "opening-grace": "개장 유예 (매수 금지)",
    "closing-grace": "마감 유예 (청산만)",
    "": "정규장 · 매수 가능",
}

LIVE_LOCK_HINT = "LIVE_ORDERS=true 환경변수와 state/ARMED 파일이 모두 있어야 실주문이 열립니다."


def _s(value: object | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return str(value.quantize(Decimal("0.0001")).normalize())
    return str(value)


def _money(value: Decimal | None) -> str | None:
    return None if value is None else str(value.quantize(Decimal("0.01")))


def _num(value: Decimal | None, digits: int = 2) -> str | None:
    """화면 표시용 숫자 — 자릿수를 줄여 노안에도 읽히게 한다."""
    if value is None:
        return None
    quantum = Decimal(1).scaleb(-digits)
    return str(value.quantize(quantum))


def _iso_kst(value: object | None, fmt: str = "%m-%d %H:%M:%S") -> str | None:
    """kv 에 저장된 ISO 문자열을 KST 표기로 — 값이 깨져 있어도 500 대신 None."""
    if value is None or value == "":
        return None
    try:
        return _kst(datetime.fromisoformat(str(value)), fmt)
    except (TypeError, ValueError):
        return None


def _kst(value: datetime | None, fmt: str = "%m-%d %H:%M:%S") -> str | None:
    if value is None:
        return None
    try:
        return to_kst(value).strftime(fmt)
    except (ValueError, OverflowError):
        return None


def _et(value: datetime | None, fmt: str = "%m-%d %H:%M ET") -> str | None:
    if value is None:
        return None
    try:
        return value.astimezone(ET).strftime(fmt)
    except (ValueError, OverflowError):
        return None


# ====================================================================== 시세 스냅샷
@dataclass
class MarketSnapshot:
    """대시보드가 쓰는 시세 스냅샷. 한 스레드가 채우고 요청 스레드는 읽기만 한다."""

    started_at: datetime | None = None
    updated_at: datetime | None = None
    quotes: dict[str, Quote] = field(default_factory=dict)
    changes: dict[str, Decimal] = field(default_factory=dict)
    daily: dict[str, list[Bar]] = field(default_factory=dict)
    intraday: dict[str, list[Bar]] = field(default_factory=dict)
    nq_change_pct: Decimal | None = None
    nq_price: Decimal | None = None
    kospi_change_pct: Decimal | None = None
    kospi_price: Decimal | None = None
    vix: Decimal | None = None
    extended: dict[str, ExtendedQuote] = field(default_factory=dict)
    extended_errors: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    complete: bool = False
    fetching: bool = False

    def copy(self) -> "MarketSnapshot":
        return MarketSnapshot(
            started_at=self.started_at,
            updated_at=self.updated_at,
            quotes=dict(self.quotes),
            changes=dict(self.changes),
            daily={key: list(value) for key, value in self.daily.items()},
            intraday={key: list(value) for key, value in self.intraday.items()},
            nq_change_pct=self.nq_change_pct,
            nq_price=self.nq_price,
            kospi_change_pct=self.kospi_change_pct,
            kospi_price=self.kospi_price,
            vix=self.vix,
            extended=dict(self.extended),
            extended_errors=list(self.extended_errors),
            errors=list(self.errors),
            complete=self.complete,
            fetching=self.fetching,
        )


class SnapshotFeed:
    """백그라운드에서 시세·지표 원천을 모아 두는 공급자.

    Yahoo 호출은 1초 간격 스로틀이 있어 8종목을 한 번에 받으면 20~30초 걸린다.
    그래서 받는 즉시 하나씩 공개(publish)해 화면이 먼저 뜨도록 한다.
    """

    def __init__(
        self,
        market_data,
        symbols: Sequence[str],
        *,
        refresh_seconds: float = 60.0,
        clock=now_et,
        session_provider: Callable[[], object] | None = None,
    ) -> None:
        self.market_data = market_data
        self.symbols = tuple(dict.fromkeys(symbols))
        self.refresh_seconds = max(15.0, float(refresh_seconds))
        self.clock = clock
        self.session_provider = session_provider
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._snapshot = MarketSnapshot()
        self._bar_count = 260

    # -- 읽기 ---------------------------------------------------------
    def snapshot(self) -> MarketSnapshot:
        with self._lock:
            return self._snapshot.copy()

    # -- 쓰기 ---------------------------------------------------------
    def _publish(self, mutate: Callable[[MarketSnapshot], None]) -> None:
        with self._lock:
            mutate(self._snapshot)
            self._snapshot.updated_at = self.clock()

    def refresh_once(self) -> MarketSnapshot:
        self._publish(lambda snap: self._begin(snap))
        try:
            self._collect()
        except Exception as exc:  # noqa: BLE001 - 대시보드가 죽지 않게
            LOG.warning("시세 스냅샷 수집 실패: %s", exc)
            message = str(exc)
            self._publish(lambda snap: snap.errors.append(message))
        return self.snapshot()

    def _begin(self, snap: MarketSnapshot) -> None:
        snap.started_at = self.clock()
        snap.fetching = True
        snap.complete = False
        snap.errors = []

    def _collect(self) -> None:
        for symbol in self.symbols:
            self._fetch_quote(symbol)
        for symbol in self.symbols:
            self._fetch_daily(symbol)
        for symbol in self.symbols:
            self._fetch_intraday(symbol)
        self._fetch_extended()
        self._fetch_indices()

        def finish(snap: MarketSnapshot) -> None:
            snap.complete = True
            snap.fetching = False

        self._publish(finish)

    def _want_extended(self) -> bool:
        """프리·애프터 시세는 정규장 밖에서만 모은다(정규장 중 10회 추가 호출 낭비 방지)."""
        if self.session_provider is None:
            return True
        try:
            session = self.session_provider()
        except Exception:  # noqa: BLE001 - 세션 판정 실패는 수집 생략
            return False
        reason = getattr(session, "reason", "")
        return reason in ("before-open", "after-close")

    def _fetch_extended(self) -> None:
        """프리·애프터 시세는 정규장 밖에서만 새로 받는다.

        정규장 중에는 마지막으로 받은 값을 그대로 둔다 — 개장 직후 갭 가드가 그날
        프리마켓 갭을 그대로 볼 수 있어야 하기 때문이다(화면에는 표시하지 않는다).
        """
        if not self._want_extended():
            return
        getter = getattr(self.market_data, "extended_quotes", None)
        if getter is None:
            return
        try:
            quotes = dict(getter(self.symbols))
        except Exception as exc:  # noqa: BLE001 - 연장시간 시세는 보조 정보
            LOG.debug("프리/애프터 시세 실패: %s", exc)
            self._publish(lambda snap: snap.extended_errors.append(str(exc)))
            return

        def apply(snap: MarketSnapshot) -> None:
            snap.extended = quotes
            snap.extended_errors = []

        self._publish(apply)

    def _note_error(self, message: str) -> None:
        LOG.debug("스냅샷 경고: %s", message)
        self._publish(lambda snap: snap.errors.append(message))

    def _fetch_quote(self, symbol: str) -> None:
        try:
            quotes = self.market_data.quotes([symbol])
        except Exception as exc:  # noqa: BLE001
            self._note_error(f"{symbol}: 시세 실패 ({exc})")
            return
        quote = quotes.get(symbol) if isinstance(quotes, Mapping) else None
        if quote is None:
            self._note_error(f"{symbol}: 시세 없음")
            return

        def apply(snap: MarketSnapshot) -> None:
            snap.quotes[symbol] = quote
            change = self._change_pct(snap, symbol, quote.last_price)
            if change is not None:
                snap.changes[symbol] = change

        self._publish(apply)

    def _change_pct(self, snap: MarketSnapshot, symbol: str, last: Decimal) -> Decimal | None:
        """최근 거래일 등락률(%).

        일봉의 마지막 봉이 오늘(장중) 봉이면 그 전 봉 종가가 기준이고,
        장이 끝나 시세가 마지막 종가와 같을 때도 그 세션의 등락률을 보여 준다.
        """
        bars = snap.daily.get(symbol) or []
        if not bars:
            return None
        previous = bars[-1].close
        tolerance = max(Decimal("0.01"), last * Decimal("0.0002"))
        if len(bars) >= 2 and abs(bars[-1].close - last) <= tolerance:
            previous = bars[-2].close
        if previous <= ZERO:
            return None
        return pct4((last - previous) / previous * Decimal(100))

    def _fetch_daily(self, symbol: str) -> None:
        try:
            bars = list(self.market_data.daily_bars(symbol, count=self._bar_count))
        except Exception as exc:  # noqa: BLE001
            self._note_error(f"{symbol}: 일봉 실패 ({exc})")
            return
        def apply(snap: MarketSnapshot) -> None:
            snap.daily[symbol] = bars
            quote = snap.quotes.get(symbol)
            if quote is not None:
                change = self._change_pct(snap, symbol, quote.last_price)
                if change is not None:
                    snap.changes[symbol] = change

        self._publish(apply)

    def _fetch_intraday(self, symbol: str) -> None:
        try:
            bars = list(self.market_data.intraday_bars(symbol, minutes=390))
        except Exception as exc:  # noqa: BLE001
            self._note_error(f"{symbol}: 1분봉 실패 ({exc})")
            return
        self._publish(lambda snap: snap.intraday.__setitem__(symbol, bars))

    def _fetch_indices(self) -> None:
        nq = None
        try:
            nq = self.market_data.futures_change_pct("NQ=F")
        except Exception as exc:  # noqa: BLE001
            self._note_error(f"NQ: {exc}")
        nq_px = None
        try:
            nq_px = self.market_data.last_price("NQ=F")
        except Exception:  # noqa: BLE001
            pass
        ks_chg = None
        try:
            ks_chg = self.market_data.futures_change_pct("^KS11")
        except Exception:  # noqa: BLE001
            pass
        ks_px = None
        try:
            ks_px = self.market_data.last_price("^KS11")
        except Exception:  # noqa: BLE001
            pass
        if ks_chg is None:
            with self._lock:
                vals = [v for v in self._snapshot.changes.values() if v is not None]
            if vals:
                ks_chg = pct4(sum(vals, ZERO) / Decimal(len(vals)))
        vix = None
        try:
            vix = self.market_data.last_price("^VIX")
        except Exception as exc:  # noqa: BLE001
            self._note_error(f"VIX: {exc}")

        def apply_idx(snap: MarketSnapshot) -> None:
            snap.nq_change_pct = nq
            snap.nq_price = nq_px
            snap.kospi_change_pct = ks_chg
            snap.kospi_price = ks_px
            snap.vix = vix

        self._publish(apply_idx)

    # -- 생명주기 ------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="snapshot-feed", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.refresh_once()
            except Exception as exc:  # noqa: BLE001
                LOG.warning("스냅샷 루프 예외: %s", exc)
            if self._stop.wait(self.refresh_seconds):
                break

    def stop(self) -> None:
        self._stop.set()


# ====================================================================== 실행 루프
@dataclass
class RunnerState:
    state: str = "stopped"  # stopped | running | stopping
    mode: str | None = None
    started_at: datetime | None = None
    stopped_at: datetime | None = None
    cycles: int = 0
    last_cycle_at: datetime | None = None
    last_error: str | None = None
    last_summary: Mapping[str, Any] = field(default_factory=dict)
    active_interval_seconds: int | None = None

    def as_dict(self, interval: int, fast_interval: int = DEFAULT_FAST_INTERVAL_SECONDS) -> dict[str, Any]:
        return {
            "state": self.state,
            "mode": self.mode,
            "interval_seconds": interval,
            "fast_interval_seconds": fast_interval,
            "active_interval_seconds": self.active_interval_seconds or interval,
            "cycles": self.cycles,
            "started_at": _kst(self.started_at),
            "stopped_at": _kst(self.stopped_at),
            "last_cycle_at": _kst(self.last_cycle_at),
            "last_error": self.last_error,
            "last_summary": dict(self.last_summary),
        }


class Runner:
    """엔진을 만들어 백그라운드 스레드에서 사이클을 돌린다 (웹 버튼이 제어)."""

    def __init__(
        self,
        engine_factory: Callable[[str], Any],
        *,
        interval: int = 300,
        fast_interval: int = DEFAULT_FAST_INTERVAL_SECONDS,
        clock=now_et,
    ) -> None:
        self.engine_factory = engine_factory
        self.interval = max(1, int(interval))
        self.fast_interval = max(1, int(fast_interval))
        self.clock = clock
        self.state = RunnerState()
        self._engines: dict[str, Any] = {}
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._wakeup = threading.Event()
        self._cycle_lock = threading.Lock()
        self._lock = threading.Lock()

    # -- 엔진 ---------------------------------------------------------
    def engine(self, mode: str):
        if mode not in self._engines:
            engine = self.engine_factory(mode)
            engine.bootstrap()
            self._engines[mode] = engine
        return self._engines[mode]

    def broker(self, mode: str | None = None):
        mode = mode or self.state.mode
        engine = self._engines.get(mode) if mode else None
        return getattr(engine, "broker", None) if engine is not None else None

    # -- 사이클 -------------------------------------------------------
    def run_cycle(self, mode: str) -> Mapping[str, Any]:
        with self._cycle_lock:
            engine = self.engine(mode)
            report: CycleReport = engine.run_cycle()
            summary = summarize_report(report)
            self.state.mode = mode
            self.state.cycles += 1
            self.state.last_cycle_at = report.at
            self.state.last_summary = summary
            self.state.last_error = None
            return summary

    def start(self, mode: str) -> None:
        with self._lock:
            if self.state.state == "running":
                raise RuntimeError("이미 실행 중입니다")
            engine = self.engine(mode)  # 실패하면 여기서 예외 (live 잠금 포함)
            self._stop.clear()
            self._wakeup.clear()
            self.state.state = "running"
            self.state.mode = mode
            self.state.started_at = self.clock()
            self.state.stopped_at = None
            self.state.last_error = None
            self._thread = threading.Thread(target=self._loop, args=(engine, mode), name="alpha-shield-web", daemon=True)
            self._thread.start()

    def _loop(self, engine, mode: str) -> None:
        fast_active = False
        while not self._stop.is_set():
            summary: Mapping[str, Any] | None = None
            try:
                summary = self.run_cycle(mode)
            except LiveOrdersDisabled as exc:
                self.state.last_error = f"실주문 잠금: {exc}"
                break
            except Exception as exc:  # noqa: BLE001 - 한 사이클 실패가 루프를 죽이지 않게
                LOG.exception("사이클 실패")
                self.state.last_error = str(exc)
                self.state.cycles += 1
                self.state.last_cycle_at = self.clock()
            skipped = summary.get("skipped") if isinstance(summary, Mapping) else None
            wait_seconds = resolve_loop_interval(
                engine,
                self.interval,
                self.fast_interval,
                skipped=skipped,
            )
            self.state.active_interval_seconds = wait_seconds
            now_fast = wait_seconds < self.interval
            if now_fast != fast_active:
                fast_active = now_fast
                LOG.info(
                    "웹 루프 감시 주기 전환: %s (%ss)",
                    "초고속 방어(보유 중)" if fast_active else "일반 스캔",
                    wait_seconds,
                )
            self._wakeup.clear()
            self._wakeup.wait(wait_seconds)
            if self._stop.is_set():
                break
        with self._lock:
            self.state.state = "stopped"
            self.state.stopped_at = self.clock()

    def stop(self, timeout: float = 5.0) -> bool:
        thread = self._thread
        self._stop.set()
        self._wakeup.set()
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
            if thread.is_alive():
                self.state.state = "stopping"
                return False
        self.state.state = "stopped"
        self.state.stopped_at = self.clock()
        return True

    @property
    def running(self) -> bool:
        return self.state.state == "running"

    def set_intervals(
        self,
        *,
        interval: int | None = None,
        fast_interval: int | None = None,
    ) -> tuple[int, int]:
        with self._lock:
            if interval is not None:
                self.interval = max(1, min(3600, int(interval)))
            if fast_interval is not None:
                self.fast_interval = max(1, min(300, int(fast_interval)))
            self.state.active_interval_seconds = self.interval
        self._wakeup.set()
        return self.interval, self.fast_interval


def summarize_report(report: CycleReport) -> dict[str, Any]:
    def order(result) -> dict[str, Any]:
        return {
            "client_order_id": result.client_order_id,
            "status": result.status,
            "filled_qty": _s(result.filled_qty) or "0",
            "avg_price": _s(result.avg_price),
            "error": result.error_code,
        }

    return {
        "at": report.at.isoformat(),
        "at_kst": _kst(report.at),
        "skipped": report.skipped,
        "equity_usd": _money(report.equity_usd),
        "cash_usd": _money(report.cash_usd),
        "orders": len(report.orders),
        "sells": [order(item) for item in report.sells],
        "buys": [order(item) for item in report.buys],
        "blocked": list(report.blocked)[:40],
    }


# ====================================================================== 웹 앱
class WebApp:
    def __init__(
        self,
        *,
        settings: Settings,
        strategy: StrategyConfig,
        guards: GuardsConfig,
        repo_factory: Callable[[], Repo],
        market_data,
        engine_factory: Callable[[str], Any],
        calendar=None,
        clock=now_et,
        interval: int = 300,
        refresh_seconds: float = 60.0,
        token: str | None = None,
        kr_strategy: KrStrategyConfig | None = None,
        kr_repo_factory: Callable[[], Repo] | None = None,
        kr_market_data=None,
        kr_calendar=None,
    ) -> None:
        self.settings = settings
        self.strategy = strategy
        self.guards = guards
        self.repo_factory = repo_factory
        self.market_data = market_data
        self.clock = clock
        self.token = token or secrets.token_urlsafe(24)
        self.calendar = calendar or StaticUsCalendar(settings.root / "config")
        self.session_guard = SessionGuard(self.calendar, guards)
        self.lock = SafetyLock(settings.live_orders_env, settings.armed_file)
        self.halt = HaltSwitch(settings.halt_file)
        self.runner = Runner(engine_factory, interval=interval, clock=clock)
        try:
            saved_iv = self._load_saved_intervals()
            if saved_iv:
                self.runner.set_intervals(
                    interval=saved_iv.get("interval"),
                    fast_interval=saved_iv.get("fast_interval"),
                )
        except Exception:  # noqa: BLE001
            pass
        self._macro, self._macro_error = self._load_macro()
        symbols = list(strategy.universe.symbols)
        self.feed = SnapshotFeed(
            market_data,
            symbols,
            refresh_seconds=refresh_seconds,
            clock=clock,
            session_provider=lambda: self.session_guard.evaluate(self.clock()),
        )
        # ---- 코스피(원화) — 별도 원장·캘린더·시세 공급
        self.kr_strategy = kr_strategy
        self.kr_repo_factory = kr_repo_factory
        self.kr_calendar = kr_calendar or (
            StaticKrCalendar(settings.root / "config" / "kr_market_calendar_2026.json") if kr_strategy else None
        )
        self.kr_session_guard = (
            KrSessionGuard(self.kr_calendar, kr_strategy.session) if kr_strategy and self.kr_calendar else None
        )
        kr_data = kr_market_data if kr_market_data is not None else market_data
        self.kr_feed = (
            SnapshotFeed(kr_data, list(kr_strategy.universe.symbols), refresh_seconds=refresh_seconds, clock=clock)
            if kr_strategy is not None
            else None
        )
        self.started_at = clock()

    # ---------------------------------------------------------------- 준비
    def _load_macro(self):
        path = Path(self.guards.macro.calendar_file)
        if not path.is_absolute():
            path = self.settings.root / path
        try:
            return load_macro_calendar(path, self.guards.macro.drawdown_boost_pct), None
        except (MacroCalendarError, OSError) as exc:
            return None, str(exc)

    def start_feed(self) -> None:
        self.feed.start()
        if self.kr_feed is not None:
            self.kr_feed.start()

    def stop_feed(self) -> None:
        self.feed.stop()
        if self.kr_feed is not None:
            self.kr_feed.stop()

    def prime(self) -> None:
        """테스트·즉시 확인용: 시세 스냅샷을 한 번 동기적으로 채운다."""
        self.feed.refresh_once()
        if self.kr_feed is not None:
            self.kr_feed.refresh_once()

    # ---------------------------------------------------------------- 상태
    @property
    def base_mode(self) -> str:
        return self.settings.normalized_mode

    def active_mode(self) -> str:
        return self.runner.state.mode or self.base_mode

    def live_block_reason(self) -> str | None:
        if not self.settings.live_orders_env:
            return "LIVE_ORDERS=true 가 아닙니다"
        if not self.lock.armed:
            return f"{self.settings.armed_file} 파일이 없습니다"
        if not self.settings.toss_client_id or not self.settings.toss_client_secret:
            return "TOSS_CLIENT_ID / TOSS_CLIENT_SECRET 이 없습니다"
        return None

    def status(self) -> dict[str, Any]:
        now = self.clock()
        today = et_date(now)
        snapshot = self.feed.snapshot()
        repo = self.repo_factory()
        try:
            mode = self.active_mode()
            account = self._account_view(repo, snapshot, mode)
            fallback_cash = ZERO if mode == "live" else self.settings.paper_starting_cash
            equity = dec(account["equity_usd"]) if account.get("equity_usd") is not None else fallback_cash
            cash = dec(account["cash_usd"]) if account.get("cash_usd") is not None else fallback_cash
            capital = self.strategy.capital
            buffer = capital.cash_buffer(equity)
            spendable = max(cash - buffer, ZERO)
            positions = repo.positions()
            sizing = capital.sizing(equity)
            day = repo.day_state(today)
            equity_open = repo.effective_day_open(today, day.equity_open) if day is not None else None
            pnl_usd = (equity - equity_open) if equity_open is not None else ZERO
            pnl_pct = (pnl_usd / equity_open * Decimal(100)) if equity_open and equity_open > ZERO else ZERO
            unrealized = sum(
                (
                    position.qty * (self._last_price(snapshot, position.symbol) or position.avg_price)
                    - position.cost_basis
                    for position in positions
                ),
                ZERO,
            )
            session = self.session_guard.evaluate(now)
            guards_view = self._guards_view(snapshot, session, today, repo, equity)
            gap_state = self._gap_state(repo, snapshot, session, today)
            gap_cfg = self.guards.extended
            gap_effective = bool(
                gap_state is not None
                and gap_state.trade_date == today
                and (
                    not session.is_open
                    or (
                        session.window is not None
                        and in_open_block_window(
                            now, session.window.regular_start, gap_cfg.block_minutes_after_open
                        )
                    )
                )
            )
            universe = self._universe_view(
                snapshot,
                now,
                positions,
                today,
                gap_state=gap_state,
                gap_effective=gap_effective,
                ext_visible=(
                    not session.is_open or getattr(session, "extended", "") in ("pre", "post", "overnight")
                ),
            )
            kill_view = self._kill_switch_view(repo)
            return {
                "ok": True,
                "version": __version__,
                "generated_at": now.isoformat(),
                "clock": {
                    "kst": _kst(now, "%Y-%m-%d %H:%M:%S KST"),
                    "et": _et(now, "%Y-%m-%d %H:%M ET"),
                    "et_short": _et(now, "%H:%M ET"),
                },
                "mode": mode,
                "base_mode": self.base_mode,
                "runner": self.runner.state.as_dict(self.runner.interval, self.runner.fast_interval),
                "account": account,
                "today": {
                    "trade_date": today.isoformat(),
                    "equity_open": _money(equity_open),
                    "pnl_usd": _money(pnl_usd),
                    "pnl_pct": _s(pct4(pnl_pct)),
                    "realized_pnl": _money(day.realized_pnl) if day is not None else "0.00",
                    "unrealized_pnl": _money(unrealized),
                    "buys_halted_reason": None if day is None else day.buys_halted_reason,
                },
                "slots": {
                    "total": capital.slots,
                    "used": len(positions),
                    "free": free_slots(capital.slots, positions),
                    "tier": {"entry_usd": _money(sizing.entry_usd), "cap_usd": _money(sizing.symbol_cap_usd)},
                    "sizing": {
                        "mode": sizing.mode,
                        "buffer_usd": _money(sizing.buffer_usd),
                        "usable_usd": _money(sizing.usable_usd),
                        "slot_cap_usd": _money(sizing.slot_cap_usd),
                        "entry_usd": _money(sizing.entry_usd),
                        "add_usd": _money(sizing.add_usd),
                        "breakout_entry_usd": _money(sizing.breakout_entry_usd),
                        "symbol_cap_usd": _money(sizing.symbol_cap_usd),
                        "formula": "버퍼 max(총자산 15%, $55) → 운용가능 ÷ 2슬롯 → 눌림 50%+50% / 돌파 80%(물타기 없음 · 손절 -3%)",
                    },
                },
                "safety": self._safety_view(repo),
                "kill_switch": kill_view,
                "buy_halt": self._buy_halt_view(kill_view),
                "account_rules": self._account_rules_view(repo, today, equity),
                "session": self._session_view(session, now),
                "extended": self._extended_view(snapshot, session, gap_state, now),
                "guards": guards_view,
                "universe": universe,
                "universe_note": self._universe_note(snapshot, now),
                "positions": [self._position_view(position, snapshot, today, repo) for position in positions],
                "orders": self._orders_view(repo),
                "alerts": self._alerts_view(),
                "kr": self.kr_status() if self.kr_enabled() else {"ok": False, "enabled": False},
            }
        finally:
            repo.close()

    def _account_view(self, repo: Repo, snapshot: MarketSnapshot, mode: str) -> dict[str, Any]:
        prices = {symbol: quote.last_price for symbol, quote in snapshot.quotes.items()}
        if mode == "paper":
            broker = PaperBroker(
                self.settings.paper_starting_cash,
                slippage_bps=self.strategy.paper.slippage_bps,
                commission_bps=self.strategy.paper.commission_bps,
            )
            stored = repo.kv_get_json("paper_state")
            if isinstance(stored, dict):
                try:
                    broker.restore(stored)
                except (TypeError, ValueError, KeyError):
                    LOG.warning("paper_state 스냅샷을 복원하지 못했습니다")
            broker.update_prices(prices)
            try:
                account = broker.account()
            except Exception as exc:  # noqa: BLE001
                return {"equity_usd": None, "cash_usd": None, "positions_value": None, "buffer_usd": None,
                        "spendable_usd": None, "source": "paper", "error": str(exc)}
            return self._account_payload(account, "paper")
        if mode == "live":
            broker = self.runner.broker("live")
            if broker is None:
                last = repo.last_equity_point()
                if last is not None:
                    positions = repo.positions()
                    positions_value = sum(
                        (pos.qty * (prices.get(pos.symbol) or pos.avg_price) for pos in positions),
                        ZERO,
                    )
                    cash = last.cash_usd
                    equity = (cash + positions_value) if positions else last.equity_usd
                    buffer = self.strategy.capital.cash_buffer(equity)
                    spendable = max(cash - buffer, ZERO)
                    return {
                        "equity_usd": _money(equity),
                        "cash_usd": _money(cash),
                        "positions_value": _money(positions_value),
                        "buffer_usd": _money(buffer),
                        "spendable_usd": _money(spendable),
                        "source": "live-readonly",
                        "readonly": True,
                        "as_of": _kst(last.at),
                        "note": "외부 live 루프 원장(읽기 전용) 기준",
                    }
                return {"equity_usd": None, "cash_usd": None, "positions_value": None, "buffer_usd": None,
                        "spendable_usd": None, "source": "live",
                        "note": "실계좌 잔고는 봇이 live 로 실행 중일 때만 표시됩니다"}
            try:
                account = broker.account()
            except Exception as exc:  # noqa: BLE001
                return {"equity_usd": None, "cash_usd": None, "positions_value": None, "buffer_usd": None,
                        "spendable_usd": None, "source": "live", "error": str(exc)}
            self._sync_live_broker_positions(repo, account, snapshot, prices)
            return self._account_payload(account, "live")
        # dry-run: 시작 자금 + 사용자가 입금 컨펌한 금액(최초 잔고 기록은 이미 시작 자금이므로 제외)
        user_flows = sum(
            (flow.signed_usd for flow in repo.cashflows(currency="USD") if flow.source != "initial"), ZERO
        )
        starting = self.settings.paper_starting_cash + user_flows
        if starting < ZERO:
            starting = ZERO
        broker = DryRunBroker(starting, clock=self.clock)
        account = broker.account()
        return self._account_payload(account, "dry-run")

    def _sync_live_broker_positions(
        self, repo: Repo, account, snapshot: MarketSnapshot, prices: Mapping[str, Decimal]
    ) -> None:
        """장 외 시간이나 대시보드 단독 조회 시에도 타 기기(스마트폰↔PC) 보유·수동 매도를 즉시 동기화한다."""
        try:
            now = self.clock()
            today = et_date(now)
            tol = self.guards.risk.reconcile_qty_tolerance
            local = repo.positions()
            pending_local = {order.symbol.upper() for order in repo.pending_orders()}
            recent = recent_order_symbols(repo, now)
            skip = pending_local | recent

            changed = False
            if local:
                changes = [
                    item
                    for item in detect_manual_changes(local, account.positions, tol)
                    if item.symbol.upper() not in skip
                ]
                if changes:
                    apply_manual_adjustments(
                        repo, changes, now=now, today=today, mode="live", prices=prices
                    )
                    changed = True

            vix = snapshot.vix
            tp_pct = vix_take_profit_pct(vix, self.strategy.exit)
            adopted = adopt_broker_positions(
                repo,
                account.positions,
                universe_symbols=self.strategy.universe.symbols,
                max_slots=self.strategy.capital.slots,
                tp_target_pct=tp_pct,
                entry_vix=vix,
                now=now,
                today=today,
                mode="live",
                tolerance=tol,
                skip_symbols=skip,
            )
            if adopted:
                changed = True

            if changed:
                repo.kv_set_json(
                    KV_CASH_ANCHOR,
                    {"at": now.isoformat(), "cash_usd": str(account.cash_usd), "equity_usd": str(account.equity_usd)},
                )
            rec = reconcile(repo.positions(), account.positions, tol)
            if rec.ok:
                state = repo.kv_get_json("reconcile_state")
                if isinstance(state, dict) and not state.get("ok", True):
                    repo.kv_set_json(
                        "reconcile_state",
                        {"date": today.isoformat(), "ok": True, "mismatches": [], "at": now.isoformat()},
                    )
            else:
                remaining = describe_mismatches(repo.positions(), account.positions) or list(rec.mismatches)
                repo.kv_set_json(
                    "reconcile_state",
                    {"date": today.isoformat(), "ok": False, "mismatches": remaining, "at": now.isoformat()},
                )
        except Exception as exc:  # noqa: BLE001 - 대시보드 조회를 막지 않는다
            LOG.warning("실계좌 포지션 자동 동기화 실패: %s", exc)

    def _account_payload(self, account, source: str) -> dict[str, Any]:
        equity = account.equity_usd
        cash = account.cash_usd
        buffer = self.strategy.capital.cash_buffer(equity)
        spendable = max(cash - buffer, ZERO)
        return {
            "equity_usd": _money(equity),
            "cash_usd": _money(cash),
            "positions_value": _money(account.exposure()),
            "buffer_usd": _money(buffer),
            "spendable_usd": _money(spendable),
            "source": source,
            "as_of": _kst(account.as_of) if account.as_of is not None else None,
        }

    def _safety_view(self, repo: Repo) -> dict[str, Any]:
        lock = self.lock.describe()
        state = repo.kv_get_json("reconcile_state")
        reconcile = state if isinstance(state, dict) else {}
        return {
            "halted": self.halt.halted,
            "halt_reason": self.halt.reason() if self.halt.halted else "",
            "live_orders_env": lock["live_orders_env"],
            "armed": lock["armed_file"],
            "live_allowed": lock["live_allowed"],
            "live_block_reason": self.live_block_reason() or "",
            "reconcile": {
                "date": reconcile.get("date"),
                "ok": reconcile.get("ok", None),
                "mismatches": list(reconcile.get("mismatches") or [])[:6],
            },
            "account_kill_switch": self._kill_switch_view(repo),
        }

    def _kill_switch_view(self, repo: Repo) -> dict[str, Any]:
        view = AccountKillSwitch(repo, self.guards.kill_switch).describe()
        return {
            "active": view["active"],
            "reason": view["reason"],
            "at": _iso_kst(view.get("at")),
            "detail": view["detail"],
            "api_error_streak": view["api_error_streak"],
            "api_error_window_seconds": view.get("api_error_window_seconds"),
            "api_last_error_at": _iso_kst(view.get("api_last_error_at")),
            "api_last_success_at": _iso_kst(view.get("api_last_success_at")),
            "auto_recovery_minutes": view.get("auto_recovery_minutes"),
            "last_recovery": view.get("last_recovery"),
            "peak_equity": _money(dec(view["peak_equity"])) if view.get("peak_equity") else None,
            "mdd_pct": _num(dec(view["mdd_pct"]), 2) if view.get("mdd_pct") else None,
        }

    def _buy_halt_view(self, kill_view: Mapping[str, Any]) -> dict[str, Any]:
        """이번 사이클 매수 정지 배너 — Kill Switch·수동 정지를 시그널 보드 상단에 명시한다."""
        if kill_view.get("active"):
            reason = str(kill_view.get("reason") or "unknown")
            return {
                "halted": True,
                "kind": "kill-switch",
                "reason": reason,
                "label": f"이번 사이클 매수 정지 중 (Kill Switch: {reason})",
                "since": kill_view.get("at"),
                "detail": kill_view.get("detail") or {},
            }
        if self.halt.halted:
            reason = self.halt.reason()
            return {
                "halted": True,
                "kind": "halt",
                "reason": reason,
                "label": f"이번 사이클 매수 정지 중 (수동 정지: {reason})",
                "since": None,
                "detail": {},
            }
        return {"halted": False, "kind": None, "reason": None, "label": "", "since": None, "detail": {}}

    def _account_rules_view(self, repo: Repo, today: date, equity: Decimal) -> dict[str, Any]:
        guard = AccountRegulationGuard(repo, self.guards.account, self.calendar)
        info = guard.describe(today, equity)
        pdt_block = bool(info["pdt_applies"]) and int(info["day_trades"]) >= int(info["day_trade_limit"])
        status = "block" if pdt_block else ("armed" if info["settlement"] == "cash" else "pass")
        if info["settlement"] == "cash":
            detail = f"현금 계좌 · 미결제 매도대금 ${info['unsettled_usd']} 는 T+1 까지 재매수 금지(GFV 방지)"
        else:
            detail = (
                f"마진 계좌 · 5영업일 내 데이트레이드 {info['day_trades']}/{info['day_trade_limit']}"
                + (" (자산 $25,000 미만 PDT 적용)" if info["pdt_applies"] else " (PDT 미적용)")
            )
        return {
            "status": status,
            "settlement": info["settlement"],
            "unsettled_usd": _money(dec(info["unsettled_usd"])),
            "unsettled_symbols": info["unsettled_symbols"],
            "day_trades": info["day_trades"],
            "day_trade_limit": info["day_trade_limit"],
            "pdt_applies": info["pdt_applies"],
            "label": ("PDT 한도 도달" if pdt_block else ("GFV 방지" if info["settlement"] == "cash" else "PDT 감시")),
            "detail": detail,
        }

    def _session_view(self, session, now: datetime) -> dict[str, Any]:
        window = session.window
        label = SESSION_LABELS.get(session.reason, session.reason or "정규장")
        return {
            "label": label,
            "is_open": session.is_open,
            "entry_allowed": session.entry_allowed,
            "fractional_sell_allowed": session.fractional_sell_allowed,
            "reason": session.reason,
            "trading_date": window.trading_date.isoformat() if window is not None else None,
            "open_et": window.regular_start.strftime("%H:%M") if window is not None else "09:30",
            "close_et": window.regular_end.strftime("%H:%M") if window is not None else "16:00",
            "early_close": bool(window.early_close) if window is not None else False,
            "source": window.source if window is not None else "static",
            "now_et": _et(now, "%H:%M"),
            "minutes_to_close": window.minutes_to_close(now) if window is not None and session.is_open else None,
        }

    # ---------------------------------------------------- 프리·애프터 갭
    def _gap_state(self, repo: Repo | None, snapshot: MarketSnapshot, session, today: date):
        """봇이 남긴 갭 측정이 우선, 없으면 지금 스냅샷의 프리/애프터 시세로 직접 판단."""
        cfg = self.guards.extended
        if not cfg.enabled:
            return None
        if repo is not None:
            try:
                stored = gap_state_from_dict(repo.kv_get_json("premarket_gap"))
            except Exception:  # noqa: BLE001
                stored = None
            if stored is not None and stored.trade_date == today:
                return stored
        quotes = snapshot.extended or {}
        if not quotes:
            return None
        index_quote = quotes.get(cfg.index_symbol.upper())
        index_gap = None if index_quote is None else index_quote.change_pct
        gaps = {symbol: quote.change_pct for symbol, quote in quotes.items()}
        index_blocked = index_gap is not None and index_gap <= -cfg.index_gap_block_pct
        blocked = tuple(
            sorted(sym for sym, gap in gaps.items() if gap is not None and gap <= -cfg.symbol_gap_block_pct)
        )
        extended_session = ""
        for quote in quotes.values():
            if quote.session:
                extended_session = quote.session
                break
        return GapGuardState(
            trade_date=today,
            measured_at=snapshot.updated_at,
            index_symbol=cfg.index_symbol.upper(),
            index_gap_pct=index_gap,
            index_blocked=index_blocked,
            symbol_gaps=gaps,
            blocked_symbols=blocked,
            session=extended_session or "pre",
        )

    def _extended_view(
        self, snapshot: MarketSnapshot, session, gap_state, now: datetime
    ) -> dict[str, Any]:
        """보드 상단 요약 — 지금이 프리/애프터인지, QQQ 갭, 갭 급락 종목·가드 상태."""
        cfg = self.guards.extended
        quotes = snapshot.extended or {}
        session_name = getattr(session, "extended", "") or ""
        if not session_name:
            for quote in quotes.values():
                if quote.session:
                    session_name = quote.session
                    break
        labels = {
            "pre": "프리마켓",
            "regular": "정규장",
            "post": "애프터마켓",
            "overnight": "야간(23/5)",
        }
        changed = [quote.change_pct for quote in quotes.values() if quote.change_pct is not None]
        in_window = bool(
            session.is_open
            and session.window is not None
            and in_open_block_window(now, session.window.regular_start, cfg.block_minutes_after_open)
        )
        index_quote = quotes.get(cfg.index_symbol.upper())
        index_gap = None if index_quote is None else index_quote.change_pct
        if index_gap is None and gap_state is not None:
            index_gap = gap_state.index_gap_pct
        return {
            "enabled": cfg.enabled,
            "session": session_name,
            "label": labels.get(session_name, ""),
            "as_of": _kst(snapshot.updated_at, "%m-%d %H:%M:%S") if snapshot.updated_at else None,
            "index_symbol": cfg.index_symbol.upper(),
            "index_price": _money(None if index_quote is None else index_quote.price),
            "index_gap_pct": _num(index_gap, 2),
            "count": len(changed),
            "up": sum(1 for value in changed if value > ZERO),
            "down": sum(1 for value in changed if value < ZERO),
            "symbol_gap_block_pct": _s(cfg.symbol_gap_block_pct),
            "index_gap_block_pct": _s(cfg.index_gap_block_pct),
            "block_minutes_after_open": cfg.block_minutes_after_open,
            "blocked": list([] if gap_state is None else gap_state.blocked_symbols),
            "index_blocked": bool(gap_state is not None and gap_state.index_blocked),
            "guard_active": bool(gap_state is not None and gap_state.active and in_window),
            "guard_window": in_window,
            "errors": list(snapshot.extended_errors),
        }

    def _crash_guard_view(self, snapshot: MarketSnapshot) -> dict[str, Any]:
        """급락 3중 신호 상태 — QQQ 당일 등락률·VIX 로 매수 차단/손절 축소 여부를 보여준다."""
        cfg = self.strategy.exit
        index_change = snapshot.changes.get(CRASH_INDEX_SYMBOL)
        state = market_crash_state(
            index_change,
            snapshot.vix,
            index_symbol=CRASH_INDEX_SYMBOL,
            index_limit_pct=cfg.market_crash_index_pct,
            vix_limit=cfg.market_crash_vix,
        )
        return {
            "active": state.active,
            "index_symbol": state.index_symbol,
            "index_change_pct": _num(index_change, 2),
            "index_limit_pct": _s(cfg.market_crash_index_pct),
            "vix": _num(snapshot.vix, 2),
            "vix_limit": _s(cfg.market_crash_vix),
            "tight_stop_pct": _s(cfg.market_crash_stop_pct),
            "reasons": list(state.reasons),
            "label": (
                f"시장 급락 — 매수 정지 · 보유 손절 -{cfg.market_crash_stop_pct}%"
                if state.active
                else "정상 (지수·VIX 급락 없음)"
            ),
        }

    def _guards_view(
        self,
        snapshot: MarketSnapshot,
        session,
        today: date,
        repo: Repo | None = None,
        equity: Decimal | None = None,
    ) -> dict[str, Any]:
        market_cfg = self.guards.market
        nq = snapshot.nq_change_pct
        vix = snapshot.vix
        if nq is None and vix is None:
            market_status = "unknown"
        elif nq is None or vix is None:
            market_status = "unknown" if market_cfg.fail_closed else "pass"
        elif nq <= -market_cfg.nq_block_pct:
            market_status = "block"
        elif vix >= market_cfg.vix_block:
            market_status = "block"
        else:
            market_status = "pass"
        blocked = list((self.runner.state.last_summary or {}).get("blocked") or [])

        def symbols_with(*needles: str) -> list[str]:
            out: set[str] = set()
            for item in blocked:
                symbol, _, reason = str(item).partition(":")
                if symbol and reason and any(needle in reason for needle in needles):
                    out.add(symbol)
            return sorted(out)[:6]

        macro_today = self._macro.events_on(today) if self._macro is not None else ()
        macro_next = self._next_macro(today)
        macro_status = "unknown" if self._macro is None and self.guards.macro.fail_closed else ("boost" if macro_today else "pass")
        data_view = self._data_guard_view(snapshot, today, session)
        session_label = SESSION_LABELS.get(session.reason, session.reason or "정규장")
        return {
            "market": {
                "status": market_status,
                "nq_symbol": market_cfg.nq_symbol,
                "nq_price": _num(snapshot.nq_price, 2),
                "nq_change_pct": _s(nq),
                "nq_block_pct": _s(market_cfg.nq_block_pct),
                "kospi_price": _num(snapshot.kospi_price, 2),
                "kospi_change_pct": _s(snapshot.kospi_change_pct),
                "vix": _s(vix),
                "vix_block": _s(market_cfg.vix_block),
                "detail": "확인 불가 → 매수 차단(fail-closed)" if market_status == "unknown" else "NQ 선물·VIX 실시간 확인",
            },
            "session": {
                "status": "pass" if session.entry_allowed else "block",
                "label": session_label,
                "detail": self._session_detail(session),
            },
            "events": {
                "status": "block" if symbols_with("earnings") else "armed",
                "blocked": symbols_with("earnings"),
                "detail": f"실적 D-{self.guards.events.earnings_block_before_days}~당일 차단 · Nasdaq 캘린더 · 확인 불가 시 fail-closed",
            },
            "filings": {
                "status": "block" if symbols_with("8-k", "filing", "sec-") else "armed",
                "blocked": symbols_with("8-k", "filing", "sec-"),
                "detail": f"SEC 8-K 구조적 악재 키워드 {len(self.guards.filings.block_keywords)}개 · 최근 {self.guards.filings.lookback_days}일",
            },
            "news": {
                "status": "unknown" if not self.guards.news.enabled else ("block" if symbols_with("news") else "armed"),
                "enabled": self.guards.news.enabled,
                "blocked": symbols_with("news"),
                "detail": ("가드 꺼짐" if not self.guards.news.enabled
                           else f"Yahoo 헤드라인 BLOCK 키워드 {len(self.guards.news.block_keywords)}개"),
            },
            "crash": self._crash_guard_view(snapshot),
            "premarket_gap": self._gap_guard_view(snapshot, session, today, repo),
            "macro": {
                "status": macro_status,
                "today_events": list(macro_today),
                "drawdown_boost_pct": _s(self.guards.macro.drawdown_boost_pct),
                "next": macro_next,
                "detail": ("거시 캘린더 파일을 읽지 못했습니다 → 매수 차단" if self._macro is None
                           else "FOMC·CPI·NFP 당일 요구 낙폭 " + str(self.guards.macro.drawdown_boost_pct) + "%p 강화"),
            },
            "data": data_view,
            "account": (
                self._account_rules_view(repo, today, equity if equity is not None else ZERO)
                if repo is not None
                else {"status": "unknown", "label": "계좌 정보 없음", "detail": ""}
            ),
            "kill_switch": (
                self._kill_switch_view(repo)
                if repo is not None
                else {"active": False, "reason": "", "detail": {}}
            ),
        }

    def _gap_guard_view(self, snapshot, session, today: date, repo: Repo | None = None) -> dict[str, Any]:
        """개장 전 갭 급락 가드 상태 — 보드 방어막 목록에 그대로 표시한다."""
        cfg = self.guards.extended
        if not cfg.enabled:
            return {
                "status": "off",
                "label": "프리·애프터 갭 가드 꺼짐",
                "detail": "guards.yaml extended.enabled=false",
                "blocked": [],
            }
        now = self.clock()
        state = self._gap_state(repo, snapshot, session, today)
        in_window = bool(
            session.is_open
            and session.window is not None
            and in_open_block_window(now, session.window.regular_start, cfg.block_minutes_after_open)
        )
        thresholds = (
            f"종목 ≤ -{cfg.symbol_gap_block_pct}% · {cfg.index_symbol.upper()} ≤ -{cfg.index_gap_block_pct}% "
            f"→ 개장 후 {cfg.block_minutes_after_open}분 신규 매수 금지"
        )
        if state is None:
            return {
                "status": "unknown",
                "label": "프리·애프터 시세 확인 안 됨",
                "detail": thresholds,
                "blocked": [],
                "index_gap_pct": None,
                "index_symbol": cfg.index_symbol.upper(),
                "guard_window": in_window,
            }
        index = "—" if state.index_gap_pct is None else f"{state.index_gap_pct:+.2f}%"
        active_now = state.active and in_window
        after_window = state.active and session.is_open and not in_window
        if active_now and state.index_blocked:
            label = f"{state.index_symbol} {index} 급락 — 개장 후 {cfg.block_minutes_after_open}분 매수 정지 중"
            status = "block"
        elif active_now:
            label = f"갭 급락 {len(state.blocked_symbols)}종목 — {cfg.block_minutes_after_open}분 매수 정지 중"
            status = "block"
        elif after_window:
            what = (
                f"{state.index_symbol} {index}"
                if state.index_blocked
                else f"갭 급락 {len(state.blocked_symbols)}종목"
            )
            label = (
                f"{what} 측정됨 · 적용 창(개장 후 {cfg.block_minutes_after_open}분) 지남 — 매수 재개"
            )
            status = "pass"
        elif state.index_blocked:
            label = (
                f"{state.index_symbol} {index} 급락 — 개장 직후 {cfg.block_minutes_after_open}분 매수 정지 예정"
            )
            status = "armed"
        elif state.active:
            label = (
                f"갭 급락 {len(state.blocked_symbols)}종목 — 개장 직후 "
                f"{cfg.block_minutes_after_open}분 해당 종목 매수 정지 예정"
            )
            status = "armed"
        else:
            label = f"{state.index_symbol} {index} · 갭 급락 없음"
            status = "pass"
        return {
            "status": status,
            "label": label,
            "detail": thresholds,
            "blocked": list(state.blocked_symbols)[:6],
            "index_symbol": state.index_symbol or cfg.index_symbol.upper(),
            "index_gap_pct": _num(state.index_gap_pct, 2),
            "measured_at": _kst(state.measured_at, "%m-%d %H:%M:%S"),
            "guard_window": in_window,
            "block_minutes_after_open": cfg.block_minutes_after_open,
        }

    def _session_detail(self, session) -> str:
        """매수 창·소수점 마감·선제 청산 창을 세션(조기폐장 포함)에 맞춰 표시."""
        window = session.window
        cfg = self.guards.session
        if window is None:
            return "휴장일 — 주문 창 없음"
        entry_start, entry_end = window.entry_window(
            cfg.entry_open_delay_min, cfg.entry_close_buffer_min, cfg.fractional_close_buffer_min
        )
        frac = window.fractional_deadline(cfg.fractional_close_buffer_min)
        pre_start, pre_end = window.preemptive_window(
            cfg.fractional_close_buffer_min, cfg.preemptive_start_min, cfg.preemptive_end_min
        )
        note = " · 조기폐장 13:00" if window.early_close else ""
        return (
            f"매수 창 {entry_start:%H:%M}~{entry_end:%H:%M} ET · 소수점 마감 {frac:%H:%M} ET"
            f" · 선제 청산 {pre_start:%H:%M}~{pre_end:%H:%M} ET{note}"
        )

    def _next_macro(self, today: date) -> str | None:
        if self._macro is None:
            return None
        upcoming = sorted(day for day in self._macro.dates() if day >= today)
        for day in upcoming[:1]:
            names = sorted(self._macro.events_on(day))
            return f"{day.isoformat()} {('/'.join(names))}"
        return None

    def _data_guard_view(self, snapshot: MarketSnapshot, today: date, session=None) -> dict[str, Any]:
        now = self.clock()
        stale: list[str] = []
        missing: list[str] = []
        for symbol in self.strategy.universe.symbols:
            quote = snapshot.quotes.get(symbol)
            if quote is None:
                missing.append(symbol)
                continue
            age = quote.age_seconds(now)
            if age is None or age > self.guards.data.max_quote_age_seconds:
                stale.append(symbol)
        session_open = bool(getattr(session, "is_open", True))
        if missing:
            label = "시세 없음: " + ", ".join(missing[:4]) + ("…" if len(missing) > 4 else "")
        elif stale and session_open:
            label = "시세 지연: " + ", ".join(stale[:4]) + ("…" if len(stale) > 4 else "")
        elif stale:
            label = "장 마감 · 마지막 시세 기준"
        else:
            label = "시세 정상"
        blocked = bool(missing) or (bool(stale) and session_open)
        return {
            "status": "block" if blocked else "pass",
            "label": label,
            "missing": missing,
            "stale": stale,
            "max_quote_age_seconds": self.guards.data.max_quote_age_seconds,
            "detail": f"시세 {self.guards.data.max_quote_age_seconds}초 이상 지연·결측 → 매수 보류 · 매도는 정상",
        }

    def _last_price(self, snapshot: MarketSnapshot, symbol: str) -> Decimal | None:
        quote = snapshot.quotes.get(symbol)
        return None if quote is None else quote.last_price

    def _universe_view(
        self,
        snapshot: MarketSnapshot,
        now: datetime,
        positions: Sequence[Position],
        today: date,
        gap_state=None,
        gap_effective: bool = True,
        ext_visible: bool = True,
    ) -> list[dict[str, Any]]:
        held = {position.symbol for position in positions}
        entry_cfg = self.strategy.entry
        gap_cfg = self.guards.extended
        gap_window = bool(gap_state is not None and gap_effective and gap_cfg.enabled)
        out: list[dict[str, Any]] = []
        for symbol in self.strategy.universe.symbols:
            quote = snapshot.quotes.get(symbol)
            ext = (snapshot.extended or {}).get(symbol) if ext_visible else None
            ext_change = None if ext is None else ext.change_pct
            gap_blocked = bool(
                gap_window and gap_state is not None and gap_state.blocks(symbol)
            )
            daily = snapshot.daily.get(symbol) or []
            intraday = snapshot.intraday.get(symbol) or []
            price = quote.last_price if quote is not None else None
            closes, daily_change_pct = live_closes(daily, price, today)
            rsi2 = wilder_rsi(closes, entry_cfg.rsi_period) if closes else None
            atr = atr_pct(daily, entry_cfg.atr_period) if daily else None
            sma200 = sma(closes, entry_cfg.sma_period) if closes else None
            reg_bars = today_regular_bars(intraday, session_date=None if ext_visible else today)
            hod = robust_intraday_high(reg_bars, enabled=entry_cfg.hod_outlier_filter) if reg_bars else None
            if price is not None and (hod is None or hod < price):
                hod = price
            vwap = session_vwap(reg_bars)
            if price is None:
                out.append({
                    "symbol": symbol,
                    "weight": _s(self.strategy.universe.alpha(symbol)),
                    "last_price": None, "change_pct": None, "quote_age_seconds": None,
                    "hod": None, "drawdown_pct": None, "atr_pct": None, "threshold_pct": None,
                    "rsi2": None, "sma200": None, "sma200_gap_pct": None, "score": None,
                    "rvol": None, "surge_pct": None, "entry_mode": "pullback",
                    "status": "nodata", "status_label": STATUS_REASONS["no-data"], "reason": "no-data",
                    "held": symbol in held,
                    "ext_session": "" if ext is None else ext.session,
                    "ext_price": None if ext is None else _money(ext.price),
                    "ext_change_pct": None if ext_change is None else _num(ext_change, 2),
                    "ext_at": None if ext is None or ext.at is None else _kst(ext.at, "%m-%d %H:%M"),
                    "gap_blocked": gap_blocked,
                })
                continue
            rvol, surge_pct = volume_metrics(daily, intraday, price)
            inputs = SymbolInputs(
                symbol=symbol,
                last_price=price,
                hod=hod,
                rsi2=rsi2,
                atr_pct=atr,
                sma200=sma200,
                quote_time=None if quote is None else quote.timestamp,
                rvol=rvol,
                surge_pct=surge_pct,
                daily_change_pct=daily_change_pct,
                vwap=vwap,
            )
            evaluation = evaluate_entry(
                inputs, entry_cfg, self.strategy.universe, breakout_time_ok=breakout_window_open(now, entry_cfg)
            )
            threshold, _fallback = entry_threshold_pct(inputs, entry_cfg)
            gap = None
            if sma200 is not None and sma200 > ZERO:
                gap = pct4((price - sma200) / sma200 * Decimal(100))
            if symbol in held:
                status, label, reason = "held", "보유 중", "held"
            elif gap_blocked:
                status, label, reason = "waiting", STATUS_REASONS["premarket-gap"], "premarket-gap"
            elif evaluation.allowed and evaluation.entry_mode == "breakout":
                status, label, reason = "ready", STATUS_REASONS["breakout"], "breakout"
            elif evaluation.allowed:
                status, label, reason = "ready", STATUS_REASONS["ok"], "ok"
            elif rsi2 is None or sma200 is None:
                status, label, reason = "nodata", STATUS_REASONS[evaluation.reason] if evaluation.reason in STATUS_REASONS else "지표 결측", evaluation.reason
            else:
                status = "waiting"
                label = STATUS_REASONS.get(evaluation.reason, evaluation.reason)
                reason = evaluation.reason
            out.append({
                "symbol": symbol,
                "weight": _s(self.strategy.universe.alpha(symbol)),
                "last_price": _money(price),
                "change_pct": _num(snapshot.changes.get(symbol), 2),
                "quote_age_seconds": None if quote is None else quote.age_seconds(now),
                "hod": _money(hod),
                "drawdown_pct": _num(evaluation.drawdown_pct, 2),
                "atr_pct": _num(atr, 2),
                "threshold_pct": _num(threshold, 2),
                "rsi2": _num(rsi2, 1),
                "sma200": _money(sma200),
                "sma200_gap_pct": _num(gap, 1),
                "score": _num(evaluation.score, 3),
                "rvol": _num(rvol, 2),
                "surge_pct": _num(surge_pct, 2),
                "entry_mode": evaluation.entry_mode,
                "status": status,
                "status_label": label,
                "reason": reason,
                "held": symbol in held,
                "ext_session": "" if ext is None else ext.session,
                "ext_price": None if ext is None else _money(ext.price),
                "ext_change_pct": None if ext_change is None else _num(ext_change, 2),
                "ext_at": None if ext is None or ext.at is None else _kst(ext.at, "%m-%d %H:%M"),
                "gap_blocked": gap_blocked,
            })
        return out

    def _universe_note(self, snapshot: MarketSnapshot, now: datetime) -> str:
        stamp = _kst(snapshot.updated_at, "%H:%M:%S") or "–"
        if snapshot.fetching and not snapshot.complete:
            state = "시세 수집 중"
        elif snapshot.errors:
            state = f"일부 시세 실패 {len(snapshot.errors)}건"
        else:
            state = "시세 정상"
        vix = snapshot.vix
        if vix is None:
            tp_note = "VIX 미확인 → 진입 시 목표 익절 +5.0%(보수적)"
        else:
            target = self.strategy.exit.take_profit_low_vix_pct if vix < self.strategy.exit.take_profit_vix_low else self.strategy.exit.take_profit_high_vix_pct
            cutoff = self.strategy.exit.take_profit_vix_low
            tp_note = f"현재 VIX {_num(vix, 2)} → 신규 진입 목표 익절 +{_num(target, 1)}% (VIX<{_num(cutoff, 1)} 이면 +{_num(self.strategy.exit.take_profit_low_vix_pct, 1)}%)"
        return (
            f"기준 {stamp} KST · {state} · ATR(20)/RSI(2)/SMA(200)은 일봉 종가, HOD는 1분봉(중앙값×1.15 이상치 제거) "
            f"· 점수 = 알파 가중치 × min(|낙폭| ÷ 진입 임계, {self.strategy.entry.score_cap_multiple}) "
            f"· 고점 대비 -{self.strategy.entry.crash_atr_multiple}×ATR 초과 급락은 당일 제외 · {tp_note}"
        )

    def _position_view(
        self, position: Position, snapshot: MarketSnapshot, today: date, repo: Repo | None = None
    ) -> dict[str, Any]:
        last = self._last_price(snapshot, position.symbol) or position.avg_price
        pnl_pct = pct4((last - position.avg_price) / position.avg_price * Decimal(100)) if position.avg_price > ZERO else ZERO
        tp = position.avg_price * (Decimal(1) + position.tp_target_pct / Decimal(100))
        daily = snapshot.daily.get(position.symbol) or []
        atr = atr_pct(daily, self.strategy.entry.atr_period) if daily else None
        stop_pct = stop_loss_pct(position, self.strategy.exit, atr)
        stop_price = position.avg_price * (Decimal(1) - stop_pct / Decimal(100))
        trading_days, calendar_days = hold_days(position, today, self.calendar)
        return {
            "symbol": position.symbol,
            "qty": _s(position.qty),
            "avg_price": _money(position.avg_price),
            "last_price": _money(last),
            "pnl_pct": _num(pnl_pct, 2),
            "pnl_usd": _money(position.qty * (last - position.avg_price)),
            "tp_target_pct": _num(position.tp_target_pct, 1),
            "tp_price": _money(tp),
            "stop_loss_pct": _num(stop_pct, 1),
            "stop_price": _money(stop_price),
            "add_count": position.add_count,
            "entry_mode": getattr(position, "entry_mode", "pullback") or "pullback",
            "trading_days": trading_days,
            "calendar_days": calendar_days,
            "time_exit_trading_days": self.strategy.exit.time_exit_trading_days,
            "time_exit_calendar_days": self.strategy.exit.time_exit_calendar_days,
            "trailing": self._trail_view(repo, position.symbol) if repo is not None else None,
            "entry_at": _kst(position.entry_at),
            "first_entry_date": position.first_entry_date.isoformat(),
            "entry_vix": _s(position.entry_vix),
        }

    def _trail_view(self, repo: Repo, symbol: str) -> dict[str, Any] | None:
        value = repo.kv_get_json(f"trail:{symbol}")
        if not isinstance(value, dict) or not value.get("high"):
            return None
        return {
            "high": _money(dec(value["high"])),
            "stop_pct": _num(self.strategy.exit.trailing_drawdown_pct, 1),
        }

    def _orders_view(self, repo: Repo) -> list[dict[str, Any]]:
        try:
            records = repo.orders_since(datetime(1970, 1, 1, tzinfo=timezone.utc))[-25:]
        except Exception as exc:  # noqa: BLE001
            LOG.warning("주문 내역 조회 실패: %s", exc)
            return []
        out = []
        for record in reversed(records):
            out.append({
                "at_kst": _kst(record.created_at),
                "side": record.side,
                "symbol": record.symbol,
                "status": record.status,
                "qty": _s(record.filled_qty) if record.filled_qty and record.filled_qty > ZERO else (_s(record.qty) if record.qty else None),
                "avg_price": _money(record.avg_price),
                "amount": _money(record.amount_usd or record.filled_amount),
                "reason": record.reason,
                "mode": record.mode,
                "error": record.error_code,
            })
        return out

    def _alerts_view(self, limit: int = 15) -> list[dict[str, Any]]:
        path = self.settings.log_dir / "alerts.jsonl"
        if not path.is_file():
            return []
        try:
            with path.open("rb") as handle:
                handle.seek(0, 2)
                size = handle.tell()
                handle.seek(max(0, size - 32_768))
                chunk = handle.read().decode("utf-8", errors="replace")
            lines = [line for line in chunk.splitlines() if line.strip()]
        except OSError:
            return []
        out: list[dict[str, Any]] = []
        for line in reversed(lines[-limit:]):
            try:
                payload = json.loads(line)
            except ValueError:
                continue
            out.append({
                "at_kst": payload.get("kst") or payload.get("at"),
                "level": payload.get("level", "info"),
                "message": payload.get("message", ""),
            })
        return out

    # ---------------------------------------------------------------- 제어
    # ================================================================== 코스피(KR)
    def kr_enabled(self) -> bool:
        return self.kr_strategy is not None and self.kr_repo_factory is not None

    def kr_status(self) -> dict[str, Any]:
        """코스피 대형주 10종목·원화 시드·KR 슬롯 상태 — 화면의 🇰🇷 코스피 탭."""
        strategy = self.kr_strategy
        if strategy is None or self.kr_repo_factory is None:
            return {"ok": False, "enabled": False, "market": "KR", "universe": [], "reason": "kr-disabled"}
        now = self.clock()
        snapshot = self.kr_feed.snapshot() if self.kr_feed is not None else MarketSnapshot()
        repo = self.kr_repo_factory()
        try:
            positions = repo.positions()
            account = self._kr_account_view(repo, snapshot)
            equity = dec(account["equity_usd"]) if account.get("equity_usd") not in (None, "") else ZERO
            cash = dec(account["cash_usd"]) if account.get("cash_usd") not in (None, "") else ZERO
            plan = strategy.capital.sizing(equity)
            session = self.kr_session_guard.evaluate(now) if self.kr_session_guard else None
            universe = self._kr_universe_view(snapshot, now, positions)
            kr_kill = self._kill_switch_view(repo)
            examples = {
                label: strategy.capital.sizing(dec(value)).as_dict()
                for label, value in (("1000000", "1000000"), ("3000000", "3000000"), ("10000000", "10000000"))
            }
            return {
                "ok": True,
                "enabled": True,
                "market": "KR",
                "currency": "KRW",
                "mode": "kr",
                "generated_at": now.isoformat(),
                "account": account,
                "slots": {
                    "total": strategy.capital.slots,
                    "used": len(positions),
                    "free": free_slots(strategy.capital.slots, positions),
                    "sizing": plan.as_dict(),
                    "tier": {"entry_krw": _money(plan.entry_krw), "cap_krw": _money(plan.symbol_cap_krw)},
                },
                "positions": [self._kr_position_view(position, snapshot, repo) for position in positions],
                "universe": universe,
                "universe_note": self._kr_universe_note(snapshot, strategy),
                "index": {
                    "symbol": "^KS11",
                    "name": "KOSPI",
                    "price": _num(snapshot.kospi_price, 2),
                    "change_pct": _num(snapshot.kospi_change_pct, 2),
                },
                "session": self._kr_session_view(session, now) if session else {"label": "—", "is_open": False},
                "sizing_examples": examples,
                "session_rules": {
                    "market_hours": f"{strategy.session.open_time}~{strategy.session.close_time} KST",
                    "entry_window": strategy.session.describe(),
                    "order_unit": "정수 1주 (floor(금액/현재가)) — 1주도 못 사면 차순위 시그널",
                },
                "kill_switch": kr_kill,
                "buy_halt": self._buy_halt_view(kr_kill),
                "safety": {
                    "halted": False,
                    "live_allowed": self.live_block_reason() is None,
                    "live_block_reason": self.live_block_reason() or "",
                    "reconcile": (repo.kv_get_json("kr_reconcile_state") or {}),
                },
            }
        finally:
            repo.close()

    def _kr_account_view(self, repo: Repo, snapshot: MarketSnapshot) -> dict[str, Any]:
        """모드별 원화 계좌 — 실계좌/모의매매/시작 전(입금 컨펌만 반영)."""
        mode = self.active_mode()
        prices = {symbol: quote.last_price for symbol, quote in snapshot.quotes.items()}
        if mode == "paper" and self.kr_strategy is not None:
            broker = PaperKrBroker(
                self.kr_strategy.paper.starting_cash_krw,
                slippage_bps=self.kr_strategy.paper.slippage_bps,
                commission_bps=self.kr_strategy.paper.commission_bps,
                tax_bps=self.kr_strategy.paper.tax_bps,
                store=RepoPaperStore(repo, key="paper_state_kr"),
                clock=self.clock,
            )
            broker.update_prices(prices)
            try:
                account = broker.account()
            except Exception as exc:  # noqa: BLE001
                return {"equity_usd": None, "cash_usd": None, "source": "paper-kr", "error": str(exc)}
            return self._kr_account_payload(account, "paper-kr")
        if mode == "live" and self.kr_strategy is not None:
            broker = getattr(self.runner.broker("live"), "kr", None)
            if broker is None:
                return {
                    "equity_usd": None, "cash_usd": None, "source": "live-kr",
                    "note": "국내 실계좌 잔고는 코스피 봇이 live 로 실행 중일 때만 표시됩니다",
                }
            try:
                account = broker.account()
            except Exception as exc:  # noqa: BLE001
                return {"equity_usd": None, "cash_usd": None, "source": "live-kr", "error": str(exc)}
            return self._kr_account_payload(account, "live-kr")
        # dry-run: 입금 컨펌(원화 원장)만 시드로 반영하고 보유는 0
        net = repo.net_cashflow(currency="KRW")
        if net <= ZERO and self.kr_strategy is not None:
            net = ZERO
        exposure = ZERO
        for position in repo.positions():
            price = prices.get(position.symbol) or position.avg_price
            exposure += position.qty * price - position.cost_basis
        equity = net + exposure
        return {
            "equity_usd": _money(equity),
            "cash_usd": _money(net),
            "positions_value": _money(exposure),
            "buffer_usd": _money(self.kr_strategy.capital.cash_buffer(equity) if self.kr_strategy else ZERO),
            "spendable_usd": _money(max(net - (self.kr_strategy.capital.cash_buffer(equity) if self.kr_strategy else ZERO), ZERO)),
            "currency": "KRW",
            "source": "kr-start",
            "as_of": _kst(snapshot.updated_at) if snapshot.updated_at else None,
            "note": "원화 입금 확인 금액을 시드로 표시합니다(시작 전)",
        }

    def _kr_account_payload(self, account, source: str) -> dict[str, Any]:
        equity = account.equity_usd
        cash = account.cash_usd
        buffer = self.kr_strategy.capital.cash_buffer(equity) if self.kr_strategy else ZERO
        spendable = cash - buffer
        return {
            "equity_usd": _money(equity),
            "cash_usd": _money(cash),
            "positions_value": _money(account.exposure()),
            "buffer_usd": _money(buffer),
            "spendable_usd": _money(spendable if spendable > ZERO else ZERO),
            "currency": "KRW",
            "source": source,
            "as_of": _kst(account.as_of) if account.as_of is not None else None,
        }

    def _kr_universe_view(
        self,
        snapshot: MarketSnapshot,
        now: datetime,
        positions: Sequence[Position],
    ) -> list[dict[str, Any]]:
        strategy = self.kr_strategy
        if strategy is None:
            return []
        held = {position.symbol for position in positions}
        entry_cfg = strategy.entry
        out: list[dict[str, Any]] = []
        for symbol in strategy.universe.symbols:
            name = strategy.name(symbol)
            quote = snapshot.quotes.get(symbol)
            daily = snapshot.daily.get(symbol) or []
            intraday = snapshot.intraday.get(symbol) or []
            closes = [bar.close for bar in daily]
            price = quote.last_price if quote is not None else None
            if price is None:
                out.append({
                    "symbol": symbol, "name": name, "last_price": None, "change_pct": None,
                    "drawdown_pct": None, "rsi2": None, "threshold_pct": None, "score": None,
                    "rvol": None, "surge_pct": None, "entry_mode": "pullback",
                    "status": "nodata", "status_label": "시세 없음", "reason": "no-data", "held": symbol in held,
                })
                continue
            closes, daily_change_pct = live_closes(daily, price, to_kst(now).date(), bar_tz=KST)
            rsi2 = wilder_rsi(closes, entry_cfg.rsi_period) if closes else None
            atr = atr_pct(daily, entry_cfg.atr_period) if daily else None
            sma200 = sma(closes, entry_cfg.sma_period) if closes else None
            kr_reg = today_regular_bars(
                intraday, session_date=None, open_hhmm="09:00", close_hhmm="15:30", bar_tz=KST
            )
            hod = robust_intraday_high(kr_reg, enabled=entry_cfg.hod_outlier_filter) if kr_reg else None
            if hod is None or hod < price:
                hod = price
            vwap = session_vwap(kr_reg)
            rvol, surge_pct = volume_metrics(
                daily, intraday, price, auction_window=KR_AUCTION_WINDOW, bar_tz=KST
            )
            inputs = SymbolInputs(
                symbol=symbol, last_price=price, hod=hod, rsi2=rsi2, atr_pct=atr, sma200=sma200,
                quote_time=quote.timestamp if quote else None,
                rvol=rvol, surge_pct=surge_pct, daily_change_pct=daily_change_pct, vwap=vwap,
            )
            evaluation = evaluate_entry(inputs, entry_cfg, strategy.universe)
            threshold, _fallback = entry_threshold_pct(inputs, entry_cfg)
            if symbol in held:
                status, label = "held", "보유 중"
            elif evaluation.allowed and evaluation.entry_mode == "breakout":
                status, label = "ready", STATUS_REASONS["breakout"]
            elif evaluation.allowed:
                status, label = "ready", STATUS_REASONS["ok"]
            elif rsi2 is None or sma200 is None:
                status, label = "nodata", "지표 결측"
            else:
                status, label = "waiting", STATUS_REASONS.get(evaluation.reason, evaluation.reason)
            out.append({
                "symbol": symbol,
                "name": name,
                "last_price": _money(price),
                "change_pct": _num(snapshot.changes.get(symbol), 2),
                "drawdown_pct": _num(evaluation.drawdown_pct, 2),
                "threshold_pct": _num(threshold, 2),
                "rsi2": _num(rsi2, 1),
                "sma200": _money(sma200),
                "atr_pct": _num(atr, 2),
                "score": _num(evaluation.score, 3),
                "rvol": _num(rvol, 2),
                "surge_pct": _num(surge_pct, 2),
                "entry_mode": evaluation.entry_mode,
                "status": status,
                "status_label": label,
                "reason": evaluation.reason,
                "held": symbol in held,
            })
        return out

    def _kr_universe_note(self, snapshot: MarketSnapshot, strategy: KrStrategyConfig) -> str:
        stamp = _kst(snapshot.updated_at, "%H:%M:%S") or "–"
        if snapshot.fetching and not snapshot.complete:
            state = "시세 수집 중"
        elif snapshot.errors:
            state = f"일부 시세 실패 {len(snapshot.errors)}건"
        else:
            state = "시세 정상"
        return (
            f"기준 {stamp} KST · {state} · 한국장 {strategy.session.open_time}~{strategy.session.close_time} "
            f"· 신규 매수 09:05~15:10 · 선제 청산 15:10~15:18 · 정수 1주 주문"
        )

    def _kr_session_view(self, session, now: datetime) -> dict[str, Any]:
        labels = {
            "market-holiday": "휴장일",
            "before-open": "개장 전",
            "after-close": "장 마감",
            "opening-grace": "개장 유예 (매수 금지)",
            "closing-grace": "마감 유예 (청산만)",
            "preemptive-window": "선제 청산·점검 (15:10~15:18)",
            "": "정규장 · 매수 가능",
        }
        window = session.window
        return {
            "label": labels.get(session.reason, session.reason or "정규장"),
            "is_open": session.is_open,
            "entry_allowed": session.entry_allowed,
            "preemptive": session.preemptive,
            "reason": session.reason,
            "kst": _kst(now, "%H:%M:%S KST"),
            "minutes_to_close": window.minutes_to_close(now) if window is not None else None,
            "detail": (
                "한국장 09:00~15:20 KST · 신규 매수 09:05~15:10 · 선제 청산 15:10~15:18"
            ),
        }

    def _kr_position_view(self, position: Position, snapshot: MarketSnapshot, repo: Repo | None = None) -> dict[str, Any]:
        quote = snapshot.quotes.get(position.symbol)
        last = quote.last_price if quote is not None else position.avg_price
        pnl_pct = pct4((last - position.avg_price) / position.avg_price * Decimal(100)) if position.avg_price > ZERO else ZERO
        tp = position.avg_price * (Decimal(1) + position.tp_target_pct / Decimal(100))
        kr_daily = snapshot.daily.get(position.symbol) or []
        kr_atr = atr_pct(kr_daily, self.kr_strategy.entry.atr_period) if (kr_daily and self.kr_strategy) else None
        stop_pct = stop_loss_pct(position, self.kr_strategy.exit, kr_atr) if self.kr_strategy else ZERO
        stop_price = position.avg_price * (Decimal(1) - stop_pct / Decimal(100))
        window = self.kr_session_guard.window_for(self.clock()) if self.kr_session_guard else None
        today = window.trading_date if window is not None else self.clock().date()
        trading_days = calendar_days = 0
        if self.kr_calendar is not None:
            trading_days, calendar_days = hold_days(position, today, self.kr_calendar)
        return {
            "symbol": position.symbol,
            "name": self.kr_strategy.name(position.symbol) if self.kr_strategy else position.symbol,
            "qty": _s(position.qty),
            "avg_price": _money(position.avg_price),
            "last_price": _money(last),
            "market_value": _money(position.qty * last),
            "pnl_pct": _num(pnl_pct, 2),
            "pnl_usd": _money(position.qty * (last - position.avg_price)),
            "tp_target_pct": _num(position.tp_target_pct, 1),
            "tp_price": _money(tp),
            "stop_loss_pct": _num(stop_pct, 1),
            "stop_price": _money(stop_price),
            "add_count": position.add_count,
            "entry_mode": getattr(position, "entry_mode", "pullback") or "pullback",
            "trading_days": trading_days,
            "calendar_days": calendar_days,
            "trailing": self._trail_view(repo, position.symbol) if repo is not None else None,
            "entry_at": _kst(position.entry_at),
            "first_entry_date": position.first_entry_date.isoformat(),
        }

    def kr_cashflow(self, payload: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
        """원화 입출금 기록 — 코스피 원장(`KRW`)에 남긴다."""
        return self._record_flow(
            payload,
            currency="KRW",
            repo_factory=self.kr_repo_factory,
            equity_reader=lambda: self._account_equity("KRW"),
        )

    def _account_equity(self, currency: str) -> Decimal:
        """실계좌 총자산 — 원금 기준을 다시 잡을 때 쓰는 값(읽지 못하면 0)."""
        try:
            if (currency or "USD").upper() == "KRW":
                account = (self.kr_status() or {}).get("account") or {}
            else:
                account = (self.status() or {}).get("account") or {}
            value = account.get("equity_usd")
            return dec(value) if value not in (None, "") else ZERO
        except Exception:  # noqa: BLE001 - 잔고를 못 읽으면 0으로 두고 사용자 입력을 받는다
            return ZERO

    def _record_flow(
        self,
        payload: Mapping[str, Any],
        *,
        currency: str,
        repo_factory: Callable[[], Repo] | None,
        equity_reader: Callable[[], Decimal] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        if repo_factory is None:
            return 503, {"ok": False, "error": "market-disabled", "detail": "코스피 원장이 설정되지 않았습니다"}
        action = str(payload.get("action") or "add").strip().lower()
        repo = repo_factory()
        try:
            if action in ("reset_baseline", "reset-baseline", "rebaseline", "reset_capital", "reset"):
                # 지금 잔고를 원금 기준으로 다시 잡는다 — 지난 테스트 기록으로 인한 가짜 손익 정리
                raw = payload.get("amount")
                if raw in (None, ""):
                    raw = payload.get("amount_usd")
                try:
                    equity = dec(raw) if raw not in (None, "") else (equity_reader() if equity_reader else ZERO)
                except Exception:  # noqa: BLE001
                    return 400, {"ok": False, "error": "bad-amount", "detail": "기준 잔고 숫자가 필요합니다"}
                if equity <= ZERO:
                    return 409, {
                        "ok": False,
                        "error": "no-equity",
                        "detail": "실계좌 잔고를 읽지 못했습니다 — 기준으로 잡을 금액을 직접 입력해 주세요",
                    }
                try:
                    result = reset_capital_basis(repo, at=self.clock(), equity_usd=equity, currency=currency)
                except ValueError as exc:
                    return 400, {"ok": False, "error": "bad-amount", "detail": str(exc)}
                unit = "원" if currency == "KRW" else "$"
                shown = f"{int(equity):,}{unit}" if currency == "KRW" else f"${equity}"
                return 200, {
                    "ok": True,
                    "message": f"원금 기준을 지금 잔고 {shown} 로 다시 잡았습니다 — 누적 손익 0 으로 시작합니다.",
                    "reset": result,
                }
            if action == "delete":
                try:
                    flow_id = int(payload.get("id"))
                except (TypeError, ValueError):
                    return 400, {"ok": False, "error": "bad-request", "detail": "id 가 필요합니다"}
                removed = repo.delete_cashflow(flow_id)
                if not removed:
                    return 404, {"ok": False, "error": "not-found", "detail": "해당 입출금 기록이 없습니다"}
                return 200, {"ok": True, "message": "입출금 기록을 삭제했습니다."}
            kind = str(payload.get("kind") or "DEPOSIT").strip().upper()
            if kind in ("입금", "DEPOSIT"):
                kind = "DEPOSIT"
            elif kind in ("출금", "WITHDRAWAL", "WITHDRAW"):
                kind = "WITHDRAWAL"
            else:
                return 400, {"ok": False, "error": "bad-kind", "detail": "kind 는 DEPOSIT 또는 WITHDRAWAL 입니다"}
            raw_amount = payload.get("amount")
            if raw_amount in (None, ""):
                raw_amount = payload.get("amount_usd")
            try:
                amount = dec(raw_amount)
            except Exception:  # noqa: BLE001
                return 400, {"ok": False, "error": "bad-amount", "detail": "amount(또는 amount_usd) 숫자가 필요합니다"}
            if amount <= ZERO:
                return 400, {"ok": False, "error": "bad-amount", "detail": "금액은 0보다 커야 합니다"}
            limit = dec("1000000000000") if currency == "KRW" else dec("1000000")
            if amount > limit:
                return 400, {"ok": False, "error": "bad-amount", "detail": "금액이 너무 큽니다"}
            flow = record_cashflow(
                repo,
                at=self.clock(),
                kind=kind,
                amount_usd=amount,
                note=str(payload.get("note") or ""),
                source="manual",
                currency=currency,
            )
            unit = "원" if currency == "KRW" else "$"
            shown = f"{int(amount):,}{unit}" if currency == "KRW" else f"${amount}"
            return 200, {
                "ok": True,
                "message": f"{'입금' if kind == 'DEPOSIT' else '출금'} {shown} 을(를) 기록했습니다.",
                "cashflow": {
                    "id": flow.id, "kind": flow.kind, "amount": str(flow.amount_usd),
                    "currency": flow.currency,
                },
            }
        finally:
            repo.close()

    def control(self, payload: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
        action = str(payload.get("action") or "").strip()
        if action == "start":
            mode = str(payload.get("mode") or self.base_mode).strip()
            if mode not in ("dry-run", "paper", "live"):
                return 400, {"ok": False, "error": "invalid-mode", "detail": "mode 는 dry-run / paper / live 중 하나입니다"}
            if self.runner.running:
                return 409, {"ok": False, "error": "already-running", "detail": "이미 루프가 실행 중입니다"}
            if mode == "live":
                reason = self.live_block_reason()
                if reason:
                    return 403, {"ok": False, "error": "live-locked", "detail": f"실주문 잠금: {reason}"}
            try:
                self.runner.start(mode)
            except LiveOrdersDisabled as exc:
                return 403, {"ok": False, "error": "live-locked", "detail": str(exc)}
            except ConfigError as exc:
                return 400, {"ok": False, "error": "config-error", "detail": str(exc)}
            except Exception as exc:  # noqa: BLE001
                LOG.exception("웹에서 루프를 시작하지 못했습니다")
                return 500, {"ok": False, "error": "start-failed", "detail": str(exc)}
            return 200, {"ok": True, "message": f"{mode} 루프를 시작했습니다.", "runner": self.runner.state.as_dict(self.runner.interval)}
        if action == "stop":
            if not self.runner.running:
                return 200, {"ok": True, "message": "이미 정지 상태입니다.", "runner": self.runner.state.as_dict(self.runner.interval)}
            stopped = self.runner.stop()
            return 200, {
                "ok": True,
                "message": "루프를 정지했습니다." if stopped else "정지 신호를 보냈습니다(현재 사이클 종료 대기).",
                "runner": self.runner.state.as_dict(self.runner.interval, self.runner.fast_interval),
            }
        if action in ("halt-on", "halt-off"):
            return self._set_halt(action == "halt-on")
        if action in ("set-interval", "set_interval"):
            raw_iv = payload.get("interval_seconds")
            raw_fast = payload.get("fast_interval_seconds")
            if raw_iv is None and raw_fast is None:
                return 400, {"ok": False, "error": "missing-interval", "detail": "interval_seconds 또는 fast_interval_seconds 를 보내세요"}
            try:
                iv_val = int(raw_iv) if raw_iv is not None else None
                fast_val = int(raw_fast) if raw_fast is not None else None
            except (TypeError, ValueError):
                return 400, {"ok": False, "error": "invalid-interval", "detail": "주기 값은 정수(초)여야 합니다"}
            new_iv, new_fast = self.runner.set_intervals(interval=iv_val, fast_interval=fast_val)
            repo = self.repo_factory()
            try:
                repo.kv_set_json("runner_intervals", {"interval": new_iv, "fast_interval": new_fast})
            finally:
                repo.close()
            return 200, {
                "ok": True,
                "message": f"스캔 {new_iv}초 · 보유 방어 {new_fast}초로 즉시 적용했습니다.",
                "runner": self.runner.state.as_dict(self.runner.interval, self.runner.fast_interval),
            }
        return 400, {"ok": False, "error": "unknown-action", "detail": "action 은 start / stop / halt-on / halt-off / set-interval 입니다"}

    def _load_saved_intervals(self) -> dict[str, int] | None:
        repo = self.repo_factory()
        try:
            data = repo.kv_get_json("runner_intervals")
            return data if isinstance(data, dict) else None
        finally:
            repo.close()

    def _set_halt(self, enable: bool) -> tuple[int, dict[str, Any]]:
        path = Path(self.settings.halt_file)
        try:
            if enable:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("웹 대시보드 킬스위치 (신규 매수 정지, 청산은 계속)\n", encoding="utf-8")
            else:
                if path.exists():
                    path.unlink()
                # 수동 킬스위치를 해제하면 계좌 Kill Switch(Safe Halt)도 함께 해제한다.
                # 미국장·코스피는 원장(DB)이 따로라 두 쪽 모두 풀어 준다.
                repo = self.repo_factory()
                try:
                    AccountKillSwitch(repo, self.guards.kill_switch).reset(self.clock())
                finally:
                    repo.close()
                if self.kr_repo_factory is not None:
                    kr_repo = self.kr_repo_factory()
                    try:
                        AccountKillSwitch(kr_repo, self.guards.kill_switch).reset(self.clock())
                    finally:
                        kr_repo.close()
        except OSError as exc:
            return 500, {"ok": False, "error": "halt-write-failed", "detail": str(exc)}
        return 200, {
            "ok": True,
            "message": "킬스위치를 켰습니다. 신규 매수만 멈추고 청산은 계속합니다." if enable else "킬스위치와 계좌 Kill Switch 를 해제했습니다.",
            "halted": self.halt.halted,
        }

    def run_once(self, payload: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
        mode = str(payload.get("mode") or self.active_mode()).strip()
        if mode not in ("dry-run", "paper", "live"):
            return 400, {"ok": False, "error": "invalid-mode", "detail": "mode 는 dry-run / paper / live 중 하나입니다"}
        if mode == "live":
            reason = self.live_block_reason()
            if reason:
                return 403, {"ok": False, "error": "live-locked", "detail": f"실주문 잠금: {reason}"}
        try:
            summary = self.runner.run_cycle(mode)
        except LiveOrdersDisabled as exc:
            return 403, {"ok": False, "error": "live-locked", "detail": str(exc)}
        except ConfigError as exc:
            return 400, {"ok": False, "error": "config-error", "detail": str(exc)}
        except Exception as exc:  # noqa: BLE001
            LOG.exception("웹 1회 실행 실패")
            return 500, {"ok": False, "error": "cycle-failed", "detail": str(exc)}
        return 200, {"ok": True, "message": "사이클 1회를 실행했습니다.", "report": dict(summary)}

    def cashflow(self, payload: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
        """입출금 원장 수동 입력/삭제 — 입금은 수익이 아니다.

        `currency`(기본 USD)로 미국장·코스피 원장을 골라 기록한다.
        """
        currency = str(payload.get("currency") or "USD").strip().upper()
        if currency not in ("USD", "KRW"):
            return 400, {"ok": False, "error": "bad-currency", "detail": "currency 는 USD 또는 KRW 입니다"}
        factory = self.repo_factory if currency == "USD" else self.kr_repo_factory
        return self._record_flow(
            payload,
            currency=currency,
            repo_factory=factory,
            equity_reader=lambda: self._account_equity(currency),
        )

# ====================================================================== 성과판 API
def _query(query: str, key: str) -> str | None:
    for part in query.split("&"):
        name, _, value = part.partition("=")
        if name == key:
            return unquote(value)
    return None


def _period_arg(raw: str | None) -> str:
    value = (raw or "all").strip()
    allowed = {"all", "today", "week", "month", "30d"}
    if value == "30d":
        return "days:30"
    if value.startswith("days:") or value.startswith("from:"):
        return value
    if value not in allowed:
        raise ValueError(f"알 수 없는 기간: {value}")
    return value


def performance_view(app: "WebApp", period: str = "all", market: str = "us") -> dict[str, Any]:
    """성과판 한 장 — 입출금 분리 수익률·MDD·랭킹 + 투자상황 탭에 쓰는 상태 요약.

    `market="kr"` 이면 코스피 원장·원화 계좌로 같은 성과판을 만든다.
    """
    market = (market or "us").strip().lower()
    if market == "kr":
        return _kr_performance_view(app, period)
    status = app.status()
    account = status.get("account") or {}
    mode = status.get("mode") or app.active_mode()
    has_real_account = account.get("equity_usd") is not None
    readonly_live = account.get("source") == "live-readonly"
    fallback_cash = ZERO if mode == "live" else app.settings.paper_starting_cash
    equity = dec(account["equity_usd"]) if has_real_account else fallback_cash
    cash = dec(account["cash_usd"]) if account.get("cash_usd") is not None else fallback_cash
    now = app.clock()
    repo = app.repo_factory()
    try:
        # 첫 기록: 지금 계좌 자산을 '기존 잔고'로 잡아야 이후 수익률·MDD 의 분모가 선다
        if has_real_account or mode != "live":
            ensure_initial_deposit(repo, at=now, equity_usd=equity)
        # 처음 연결했는데 지난 테스트 기록으로 원금이 잔고와 어긋나 있으면 한 번만 다시 잡는다
        if has_real_account and not readonly_live:
            reconcile_capital_basis(repo, at=now, equity_usd=equity, mode=mode)
        last = repo.last_equity_point()
        stale = last is None or (now - last.at).total_seconds() >= 120
        if mode != "dry-run" and has_real_account and not readonly_live and stale:
            rec_state = repo.kv_get_json("reconcile_state")
            rec_ok = not (isinstance(rec_state, dict) and rec_state.get("ok") is False)
            sync_equity(
                repo,
                equity_usd=equity,
                cash_usd=cash,
                now=now,
                mode=mode,
                detect_flow=(mode == "live" and rec_ok),
            )
        board = performance_summary(repo, equity_usd=equity, cash_usd=cash, now=now, period=period)
    finally:
        repo.close()
    board["mode"] = mode
    board["sizing"] = (status.get("slots") or {}).get("sizing")
    board["account"] = account
    board["status"] = status
    return {"ok": True, "performance": board}


def _kr_performance_view(app: "WebApp", period: str) -> dict[str, Any]:
    """코스피(원화) 성과판 — 원화 원장·계좌로 계산한다."""
    if not app.kr_enabled():
        return {
            "ok": False,
            "error": "kr-disabled",
            "performance": {"currency": "KRW", "market": "KR", "equity_usd": "0", "cash_usd": "0",
                            "pnl_usd": "0", "pnl_pct": "0", "mdd": {"current_pct": "0", "peak_pct": "0"},
                            "buckets": {}, "top_winners": [], "top_losers": [], "curve": [], "cashflows": [],
                            "trades": {"total": 0, "wins": 0, "losses": 0, "win_rate_pct": None}},
        }
    kr = app.kr_status()
    account = kr.get("account") or {}
    equity = dec(account["equity_usd"]) if account.get("equity_usd") else ZERO
    cash = dec(account["cash_usd"]) if account.get("cash_usd") else ZERO
    now = app.clock()
    repo = app.kr_repo_factory()  # type: ignore[misc]
    try:
        ensure_initial_deposit(repo, at=now, equity_usd=equity, tolerance=dec("100"), currency="KRW")
        if equity > ZERO:
            reconcile_capital_basis(repo, at=now, equity_usd=equity, currency="KRW", tolerance=dec("100"), mode="kr")
        board = performance_summary(repo, equity_usd=equity, cash_usd=cash, now=now, period=period, currency="KRW")
    finally:
        repo.close()
    board["mode"] = "kr"
    board["sizing"] = (kr.get("slots") or {}).get("sizing")
    board["account"] = account
    board["status"] = kr
    return {"ok": True, "performance": board}


# ====================================================================== HTTP 서버
MAX_BODY = 64 * 1024


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    app: WebApp = None  # type: ignore[assignment]
    server_version = f"AlphaShieldWeb/{__version__}"

    # -- 공통 ---------------------------------------------------------
    def log_message(self, fmt: str, *args) -> None:  # noqa: A003 - stdlib 시그니처
        LOG.debug("web %s - %s", self.address_string(), fmt % args)

    def _cors_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        host = urlparse(origin).hostname or ""
        return host in ("127.0.0.1", "localhost", "::1")

    def _allowed_origin(self) -> str | None:
        """성과판(PWA)이 봇에 붙을 수 있는 출처 — 사용자 본인 Pages 와 로컬만."""
        origin = self.headers.get("Origin")
        if not origin:
            return None
        parsed = urlparse(origin)
        host = parsed.hostname or ""
        if host in ("127.0.0.1", "localhost", "::1"):
            return origin
        if parsed.scheme == "https" and host == "jongringer.github.io":
            return origin
        return None

    def _cors_page_ok(self) -> bool:
        """토큰 없이도 되는 성과판 접근 — 봇이 직접 서빙한 화면(동일 출처) 또는 허용 출처."""
        origin = self.headers.get("Origin")
        return True if not origin else self._allowed_origin() is not None

    def _board_ok(self) -> bool:
        """성과판 읽기·입출금 기록 권한: 토큰 또는 (동일 출처 / 본인 Pages·로컬 출처)."""
        if self._token_ok():
            return True
        return self._cors_page_ok()

    def _token_ok(self) -> bool:
        supplied = self.headers.get("X-Alpha-Token") or ""
        if not supplied:
            query = urlparse(self.path).query
            for part in query.split("&"):
                key, _, value = part.partition("=")
                if key == "token":
                    supplied = value
        return secrets.compare_digest(str(supplied), self.app.token)

    def _json(self, code: int, payload: Mapping[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        origin = self._allowed_origin()
        if origin is not None:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Alpha-Token")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        self.wfile.write(body)

    def _static(self, path: Path, content_type: str) -> None:
        try:
            body = path.read_bytes()
        except OSError:
            self._json(404, {"ok": False, "error": "not-found"})
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    @property
    def _docs_dir(self) -> Path:
        return Path(self.app.settings.root) / "docs"

    def _html(self, html: str) -> None:
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> Mapping[str, Any] | None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if length < 0 or length > MAX_BODY:
            return None
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return None
        return payload if isinstance(payload, Mapping) else None

    # -- 라우트 -------------------------------------------------------
    def do_OPTIONS(self) -> None:  # noqa: N802 - stdlib 시그니처
        origin = self._allowed_origin()
        self.send_response(204 if origin else 403)
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Alpha-Token")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Max-Age", "600")
            self.send_header("Vary", "Origin")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802 - stdlib 시그니처
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/performance/") and path != "/performance/":
            path = "/" + path[len("/performance/"):]
        # 대표 화면(PWA)은 항상 docs/index.html(TOSS자동매매 성과판) 하나로 통일한다.
        # 예전에는 "/" 가 내장 올인원 콕핏(PAGE)을 내보내서, /performance 로 설치한 PWA의
        # start_url("/")로 열면 구버전 콕핏 화면이 떴다. 이제 "/"·"/index.html"·"/performance"
        # 어디로 열어도 같은 최신 화면이 뜨고, 콕핏(운용 제어판)은 "/cockpit" 에서만 연다.
        if path in ("/", "/index.html", "/performance", "/performance/", "/board"):
            target = self._docs_dir / "index.html"
            if target.exists():
                html = target.read_text(encoding="utf-8").replace("__ALPHA_TOKEN__", self.app.token)
                self._html(html)
            else:
                # docs 화면이 없는 예외 상황에서도 흰 화면 대신 콕핏을 보여 준다.
                self._html(PAGE.replace("__TOKEN__", self.app.token))
            return
        if path in ("/cockpit", "/cockpit/", "/legacy"):
            self._html(PAGE.replace("__TOKEN__", self.app.token))
            return
        if path in ("/simulator.html", "/preview-9x16.html"):
            self._static(self._docs_dir / path.lstrip("/"), "text/html; charset=utf-8")
            return
        if path == "/manifest.webmanifest":
            self._static(self._docs_dir / "manifest.webmanifest", "application/manifest+json; charset=utf-8")
            return
        if path == "/sw.js":
            self._static(self._docs_dir / "sw.js", "application/javascript; charset=utf-8")
            return
        if path in ("/icon.svg", "/icon-192.png", "/icon-512.png"):
            suffix = Path(path).suffix
            content_type = "image/svg+xml" if suffix == ".svg" else "image/png"
            self._static(self._docs_dir / path.lstrip("/"), content_type)
            return
        if path == "/api/health":
            self._json(200, {"ok": True, "version": __version__})
            return
        if path == "/api/performance":
            if not self._board_ok():
                self._json(401, {"ok": False, "error": "unauthorized", "detail": "토큰 또는 허용된 출처가 필요합니다"})
                return
            try:
                period = _period_arg(_query(parsed.query, "period"))
                market = (_query(parsed.query, "market") or "us").strip().lower()
                if market not in ("us", "kr"):
                    raise ValueError("market 은 us 또는 kr 입니다")
                self._json(200, performance_view(self.app, period, market))
            except ValueError as exc:
                self._json(400, {"ok": False, "error": "bad-period", "detail": str(exc)})
            except Exception as exc:  # noqa: BLE001
                LOG.exception("성과판 조회 실패")
                self._json(500, {"ok": False, "error": "performance-failed", "detail": str(exc)})
            return
        if path in ("/api/status", "/api/board"):
            if not self._token_ok():
                self._json(401, {"ok": False, "error": "unauthorized", "detail": "X-Alpha-Token 헤더가 필요합니다"})
                return
            market = (_query(parsed.query, "market") or "us").strip().lower()
            try:
                if market == "kr":
                    self._json(200, self.app.kr_status())
                else:
                    self._json(200, self.app.status())
            except Exception as exc:  # noqa: BLE001
                LOG.exception("상태 조회 실패")
                self._json(500, {"ok": False, "error": "status-failed", "detail": str(exc)})
            return
        if path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._json(404, {"ok": False, "error": "not-found", "path": path})

    def do_POST(self) -> None:  # noqa: N802 - stdlib 시그니처
        path = urlparse(self.path).path
        if path not in ("/api/control", "/api/run-once", "/api/cashflow", "/api/cashflows"):
            self._json(404, {"ok": False, "error": "not-found", "path": path})
            return
        if path in ("/api/cashflow", "/api/cashflows"):
            if not self._board_ok():
                self._json(401, {"ok": False, "error": "unauthorized", "detail": "토큰 또는 허용된 출처가 필요합니다"})
                return
            payload = self._read_json()
            if payload is None:
                self._json(400, {"ok": False, "error": "bad-request", "detail": "JSON 본문을 읽을 수 없습니다"})
                return
            try:
                code, body = self.app.cashflow(payload)
            except Exception as exc:  # noqa: BLE001
                LOG.exception("입출금 기록 실패")
                code, body = 500, {"ok": False, "error": "cashflow-failed", "detail": str(exc)}
            self._json(code, body)
            return
        if not self._cors_ok():
            self._json(403, {"ok": False, "error": "bad-origin", "detail": "로컬 화면에서만 조작할 수 있습니다"})
            return
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if content_type not in ("application/json", ""):
            self._json(415, {"ok": False, "error": "unsupported-media-type", "detail": "application/json 로 보내세요"})
            return
        if not self._token_ok():
            self._json(401, {"ok": False, "error": "unauthorized", "detail": "X-Alpha-Token 헤더가 필요합니다"})
            return
        payload = self._read_json()
        if payload is None:
            self._json(400, {"ok": False, "error": "bad-request", "detail": "JSON 본문을 읽을 수 없습니다"})
            return
        try:
            if path == "/api/control":
                code, body = self.app.control(payload)
            else:
                code, body = self.app.run_once(payload)
        except Exception as exc:  # noqa: BLE001
            LOG.exception("웹 요청 실패 %s", path)
            code, body = 500, {"ok": False, "error": "internal", "detail": str(exc)}
        self._json(code, body)


def create_server(app: WebApp, host: str = "127.0.0.1", port: int = 8080) -> ThreadingHTTPServer:
    handler = type("AlphaShieldHandler", (_Handler,), {"app": app})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    server.app = app  # type: ignore[attr-defined]
    return server


def serve(app: WebApp, host: str = "127.0.0.1", port: int = 8080) -> None:
    """블로킹 서버. Ctrl+C 로 종료한다."""
    app.start_feed()
    server = create_server(app, host, port)
    bound_host, bound_port = server.server_address[:2]
    LOG.info("웹 대시보드: http://%s:%s (로컬 전용)", bound_host, bound_port)
    print(f"ALPHA SHIELD 웹 대시보드: http://{bound_host}:{bound_port}")
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("웹 대시보드를 종료합니다.")
    finally:
        server.shutdown()
        server.server_close()
        app.runner.stop()
        app.stop_feed()
