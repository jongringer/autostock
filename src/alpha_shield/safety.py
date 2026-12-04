"""이중 안전 잠금 · 주문 폭주·일일 손실 방어 · 계좌 단위 Kill Switch(Safe Halt).

실주문은 아래 두 조건이 **모두** 참일 때만 허용된다.
  1) 환경변수 `LIVE_ORDERS=true`
  2) `state/ARMED` 파일 존재

계좌 Kill Switch(v3.3)는 다음 중 하나로 발동하며, 발동 시 신규 주문(매수·매도)을 전면 정지한다.
  - 일일 손실(실현+미실현) -4.0% 도달
  - 누적 최고 자산(MDD) 대비 -12.0% 돌파
  - 5분 내 동일 종목·방향 중복 주문 시도
  - 최근 5분 안에 API 6회 오류(그 사이 성공 응답이 없을 때) — 30분 이상 정상 응답이 이어지면 자동 해제
  - 장부·실잔고 불일치 감지
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Mapping, Sequence

from .config import KillSwitchConfig, RiskConfig
from .models import GuardDecision
from .numeric import HUNDRED, ZERO, dec
from .state.repo import Repo


class LiveOrdersDisabled(RuntimeError):
    """이중 잠금이 풀리지 않은 상태에서 실주문을 시도했다."""


class LiveOrdersEnabledButNotArmed(LiveOrdersDisabled):
    pass


class SafetyLock:
    def __init__(self, env_enabled: bool, armed_file: Path | str) -> None:
        self.env_enabled = bool(env_enabled)
        self.armed_file = Path(armed_file)

    @property
    def armed(self) -> bool:
        return self.armed_file.exists()

    @property
    def live_allowed(self) -> bool:
        return self.env_enabled and self.armed

    def assert_live(self) -> None:
        if not self.env_enabled:
            raise LiveOrdersDisabled(
                "LIVE_ORDERS=true 가 아닙니다. 실주문은 환경변수 LIVE_ORDERS=true 와 "
                f"{self.armed_file} 파일이 모두 있어야 합니다."
            )
        if not self.armed:
            raise LiveOrdersEnabledButNotArmed(
                f"{self.armed_file} 파일이 없습니다. 실주문하려면 `touch {self.armed_file}` 후 다시 시작하세요."
            )

    def describe(self) -> dict[str, bool]:
        return {"live_orders_env": self.env_enabled, "armed_file": self.armed, "live_allowed": self.live_allowed}


class HaltSwitch:
    """수동 킬스위치 — `state/halt.flag` 가 있으면 신규 매수 정지(청산은 허용)."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    @property
    def halted(self) -> bool:
        return self.path.exists()

    def reason(self) -> str:
        try:
            return self.path.read_text(encoding="utf-8").strip() or "halt.flag"
        except OSError:
            return "halt.flag"


SYNTHETIC_ORDER_REASONS = frozenset({"device-sync", "manual-close", "manual-close-partial"})


class OrderRateGuard:
    """어뷰징 방지 — 1분 내 주문 6건 초과, 동일 종목·방향 60초 내 중복 차단."""

    def __init__(self, repo: Repo, config: RiskConfig) -> None:
        self.repo = repo
        self.config = config

    def check(self, symbol: str, side: str, now: datetime) -> GuardDecision:
        minute_ago = now - timedelta(seconds=60)
        recent_minute = [
            record
            for record in self.repo.orders_since(minute_ago)
            if record.reason not in SYNTHETIC_ORDER_REASONS
        ]
        count = len(recent_minute)
        if count >= self.config.max_orders_per_minute:
            return GuardDecision.block("order-rate-limit", orders_last_minute=count)
        window_start = now - timedelta(seconds=self.config.duplicate_order_window_seconds)
        for record in self.repo.orders_since(window_start):
            if record.reason in SYNTHETIC_ORDER_REASONS:
                continue
            if record.symbol == symbol and record.side == side and record.status not in ("REJECTED", "CANCELED"):
                return GuardDecision.block("duplicate-order", existing=record.client_order_id)
        return GuardDecision.ok(orders_last_minute=count)


