"""코스피 매매 엔진 (ALPHA_SHIELD KR) — 5분 사이클 · 2슬롯 · 정수 1주.

미국장 엔진(`engine/loop.py`)과 같은 전략 판단(진입·물타기·청산·신호·쿨다운)을 그대로 쓰고,
시장 규격만 한국장에 맞춘다.

- 세션: 09:00~15:20 KST · 신규 매수 09:05~15:10 · 선제 청산/점검 15:10~15:18
- 자금: 원화 동적 시드(버퍼 max(총자산 15%, 100,000원) → 2슬롯) · 주문은 `floor(금액/가격)` 정수 주
- 1주도 못 사는 종목은 건너뛰고 차순위 시그널 종목을 매수
- 발주 전 해당 종목의 미체결 주문을 확인·취소한다(국내주식 반대 방향 미체결 409 방지)
- 사용자가 토스 앱에서 직접 판 수량은 매 사이클 대조해 로컬 슬롯에서 정리한다(수동 매도 지원)

판단 우선순위: **킬 스위치 → 수동 매도 반영 → 매도(청산) → 매수(신규·물타기)**.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Callable, Mapping, Sequence

from ..calendar import KrSessionEvaluation, KrSessionGuard, MarketCalendar, StaticKrCalendar
from ..clock import Clock, KST, kst_date, now_kst, to_kst
from ..config import GuardsConfig, KrStrategyConfig
from ..guards.data import DataGuard
from ..indicators import (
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
from ..models import (
    ORDER_STATUS_PENDING,
    AccountState,
    Bar,
    CycleReport,
    OrderRequest,
    OrderResult,
    Position,
    PositionView,
    Quote,
)
from ..numeric import HUNDRED, ZERO, dec, pct4
from ..safety import AccountKillSwitch, DailyRiskGuard, HaltSwitch
from ..state.repo import Repo
from ..strategy.cooldown import REASON_STOP_LOSS_EOD, CooldownBook
from ..strategy.entry import EntryEvaluation, SymbolInputs, drawdown_from_high, evaluate_add, evaluate_entry
from ..strategy.crash import CrashExit, MarketCrash, evaluate_crash_exit
from ..strategy.exit import evaluate_exit, hold_days, preemptive_near_stop_pct, stop_loss_pct
from ..strategy.kr_sizing import KrAllocation, allocate_add, allocate_entries
from ..strategy.signals import SignalBook
from ..strategy.slots import free_slots
from ..reporting.performance import ensure_initial_deposit, sync_equity
from .alerts import Alerter, DecisionLog
from .loop import DEFAULT_FAST_INTERVAL_SECONDS, resolve_loop_interval
from .manual_sync import (
    apply_manual_adjustments,
    describe_mismatches,
    detect_manual_changes,
    recent_order_symbols,
)
from .reconcile import reconcile

LOG = logging.getLogger(__name__)

PURPOSE_BY_REASON = {
    "stop_loss": "s",
    "take_profit": "t",
    "time_exit": "x",
    "trailing_stop": "s",
    "eod_preemptive_stop": "s",
    "eod_preemptive_time_exit": "x",
    "panic-dump-exit": "s",
    "vwap-breakdown-exit": "s",
    "market-crash-tight-stop": "s",
}
STOP_FAMILY = ("stop_loss", "eod_preemptive_stop", "panic-dump-exit", "vwap-breakdown-exit", "market-crash-tight-stop")
KV_RECONCILE = "kr_reconcile_state"


class _KstClock:
    """기본 시계 — 한국장 판단은 KST 기준 시각으로 한다."""

    def now(self) -> datetime:
        return now_kst()


@dataclass(frozen=True)
class KrCycleInputs:
    """한 종목 판정에 쓴 입력·평가(로그·테스트용)."""

    inputs: Mapping[str, SymbolInputs]
    evaluations: Mapping[str, EntryEvaluation]


class KrEngine:
    def __init__(
        self,
        *,
        mode: str,
        strategy: KrStrategyConfig,
        guards_config: GuardsConfig,
        repo: Repo,
        broker,
        market_data,
        calendar: MarketCalendar | None = None,
        clock: Clock | None = None,
        halt_file: Path | None = None,
        alerter: Alerter | None = None,
        decision_log: DecisionLog | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.mode = mode
        self.strategy = strategy
        self.guards_config = guards_config
        self.repo = repo
        self.broker = broker
        self.market_data = market_data
        self.calendar = calendar or StaticKrCalendar()
        self.clock = clock or _KstClock()
        self.halt = HaltSwitch(halt_file if halt_file is not None else repo.database.path.parent / "halt.flag")
        self.alerter = alerter or Alerter(clock=lambda: self.clock.now())
        self.decision_log = decision_log or DecisionLog(None)
        self._sleep = sleep
        self.session_guard = KrSessionGuard(self.calendar, strategy.session)
        self.kill_switch = AccountKillSwitch(repo, guards_config.kill_switch)
        self.daily_risk = DailyRiskGuard(repo, replace(guards_config.risk, daily_loss_limit_pct=dec("2.5")))
        self.data_guard = DataGuard(guards_config.data)
        self.cooldown = CooldownBook(repo, strategy.exit.cooldown_seconds)
        self.signals = SignalBook(repo, strategy.entry.signal_redelivery_rsi_max)
        self._market_crash: MarketCrash | None = None
        self._market_crash_notified: date | None = None

    # ------------------------------------------------------------------ 사이클
    def run_cycle(self) -> CycleReport:
        now = self.clock.now()
        today = kst_date(now)
        session = self.session_guard.evaluate(now)
        if not session.is_open:
            return CycleReport(at=now, skipped=session.reason, currency="KRW")

        positions = {position.symbol: position for position in self.repo.positions()}
        symbols = sorted(set(self.strategy.universe.symbols) | set(positions))
        quotes: dict[str, Quote] = {}
        data_error: str | None = None
        try:
            quotes = dict(self.market_data.quotes(symbols))
            self.kill_switch.note_api_success(now)
        except Exception as exc:  # noqa: BLE001 - 시세 실패 -> 매수 보류
            data_error = str(exc)
            self.alerter.notify("error", "국내 시세 조회 실패 — 매수 보류", error=data_error)

        try:
            self.broker.update_prices({symbol: quote.last_price for symbol, quote in quotes.items()})
            account = self.broker.account()
        except Exception as exc:  # noqa: BLE001
            self.alerter.notify("error", "국내 계좌 조회 실패 — 이번 사이클 건너뜀", error=str(exc))
            return CycleReport(at=now, skipped="account-error", currency="KRW")

        equity, cash = account.equity_usd, account.cash_usd
        self._track_performance(equity, cash, today, now)
        self.repo.ensure_day_state(today, equity, now)

        manual_notes = self._sync_manual_positions(account, now, today, quotes)
        self._reconcile(account, today, now)
        positions = {position.symbol: position for position in self.repo.positions()}

        report = CycleReport(at=now, equity_usd=equity, cash_usd=cash, currency="KRW", notes=tuple(manual_notes))
        blocked: list[str] = []

        # 코스피 지수 급락(내장 가드) — 보유 손절선 축소와 매수 차단에 함께 쓴다.
        self._market_crash = self._kospi_crash_state(quotes, today, now)

        # ---------------------------------------------------------- (0) 킬 스위치
        kill_tripped = self._kill_switch_gate(now, today, equity, blocked)
        if kill_tripped and self.guards_config.kill_switch.halt_sells:
            return replace(report, blocked=tuple(dict.fromkeys(blocked)))

        # ---------------------------------------------------------- (1) 매도
        sells = self._process_exits(positions, quotes, session, now, today, blocked)
        report = replace(report, sells=tuple(sells))
        if any(result.is_filled for result in sells):
            try:
                account = self.broker.account()
                equity, cash = account.equity_usd, account.cash_usd
            except Exception as exc:  # noqa: BLE001
                LOG.warning("국내 매도 후 잔고 재조회 실패: %s", exc)

        # ---------------------------------------------------------- (2) 매수
        if kill_tripped:
            return replace(report, blocked=tuple(dict.fromkeys(blocked)))
        gate_reasons = self._buy_gate(now, session, today, data_error, blocked, equity=equity, quotes=quotes)
        if gate_reasons:
            blocked.extend(gate_reasons)
        else:
            buys = self._process_buys(positions, quotes, account, now, today, blocked)
            report = replace(report, buys=tuple(buys))

        report = replace(report, blocked=tuple(dict.fromkeys(blocked)))
        return report

    def run_forever(
        self,
        interval_seconds: int = 300,
        max_cycles: int | None = None,
        fast_interval_seconds: int = DEFAULT_FAST_INTERVAL_SECONDS,
    ) -> None:
        completed = 0
        fast_active = False
        while max_cycles is None or completed < max_cycles:
            report: CycleReport | None = None
            try:
                report = self.run_cycle()
            except Exception as exc:  # noqa: BLE001 - 한 사이클 실패가 봇을 죽이지 않게
                LOG.exception("국내 사이클 실패: %s", exc)
                self.alerter.notify("error", "국내 사이클 예외", error=str(exc))
            completed += 1
            if max_cycles is not None and completed >= max_cycles:
                break
            sleep_seconds = resolve_loop_interval(
                self,
                interval_seconds,
                fast_interval_seconds,
                skipped=report.skipped if report is not None else None,
            )
            now_fast = sleep_seconds < interval_seconds
            if now_fast != fast_active:
                fast_active = now_fast
                LOG.info(
                    "국내 감시 주기 전환: %s (%ss)",
                    "초고속 방어(보유 중)" if fast_active else "일반 스캔",
                    sleep_seconds,
                )
            self._sleep(sleep_seconds)

    # ------------------------------------------------------------- 성과·안전
    def _track_performance(self, equity: Decimal, cash: Decimal, today: date, now: datetime) -> None:
        if self.mode == "dry-run":
            return
        try:
            ensure_initial_deposit(
                self.repo, at=now, equity_usd=equity, tolerance=dec("100"), currency="KRW"
            )
            sync_equity(
                self.repo, now=now, equity_usd=equity, cash_usd=cash, mode=self.mode, currency="KRW"
            )
        except Exception as exc:  # noqa: BLE001 - 성과 기록 실패가 매매를 막지 않는다
            LOG.warning("국내 성과 기록 실패: %s", exc)

    def _kill_switch_gate(self, now: datetime, today: date, equity: Decimal, blocked: list[str]) -> bool:
        if self.kill_switch.auto_recover(now):
            self.alerter.notify("info", "국내 계좌 Kill Switch 자동 해제 — 30분 이상 API 정상 응답")
        if self.kill_switch.active:
            blocked.append(f"kill-switch:{self.kill_switch.reason()}")
            return True
        day = self.repo.day_state(today)
        equity_open = day.equity_open if day is not None else None
        if self.kill_switch.check_daily_loss(equity, equity_open, now, trade_date=today):
            blocked.append("kill-switch:daily-loss")
            self.alerter.notify("error", "국내 일손실 -4% 도달 — Safe Halt", equity=str(equity))
            return True
        if self.kill_switch.observe_equity(equity, now):
            blocked.append("kill-switch:max-drawdown")
            self.alerter.notify("error", "국내 계좌 MDD -12% 도달 — Safe Halt", equity=str(equity))
            return True
        return False

    def _reconcile(self, account: AccountState, today: date, now: datetime, force: bool = False) -> None:
        state = self.repo.kv_get_json(KV_RECONCILE)
        if not force and isinstance(state, dict) and state.get("date") == today.isoformat():
            return
        result = reconcile(self.repo.positions(), account.positions, self.guards_config.risk.reconcile_qty_tolerance)
        self.repo.kv_set_json(
            KV_RECONCILE,
            {"date": today.isoformat(), "ok": result.ok, "mismatches": list(result.mismatches), "at": now.isoformat()},
        )
        if not result.ok:
            self.alerter.notify("error", "국내 보유 수량 불일치 — 신규 매수 중단", mismatches=list(result.mismatches))

    def _mismatch_today(self, today: date) -> bool:
        state = self.repo.kv_get_json(KV_RECONCILE)
        return isinstance(state, dict) and state.get("date") == today.isoformat() and not state.get("ok", True)

    def _open_order_symbols(self) -> set[str] | None:
        getter = getattr(self.broker, "open_orders", None)
        if getter is None:
            return None
        try:
            orders = getter() or []
        except Exception as conv_exc:  # noqa: BLE001
            LOG.warning("국내 미체결 주문 조회 실패: %s", conv_exc)
            return None
        return {str(item.get("symbol") or "").upper() for item in orders if item.get("symbol")}

    def _sync_manual_positions(
        self, account: AccountState, now: datetime, today: date, quotes: Mapping[str, Quote]
    ) -> list[str]:
        """토스 앱 직접 매도 반영 — 슬롯 잠김·매도 거절 방지."""
        local = self.repo.positions()
        if not local:
            return []
        try:
            fresh = self.broker.account()
        except Exception as exc:  # noqa: BLE001
            LOG.warning("국내 수동 매도 대조용 잔고 재조회 실패: %s", exc)
            fresh = account
        changes = detect_manual_changes(local, fresh.positions, self.guards_config.risk.reconcile_qty_tolerance)
        if not changes:
            return []
        pending_local = {order.symbol for order in self.repo.pending_orders()}
        recent = recent_order_symbols(self.repo, now)
        open_remote = self._open_order_symbols()
        safe = [
            item
            for item in changes
            if item.symbol not in pending_local
            and item.symbol not in recent
            and (open_remote is None or item.symbol not in open_remote)
        ]
        notes: list[str] = []
        if safe:
            prices = {symbol: quote.last_price for symbol, quote in quotes.items()}
            notes = apply_manual_adjustments(self.repo, safe, now=now, today=today, mode=self.mode, prices=prices)
            for note in notes:
                self.alerter.notify("warn", f"수동 매도 감지 — {note}")
            for item in safe:
                # 수동 청산도 일반 청산과 같은 15분 재진입 쿨다운을 둔다.
                self.cooldown.block(item.symbol, now)
        remaining = describe_mismatches(self.repo.positions(), fresh.positions)
        if remaining:
            self.repo.kv_set_json(
                KV_RECONCILE,
                {"date": today.isoformat(), "ok": False, "mismatches": remaining, "at": now.isoformat()},
            )
            self.alerter.notify("error", "국내 브로커에만 있는 보유 — 신규 매수 중단", mismatches=remaining)
        return notes

    # ------------------------------------------------------------------ 매도
    def _process_exits(
        self,
        positions: Mapping[str, Position],
        quotes: Mapping[str, Quote],
        session: KrSessionEvaluation,
        now: datetime,
        today: date,
        blocked: list[str],
    ) -> list[OrderResult]:
        results: list[OrderResult] = []
        window = session.window
        for position in positions.values():
            quote = quotes.get(position.symbol)
            trading_days, calendar_days = hold_days(position, today, self.calendar)
            trail_high = self._trail_high(position.symbol)
            if quote is None or quote.last_price <= ZERO:
                # 가격을 모르면 시간청산만 시도한다.
                if trading_days >= self.strategy.exit.time_exit_trading_days:
                    results.append(self._sell(position, None, now, today, "time_exit_no_quote", blocked))
                continue
            evaluation = evaluate_exit(
                position,
                quote.last_price,
                self.strategy.exit,
                trading_days_held=trading_days,
                calendar_days_held=calendar_days,
                trail_high=trail_high,
                atr_pct=atr_pct(self._daily_bars(position.symbol), self.strategy.entry.atr_period),
                crash=self._crash_exit_for(position, quote.last_price),
            )
            reason = evaluation.reason
            if session.preemptive and window is not None and reason == "hold":
                # 15:10~15:18 선제 청산 — 손절선 0.5%p 이내로 붙었거나, 시간청산 만기면 오버나잇 대신 정리한다.
                near = preemptive_near_stop_pct(
                    position,
                    self.strategy.exit,
                    atr_pct(self._daily_bars(position.symbol), self.strategy.entry.atr_period),
                )
                pnl_pct = pct4((quote.last_price - position.avg_price) / position.avg_price * HUNDRED)
                if pnl_pct <= -near:
                    reason = "eod_preemptive_stop"
                elif trading_days >= self.strategy.exit.time_exit_trading_days:
                    reason = "eod_preemptive_time_exit"
            if evaluation.arm_trailing:
                self._set_trail_high(position.symbol, quote.last_price)
                blocked.append(f"{position.symbol}:trailing-armed")
                continue
            if trail_high is not None and quote.last_price > trail_high:
                self._set_trail_high(position.symbol, quote.last_price)
            if reason in ("hold", "trailing_hold", "trailing_armed"):
                continue
            if reason in ("stop_loss", "take_profit", "time_exit", "trailing_stop", "eod_preemptive_stop", "eod_preemptive_time_exit"):
                results.append(self._sell(position, quote.last_price, now, today, reason, blocked))
        return results

    def _sell(
        self,
        position: Position,
        last_price: Decimal | None,
        now: datetime,
        today: date,
        reason: str,
        blocked: list[str],
    ) -> OrderResult:
        qty = int(position.qty)
        if qty <= 0:
            blocked.append(f"{position.symbol}:qty-zero")
            return OrderResult(
                client_order_id=self._order_id(position.symbol, "s", today, now),
                status="REJECTED",
                error_code="qty-zero",
                message="보유 수량이 0 입니다",
            )
        self._cancel_open(position.symbol)
        request = OrderRequest(
            symbol=position.symbol,
            side="SELL",
            client_order_id=self._order_id(position.symbol, PURPOSE_BY_REASON.get(reason, "s"), today, now),
            qty=Decimal(qty),
            reason=reason,
            ref_price=last_price,
            currency="KRW",
        )
        result = self._execute(request, now)
        if result.is_filled:
            self.repo.delete_position(position.symbol)
            self._clear_trail(position.symbol)
            locked = position.first_entry_date == today or position.entry_at.date() == today
            if reason in STOP_FAMILY and self.strategy.exit.stop_loss_eod_cooldown:
                self.cooldown.block_until(position.symbol, datetime.combine(today, datetime.min.time(), tzinfo=KST).replace(hour=23, minute=59), REASON_STOP_LOSS_EOD)
            else:
                self.cooldown.block(position.symbol, now)
            if locked:
                LOG.info("국내 당일 청산 %s (%s)", position.symbol, reason)
            self.alerter.notify(
                "info",
                f"국내 청산 {position.symbol} {qty}주 — {reason}",
                price=None if last_price is None else str(last_price),
            )
        return result

    # ------------------------------------------------------------------ 매수
    def _buy_gate(
        self,
        now: datetime,
        session: KrSessionEvaluation,
        today: date,
        data_error: str | None,
        blocked: list[str],
        *,
        equity: Decimal = ZERO,
        quotes: Mapping[str, Quote] | None = None,
    ) -> list[str]:
        reasons: list[str] = []
        if data_error:
            reasons.append("data:quote-error")
        if not session.entry_allowed:
            reasons.append(f"session:{session.reason or 'entry-blocked'}")
        if self.halt.halted:
            reasons.append(f"halt:{self.halt.reason()}")
        if self.kill_switch.active:
            reasons.append(f"kill-switch:{self.kill_switch.reason()}")
        if self._mismatch_today(today):
            reasons.append("reconcile:mismatch")
        if equity > ZERO and not self.daily_risk.check(today, equity, now).allowed:
            reasons.append("risk:daily-loss-limit")
        if quotes and self._kospi_market_crash(quotes, today):
            reasons.append("market:kospi-crash")
        return reasons

    def _kospi_changes(self, quotes: Mapping[str, Quote], today: date) -> list[Decimal]:
        changes: list[Decimal] = []
        for symbol in self.strategy.universe.symbols:
            quote = quotes.get(symbol)
            if quote is None or quote.last_price <= ZERO:
                continue
            bars = self._daily_bars(symbol)
            _closes, chg = live_closes(bars, quote.last_price, today)
            if chg is not None:
                changes.append(chg)
        return changes

    def _kospi_market_crash(self, quotes: Mapping[str, Quote], today: date) -> bool:
        """코스피 10종목 내장 시장 가드 — 4종목 이상 시세 확보 시 평균 등락률 <= -2.0% 또는 과반(>=3종목) 동반 <= -2.5% 급락이면 매수 차단."""
        return self._kospi_crash_state(quotes, today, None).active

    def _kospi_crash_state(self, quotes: Mapping[str, Quote], today: date, now: datetime | None) -> MarketCrash:
        """코스피 급락 상태 — 미국 VIX 를 쓰지 않고 국장 종목 등락률만으로 판정한다."""
        cfg = self.strategy.exit
        if not cfg.crash_exit_enabled:
            return MarketCrash(active=False, index_symbol="KOSPI")
        changes = self._kospi_changes(quotes, today)
        active = False
        avg_change: Decimal | None = None
        reasons: list[str] = []
        if len(changes) >= 4:
            avg_change = sum(changes, ZERO) / Decimal(len(changes))
            severe = sum(1 for c in changes if c <= dec("-2.5"))
            if avg_change <= -abs(cfg.market_crash_index_pct):
                reasons.append("kospi-crash")
            if severe >= 3 and severe * 2 >= len(changes):
                reasons.append("kospi-broad-decline")
            active = bool(reasons)
        if active and now is not None and self._market_crash_notified != today:
            self._market_crash_notified = today
            self.alerter.notify(
                "error",
                "코스피 급락 감지 — 신규 매수 전면 차단 + 보유 손절 -3.0%로 축소",
                avg_change_pct=None if avg_change is None else str(avg_change),
                reasons=list(reasons),
            )
        if not active:
            self._market_crash_notified = None
        return MarketCrash(
            active=active, index_symbol="KOSPI", index_change_pct=avg_change, reasons=tuple(reasons)
        )

    def _crash_exit_for(self, position: Position, price: Decimal) -> CrashExit:
        return evaluate_crash_exit(
            self.strategy.exit,
            daily=self._daily_bars(position.symbol),
            intraday=self._intraday_bars(position.symbol),
            price=price,
            avg_price=position.avg_price,
            market_crash=bool(self._market_crash is not None and self._market_crash.active),
            auction_window=KR_AUCTION_WINDOW,
            bar_tz=KST,
            hod_filter=self.strategy.entry.hod_outlier_filter,
        )

    def _process_buys(
        self,
        positions: Mapping[str, Position],
        quotes: Mapping[str, Quote],
        account: AccountState,
        now: datetime,
        today: date,
        blocked: list[str],
    ) -> list[OrderResult]:
        equity, cash = account.equity_usd, account.cash_usd
        capital = self.strategy.capital
        plan = capital.sizing(equity)
        buffer = plan.buffer_krw
        spendable = cash - buffer
        if spendable < ZERO:
            spendable = ZERO
        results: list[OrderResult] = []

        # ---- 물타기 먼저 (보유 슬롯 안에서 한 번)
        budget = spendable
        crash_today = self._crash_symbols(today)
        for position in positions.values():
            if position.symbol in crash_today:
                blocked.append(f"{position.symbol}:add-abnormal-crash")
                continue
            quote = quotes.get(position.symbol)
            if quote is None:
                continue
            bars = self._daily_bars(position.symbol)
            closes, _chg = live_closes(bars, quote.last_price, today, bar_tz=KST)
            rsi2 = wilder_rsi(closes, self.strategy.entry.rsi_period) if closes else None
            atr = atr_pct(bars, self.strategy.entry.atr_period) if bars else None
            add_eval = evaluate_add(
                position,
                self.strategy.add,
                last_price=quote.last_price,
                rsi2=rsi2,
                atr_pct=atr,
                now=now,
            )
            if not add_eval.allowed:
                blocked.append(f"{position.symbol}:add-{add_eval.reason}")
                continue
            intraday = self._intraday_bars(position.symbol)
            reg_bars = today_regular_bars(
                intraday, session_date=today, open_hhmm="09:00", close_hhmm="15:30", bar_tz=KST
            )
            hod = robust_intraday_high(reg_bars, enabled=self.strategy.entry.hod_outlier_filter)
            if hod is not None and quote.last_price > hod:
                hod = quote.last_price
            if atr is not None and atr > ZERO and hod is not None:
                dd = drawdown_from_high(quote.last_price, hod)
                if dd <= -(atr * self.strategy.entry.crash_atr_multiple):
                    self._note_crash(position.symbol, today)
                    crash_today.add(position.symbol)
                    blocked.append(f"{position.symbol}:add-abnormal-crash")
                    continue
            rvol, surge = volume_metrics(
                bars, intraday, quote.last_price, auction_window=KR_AUCTION_WINDOW, bar_tz=KST
            )
            if (
                rvol is not None
                and surge is not None
                and rvol >= self.strategy.entry.volume_dump_block_multiple
                and surge < ZERO
            ):
                blocked.append(f"{position.symbol}:add-volume-dump-block")
                continue
            allocation = allocate_add(
                symbol=position.symbol,
                price=quote.last_price,
                position_qty=position.qty,
                position_avg=position.avg_price,
                plan=plan,
                budget_krw=budget,
                spendable_krw=spendable,
            )
            if not allocation.tradable:
                blocked.append(f"{position.symbol}:add-{allocation.reason}")
                continue
            self._cancel_open(position.symbol)
            request = OrderRequest(
                symbol=position.symbol,
                side="BUY",
                client_order_id=self._order_id(position.symbol, "a", today, now),
                qty=Decimal(allocation.qty),
                reason="add",
                ref_price=quote.last_price,
                currency="KRW",
            )
            result = self._execute(request, now)
            results.append(result)
            if result.is_filled:
                budget -= allocation.amount_krw
                spendable -= allocation.amount_krw
                self._apply_add(position, result, now)

        # ---- 신규 진입: 점수 순위 → 정수 주 배분
        free = free_slots(capital.slots, list(positions.values()))
        if free <= 0:
            return results
        candidates: list[tuple[str, Decimal, EntryEvaluation]] = []
        rsi_map: dict[str, Decimal | None] = {}
        for symbol in self.strategy.universe.symbols:
            if symbol in positions:
                continue
            if symbol in crash_today:
                blocked.append(f"{symbol}:abnormal-crash")
                continue
            quote = quotes.get(symbol)
            bars = self._daily_bars(symbol)
            guard = self.data_guard.check(symbol, quote, bars, now, sma_period=self.strategy.entry.sma_period)
            if not guard.allowed:
                blocked.append(f"{symbol}:{guard.reason}")
                continue
            if self.cooldown.is_blocked(symbol, now):
                blocked.append(f"{symbol}:cooldown")
                continue
            snapshot = self._build_inputs(symbol, quote, bars)
            rsi_map[symbol] = snapshot.rsi2
            evaluation = evaluate_entry(snapshot, self.strategy.entry, self.strategy.universe)
            if evaluation.abnormal_crash:
                self._note_crash(symbol, today)
            if not evaluation.allowed:
                blocked.append(f"{symbol}:{evaluation.reason}")
                continue
            self.signals.publish(symbol, now, self.strategy.entry.signal_ttl_seconds, evaluation.score, evaluation.threshold_pct)
            candidates.append((symbol, quote.last_price, evaluation))

        breakout_syms = {symbol for symbol, _price, ev in candidates if ev.entry_mode == "breakout"}
        self.signals.housekeeping(now, rsi_map, breakout_symbols=breakout_syms)
        valid = {record.symbol for record in self.signals.valid(now)}
        candidates = [item for item in candidates if item[0] in valid]
        candidates.sort(key=lambda item: (item[2].score, item[0]), reverse=True)
        mode_by_symbol = {symbol: ev.entry_mode for symbol, _price, ev in candidates}

        ranked = [(symbol, price) for symbol, price, _evaluation in candidates]
        entry_plan = allocate_entries(
            ranked,
            plan=plan,
            budget_krw=spendable,
            spendable_krw=spendable,
            free_slots=free,
            entry_modes=mode_by_symbol,
        )
        for item in entry_plan.skipped:
            blocked.append(f"{item.symbol}:{item.reason}")
        for allocation in entry_plan.buys:
            self._cancel_open(allocation.symbol)
            entry_mode = mode_by_symbol.get(allocation.symbol, "pullback")
            request = OrderRequest(
                symbol=allocation.symbol,
                side="BUY",
                client_order_id=self._order_id(allocation.symbol, "b", today, now),
                qty=Decimal(allocation.qty),
                reason="breakout" if entry_mode == "breakout" else "entry",
                ref_price=allocation.price,
                currency="KRW",
            )
            result = self._execute(request, now)
            results.append(result)
            if result.is_filled:
                self._open_position(allocation, result, now, today, entry_mode=entry_mode)
                for record in self.repo.signals("PENDING"):
                    if record.symbol == allocation.symbol:
                        self.signals.consume(record.id)
        return results

    # ------------------------------------------------------------------ 판정 입력
    def _daily_bars(self, symbol: str) -> list[Bar]:
        try:
            return list(self.market_data.daily_bars(symbol, count=250))
        except Exception as exc:  # noqa: BLE001 - 일봉 실패는 데이터 가드가 막는다
            LOG.warning("국내 일봉 조회 실패 %s: %s", symbol, exc)
            return []

    def _intraday_bars(self, symbol: str) -> list[Bar]:
        try:
            return list(self.market_data.intraday_bars(symbol, minutes=400))
        except Exception as exc:  # noqa: BLE001
            LOG.warning("국내 분봉 조회 실패 %s: %s", symbol, exc)
            return []

    def _rsi2(self, bars: Sequence[Bar]) -> Decimal | None:
        closes = [bar.close for bar in bars]
        return wilder_rsi(closes, self.strategy.entry.rsi_period) if closes else None

    def _build_inputs(self, symbol: str, quote: Quote, bars: Sequence[Bar]) -> SymbolInputs:
        bar_day = kst_date(quote.timestamp) if quote.timestamp is not None else None
        closes, daily_change_pct = live_closes(bars, quote.last_price, bar_day, bar_tz=KST)
        intraday = self._intraday_bars(symbol)
        reg_bars = today_regular_bars(
            intraday, session_date=bar_day, open_hhmm="09:00", close_hhmm="15:30", bar_tz=KST
        )
        hod = robust_intraday_high(reg_bars, enabled=self.strategy.entry.hod_outlier_filter) if reg_bars else None
        if hod is None or hod < quote.last_price:
            hod = quote.last_price
        vwap = session_vwap(reg_bars)
        rvol, surge_pct = volume_metrics(
            bars, intraday, quote.last_price, auction_window=KR_AUCTION_WINDOW, bar_tz=KST
        )
        return SymbolInputs(
            symbol=symbol,
            last_price=quote.last_price,
            hod=hod,
            rsi2=wilder_rsi(closes, self.strategy.entry.rsi_period) if closes else None,
            atr_pct=atr_pct(bars, self.strategy.entry.atr_period) if bars else None,
            sma200=sma(closes, self.strategy.entry.sma_period) if closes else None,
            quote_time=quote.timestamp,
            rvol=rvol,
            surge_pct=surge_pct,
            daily_change_pct=daily_change_pct,
            vwap=vwap,
        )

    # ------------------------------------------------------------------ 원장
    def _open_position(
        self,
        allocation: KrAllocation,
        result: OrderResult,
        now: datetime,
        today: date,
        *,
        entry_mode: str = "pullback",
    ) -> None:
        price = result.avg_price or allocation.price
        qty = result.filled_qty
        # 국장은 미국 VIX 를 쓰지 않는다 — 목표 익절은 국장 전용 고정값(기본 +5.0%).
        kr_target = self.strategy.exit.kr_take_profit_pct
        position = Position(
            symbol=allocation.symbol,
            qty=qty,
            avg_price=price,
            entry_at=now,
            first_entry_date=today,
            entry_vix=None,
            tp_target_pct=kr_target,
            entry_mode=entry_mode,
        )
        self.repo.save_position(position)
        self._clear_trail(allocation.symbol)

    def _apply_add(self, position: Position, result: OrderResult, now: datetime) -> None:
        price = result.avg_price or position.avg_price
        qty = result.filled_qty
        total_qty = position.qty + qty
        avg = (position.qty * position.avg_price + qty * price) / total_qty if total_qty > ZERO else price
        self.repo.save_position(
            replace(position, qty=total_qty, avg_price=avg, add_count=position.add_count + 1, last_add_at=now)
        )
        self.alerter.notify("info", f"국내 물타기 {position.symbol} {int(qty)}주 @ {price}", add_count=position.add_count + 1)

    # ------------------------------------------------------------ 쿨다운·크래시
    def _crash_symbols(self, today: date) -> set[str]:
        value = self.repo.kv_get_json("kr_crash_guard")
        if not isinstance(value, dict) or value.get("date") != today.isoformat():
            return set()
        return set(value.get("symbols") or [])

    def _note_crash(self, symbol: str, today: date) -> None:
        symbols = self._crash_symbols(today)
        symbols.add(symbol)
        self.repo.kv_set_json("kr_crash_guard", {"date": today.isoformat(), "symbols": sorted(symbols)})

    def _trail_high(self, symbol: str) -> Decimal | None:
        value = self.repo.kv_get(f"trail_high:{symbol}")
        return None if not value else dec(value)

    def _set_trail_high(self, symbol: str, high: Decimal) -> None:
        current = self._trail_high(symbol)
        if current is None or high > current:
            self.repo.kv_set(f"trail_high:{symbol}", str(high))

    def _clear_trail(self, symbol: str) -> None:
        self.repo.kv_set(f"trail_high:{symbol}", "")

    # ------------------------------------------------------------------ 주문 실행
    def _cancel_open(self, symbol: str) -> None:
        canceler = getattr(self.broker, "cancel_open_orders", None)
        if canceler is None:
            return
        try:
            canceled = canceler(symbol)
        except Exception as exc:  # noqa: BLE001 - 취소 실패는 발주에서 409 로 드러난다
            LOG.warning("국내 미체결 취소 실패 %s: %s", symbol, exc)
            return
        if canceled:
            LOG.info("국내 미체결 취소 %s: %s", symbol, canceled)

    def _execute(self, request: OrderRequest, now: datetime) -> OrderResult:
        try:
            result = self.broker.place_order(request)
        except Exception as exc:  # noqa: BLE001
            LOG.exception("국내 주문 실패 %s", request.symbol)
            self.alerter.notify("error", f"국내 주문 실패 {request.symbol}", error=str(exc))
            result = OrderResult(
                client_order_id=request.client_order_id,
                status="REJECTED",
                error_code="broker-error",
                message=str(exc),
                filled_at=now,
            )
        if not result.symbol:
            result = replace(result, symbol=request.symbol)
        self.repo.record_order(request, result, mode=self.mode, created_at=now)
        return result

    def _order_id(self, symbol: str, purpose: str, today: date, now: datetime) -> str:
        return f"as-{self.mode}-{symbol}-{purpose}{now.strftime('%H%M%S')}"[:36]

    def status(self) -> dict[str, object]:
        """현재 상태 요약 (CLI --status·웹)."""
        now = self.clock.now()
        today = kst_date(now)
        session = self.session_guard.evaluate(now)
        day = self.repo.day_state(today)
        return {
            "market": "KR",
            "mode": self.mode,
            "now_kst": to_kst(now).strftime("%Y-%m-%d %H:%M:%S KST"),
            "session": session.to_dict(),
            "positions": [
                {
                    "symbol": position.symbol,
                    "name": self.strategy.name(position.symbol),
                    "qty": str(position.qty),
                    "avg_price": str(position.avg_price),
                    "stop_pct": str(
                        stop_loss_pct(
                            position,
                            self.strategy.exit,
                            atr_pct(self._daily_bars(position.symbol), self.strategy.entry.atr_period),
                        )
                    ),
                }
                for position in self.repo.positions()
            ],
            "day": None if day is None else {"trade_date": day.trade_date.isoformat(), "equity_open": str(day.equity_open)},
            "kill_switch": self.kill_switch.describe(),
            "halted": self.halt.halted,
        }