class DailyRiskGuard:
    """당일 자산 -4% 도달 시 그날 신규 매수 정지 (Kill Switch 이전의 1차 방벽)."""

    def __init__(self, repo: Repo, config: RiskConfig) -> None:
        self.repo = repo
        self.config = config

    def check(self, trade_date, equity, now: datetime) -> GuardDecision:
        state = self.repo.ensure_day_state(trade_date, equity, now)
        if state.buys_halted_reason:
            return GuardDecision.block(state.buys_halted_reason)
        base_open = self.repo.effective_day_open(trade_date, state.equity_open)
        if base_open is None or base_open <= ZERO:
            return GuardDecision.ok()
        drawdown = (equity - base_open) / base_open * HUNDRED
        if drawdown <= -self.config.daily_loss_limit_pct:
            self.repo.halt_buys(trade_date, "daily-loss-limit", now)
            return GuardDecision.block(
                "daily-loss-limit",
                equity_open=str(base_open),
                equity_now=str(equity),
                drawdown_pct=str(drawdown),
            )
        return GuardDecision.ok(drawdown_pct=str(drawdown))


KV_KILL_SWITCH = "kill_switch"
KV_EQUITY_PEAK = "equity_peak"
KV_EQUITY_PEAK_FLOW = "equity_peak_flow"
KV_MDD = "mdd_state"
KV_API_ERRORS = "api_error_streak"
KV_API_ERROR_TIMES = "api_error_times"
KV_API_LAST_ERROR_AT = "api_error_last_at"
KV_API_LAST_SUCCESS_AT = "api_last_success_at"
KV_KILL_SWITCH_RECOVERY = "kill_switch_recovery"


class AccountKillSwitch:
    """계좌 단위 Kill Switch — 발동하면 신규 주문을 전면 정지한다(Safe Halt)."""

    def __init__(self, repo: Repo, config: KillSwitchConfig) -> None:
        self.repo = repo
        self.config = config

    # ------------------------------------------------------------------ 상태
    def state(self) -> dict[str, object]:
        value = self.repo.kv_get_json(KV_KILL_SWITCH)
        return value if isinstance(value, dict) else {"active": False}

    @property
    def active(self) -> bool:
        return bool(self.state().get("active"))

    def reason(self) -> str:
        return str(self.state().get("reason") or "")

    def detail(self) -> Mapping[str, object]:
        value = self.state().get("detail")
        return value if isinstance(value, Mapping) else {}

    def tripped_at(self) -> str | None:
        value = self.state().get("at")
        return None if value is None else str(value)

    def trip(self, reason: str, now: datetime, detail: Mapping[str, object] | None = None) -> bool:
        """발동. 이미 발동 중이면 False (알림 중복 방지)."""
        if self.active:
            return False
        self.repo.kv_set_json(
            KV_KILL_SWITCH,
            {
                "active": True,
                "reason": reason,
                "at": now.isoformat(),
                "detail": dict(detail or {}),
            },
        )
        return True

    def reset(self, now: datetime) -> None:
        self.repo.kv_set_json(
            KV_KILL_SWITCH, {"active": False, "reason": "", "at": None, "reset_at": now.isoformat()}
        )
        # 연속 오류 횟수도 같이 지운다. 남겨 두면 해제 직후 한 번만 더 실패해도
        # 기준(기본 6회)을 넘겨 곧바로 다시 Safe Halt 가 걸린다.
        self.repo.kv_set(KV_API_ERRORS, "0")
        self.repo.kv_set_json(KV_API_ERROR_TIMES, [])

    # ------------------------------------------------------------------ 점검
    def check_daily_loss(self, equity, equity_open, now: datetime, *, trade_date=None) -> bool:
        base_open = self.repo.effective_day_open(trade_date, equity_open) if trade_date is not None else equity_open
        if base_open is None or base_open <= ZERO:
            return False
        pct = (equity - base_open) / base_open * HUNDRED
        if pct <= -self.config.daily_loss_pct:
            return self.trip(
                "daily-loss",
                now,
                {"equity_open": str(base_open), "equity": str(equity), "pct": str(pct)},
            )
        return False

    def observe_equity(self, equity, now: datetime) -> bool:
        """입출금 변동을 보정한 최고 자산을 갱신하고 누적 MDD 를 점검한다."""
        ext_flow = self.repo.external_net_cashflow()
        raw_peak = self.repo.kv_get(KV_EQUITY_PEAK)
        raw_peak_flow = self.repo.kv_get(KV_EQUITY_PEAK_FLOW)
        if raw_peak is None:
            peak = equity
            peak_flow = ext_flow
            self.repo.kv_set(KV_EQUITY_PEAK, str(peak))
            self.repo.kv_set(KV_EQUITY_PEAK_FLOW, str(peak_flow))
        else:
            peak = dec(raw_peak)
            if raw_peak_flow is None:
                peak_flow = ext_flow
                self.repo.kv_set(KV_EQUITY_PEAK_FLOW, str(peak_flow))
            else:
                peak_flow = dec(raw_peak_flow)
        effective_peak = peak + (ext_flow - peak_flow)
        if equity > effective_peak:
            effective_peak = equity
            self.repo.kv_set(KV_EQUITY_PEAK, str(equity))
            self.repo.kv_set(KV_EQUITY_PEAK_FLOW, str(ext_flow))
        mdd = ((equity - effective_peak) / effective_peak * HUNDRED) if effective_peak > ZERO else ZERO
        self.repo.kv_set_json(
            KV_MDD, {"peak": str(effective_peak), "equity": str(equity), "mdd_pct": str(mdd), "at": now.isoformat()}
        )
        if effective_peak > ZERO and mdd <= -self.config.mdd_pct:
            return self.trip(
                "max-drawdown", now, {"peak": str(effective_peak), "equity": str(equity), "mdd_pct": str(mdd)}
            )
        return False

    def mdd_pct(self) -> str | None:
        value = self.repo.kv_get_json(KV_MDD)
        return None if not isinstance(value, dict) else str(value.get("mdd_pct"))

    def peak_equity(self) -> str | None:
        value = self.repo.kv_get_json(KV_MDD)
        return None if not isinstance(value, dict) else str(value.get("peak"))

    # ------------------------------------------------------------------ API 오류
    def api_error_streak(self) -> int:
        raw = self.repo.kv_get(KV_API_ERRORS, "0")
        try:
            return int(raw or "0")
        except ValueError:
            return 0

    def api_error_times(self, now: datetime | None = None) -> list[datetime]:
        """최근 `api_error_window_seconds` 안의 API 오류 시각(오래된 순)."""
        raw = self.repo.kv_get_json(KV_API_ERROR_TIMES)
        times: list[datetime] = []
        if isinstance(raw, list):
            for item in raw:
                try:
                    times.append(datetime.fromisoformat(str(item)))
                except ValueError:
                    continue
        if now is not None:
            cutoff = now - timedelta(seconds=self.config.api_error_window_seconds)
            times = [stamp for stamp in times if stamp >= cutoff]
        return sorted(times)

    def note_api_error(self, now: datetime) -> bool:
        """API 오류 1회 기록 — 최근 창(기본 5분) 안에서 기준 횟수(6회)를 넘을 때만 발동한다.

        단순 '연속 6회'는 10초 루프에서 약 1분 장애로도 발동해 밤새 매수가 잠겼다.
        오류가 창 밖으로 밀려나거나 성공 응답이 한 번이라도 오면 연속이 끊긴 것으로 본다.
        """
        window = timedelta(seconds=self.config.api_error_window_seconds)
        times = self.api_error_times(now)
        times.append(now)
        times = sorted(stamp for stamp in times if stamp >= now - window)
        self.repo.kv_set_json(KV_API_ERROR_TIMES, [stamp.isoformat() for stamp in times])
        self.repo.kv_set(KV_API_ERRORS, str(len(times)))
        self.repo.kv_set(KV_API_LAST_ERROR_AT, now.isoformat())
        if len(times) >= self.config.api_error_threshold:
            return self.trip(
                "api-errors",
                now,
                {
                    "streak": len(times),
                    "window_seconds": self.config.api_error_window_seconds,
                    "first_at": times[0].isoformat(),
                },
            )
        return False

    def note_api_success(self, now: datetime | None = None) -> None:
        """정상 응답 1회 — 연속 오류를 끊고 마지막 정상 시각을 남긴다(자동 해제 판정 근거)."""
        if now is not None:
            self.repo.kv_set(KV_API_LAST_SUCCESS_AT, now.isoformat())
        if self.api_error_streak() or self.api_error_times():
            self.repo.kv_set(KV_API_ERRORS, "0")
            self.repo.kv_set_json(KV_API_ERROR_TIMES, [])

    def last_recovery(self) -> Mapping[str, object] | None:
        value = self.repo.kv_get_json(KV_KILL_SWITCH_RECOVERY)
        return value if isinstance(value, Mapping) else None

    def auto_recover(self, now: datetime) -> bool:
        """`api-errors` Safe Halt 자동 해제 — 30분 이상 오류 없이 정상 응답이 이어질 때만.

        - 토큰 무효·계좌 오류처럼 계속 실패하면 `last_success` 가 갱신되지 않아 풀리지 않는다(fail-closed).
        - 일손실·MDD·불일치·중복주문으로 걸린 잠금은 사람이 원인을 확인해야 하므로 대상이 아니다.
        """
        state = self.state()
        if not state.get("active") or str(state.get("reason") or "") != "api-errors":
            return False
        last_error_raw = self.repo.kv_get(KV_API_LAST_ERROR_AT)
        last_success_raw = self.repo.kv_get(KV_API_LAST_SUCCESS_AT)
        if not last_error_raw or not last_success_raw:
            return False
        try:
            last_error = datetime.fromisoformat(last_error_raw)
            last_success = datetime.fromisoformat(last_success_raw)
        except ValueError:
            return False
        if last_success <= last_error:
            return False  # 오류 이후 정상 응답이 아직 없다
        quiet = now - last_error
        if quiet < timedelta(minutes=self.config.api_error_recovery_minutes):
            return False  # 무오류 시간 미충족
        if now - last_success > timedelta(seconds=max(self.config.api_error_window_seconds, 60)):
            return False  # 정상 응답이 끊겼다 — 장애가 계속되는 중일 수 있다
        self.repo.kv_set_json(
            KV_KILL_SWITCH_RECOVERY,
            {
                "at": now.isoformat(),
                "reason": "api-errors",
                "last_error_at": last_error.isoformat(),
                "last_success_at": last_success.isoformat(),
                "quiet_minutes": int(quiet.total_seconds() // 60),
            },
        )
        self.reset(now)
        return True

    # ------------------------------------------------------------------ 중복·불일치
    def note_order_attempt(self, symbol: str, side: str, now: datetime) -> GuardDecision:
        """5분 내 동일 종목·방향 주문 시도 → Safe Halt (장부 동기화 레코드는 제외)."""
        window_start = now - timedelta(seconds=self.config.duplicate_window_seconds)
        for record in self.repo.orders_since(window_start):
            if record.reason in SYNTHETIC_ORDER_REASONS:
                continue
            if record.symbol != symbol or record.side != side:
                continue
            if record.status in ("REJECTED", "CANCELED"):
                continue
            if record.created_at > window_start:
                tripped = self.trip(
                    "duplicate-order",
                    now,
                    {"symbol": symbol, "side": side, "existing": record.client_order_id},
                )
                if tripped:
                    return GuardDecision.block("kill-switch:duplicate-order", existing=record.client_order_id)
        return GuardDecision.ok()

    def check_mismatch(self, mismatches: Sequence[str] | None, now: datetime) -> bool:
        if not self.config.halt_on_mismatch:
            return False
        if mismatches:
            return self.trip("book-mismatch", now, {"mismatches": list(mismatches)[:6]})
        return False

    def describe(self) -> dict[str, object]:
        state = self.state()
        times = self.api_error_times()
        return {
            "active": bool(state.get("active")),
            "reason": state.get("reason") or "",
            "at": state.get("at"),
            "detail": state.get("detail") or {},
            "api_error_streak": self.api_error_streak(),
            "api_error_window_seconds": self.config.api_error_window_seconds,
            "api_error_first_at": None if not times else times[0].isoformat(),
            "api_last_error_at": self.repo.kv_get(KV_API_LAST_ERROR_AT),
            "api_last_success_at": self.repo.kv_get(KV_API_LAST_SUCCESS_AT),
            "auto_recovery_minutes": self.config.api_error_recovery_minutes,
            "last_recovery": self.repo.kv_get_json(KV_KILL_SWITCH_RECOVERY),
            "peak_equity": self.peak_equity(),
            "mdd_pct": self.mdd_pct(),
        }
