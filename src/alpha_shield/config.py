"""설정 로딩·검증 (fail-fast).

YAML 은 사람이 읽고 고치는 파일이므로, 숫자는 전부 `dec()` 를 거쳐 Decimal 로 바꾼다.
잘못된 설정은 기동 시점에 `ConfigError` 로 멈춘다 — 장중에 발견하지 않도록.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import yaml

from .numeric import ZERO, dec, int_down, round_to, won

DEFAULT_ROOT = Path(__file__).resolve().parents[2]
VALID_MODES = ("dry-run", "dry_run", "paper", "live")
VALID_CAPITAL_PLANS = ("A", "B")
VALID_SIZING_MODES = ("dynamic_proportional", "tiered")
VALID_SETTLEMENTS = ("cash", "margin")
VALID_MARKETS = ("US", "KR")
CURRENCY_BY_MARKET = {"US": "USD", "KR": "KRW"}


def _usd(value: dec) -> str:
    """$75.00 처럼 소수 2자리로 표시(정수면 소수점 생략)."""
    text = f"{value:.2f}"
    return text[:-3] if text.endswith(".00") else text


def _krw(value: dec) -> str:
    """1,000,000원 처럼 천 단위 쉼표로 표시."""
    return f"{int(value.quantize(dec(1))):,}"


class ConfigError(ValueError):
    """설정 파일 오류."""


def _require(mapping: Mapping[str, Any], key: str, path: str) -> Any:
    if key not in mapping:
        raise ConfigError(f"{path}: 필수 키 '{key}' 가 없습니다")
    return mapping[key]


def _num(mapping: Mapping[str, Any], key: str, path: str) -> Any:
    return dec(_require(mapping, key, path))


def _bool(mapping: Mapping[str, Any], key: str, default: bool) -> bool:
    value = mapping.get(key, default)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y", "on")
    return bool(value)


@dataclass(frozen=True)
class Universe:
    weights: Mapping[str, dec]

    @property
    def symbols(self) -> tuple[str, ...]:
        return tuple(self.weights)

    def alpha(self, symbol: str) -> dec:
        return self.weights.get(symbol, dec(0))

    def __len__(self) -> int:
        return len(self.weights)


@dataclass(frozen=True)
class CapitalTier:
    """자산 구간 하나의 1회 진입 금액과 종목 상한."""

    max_equity_usd: dec | None  # None = 마지막(무한) 구간
    entry_usd: dec
    symbol_cap_usd: dec


@dataclass(frozen=True)
class SizingPlan:
    """한 사이클의 자금 배분 — 1차 매수 / 물타기 / 돌파(80%) / 종목 상한과 그 근거."""

    mode: str
    buffer_usd: dec
    usable_usd: dec
    slot_cap_usd: dec
    entry_usd: dec
    add_usd: dec
    symbol_cap_usd: dec
    breakout_entry_usd: dec = ZERO


def dynamic_plan(equity: dec, capital: "CapitalConfig") -> SizingPlan:
    """동적 시드(D1) — 계좌 총자산에서 매 사이클 비례 계산한다.

    안전 버퍼 = max(총자산 x 15%, $55) · 운용 가능 = 총자산 - 버퍼 · 슬롯 한도(2슬롯) = 운용 가능 / 2
    1차 매수 = 슬롯 한도 x 50% · 물타기 = 슬롯 한도 x 50% (소수 2자리 반올림)

    $380  -> 버퍼 57.00 · 운용 323.00 · 슬롯 161.50 · 1차 80.75 · 물타기 80.75
    $1,000 -> 버퍼 150.00 · 운용 850.00 · 슬롯 425.00 · 1차 212.50 · 물타기 212.50
    $5,000 -> 버퍼 750.00 · 운용 4,250.00 · 슬롯 2,125.00 · 1차 1,062.50 · 물타기 1,062.50
    """
    total = equity if equity > ZERO else ZERO
    buffer = max(round_to(total * capital.cash_buffer_pct, 2), capital.cash_buffer_min_usd)
    usable = total - buffer
    if usable < ZERO:
        usable = ZERO
    slot_cap = round_to(usable / capital.slots, 2)
    entry = round_to(slot_cap * capital.dynamic_entry_ratio, 2)
    add = round_to(slot_cap * (1 - capital.dynamic_entry_ratio), 2)
    breakout_entry = round_to(slot_cap * capital.breakout_entry_ratio, 2)
    return SizingPlan(
        mode="dynamic_proportional",
        buffer_usd=buffer,
        usable_usd=round_to(usable, 2),
        slot_cap_usd=slot_cap,
        entry_usd=entry,
        add_usd=add,
        symbol_cap_usd=slot_cap,
        breakout_entry_usd=breakout_entry,
    )


@dataclass(frozen=True)
class CapitalConfig:
    slots: int
    plan: str
    tiers: tuple[CapitalTier, ...]
    cash_buffer_pct: dec
    cash_buffer_min_usd: dec
    min_order_usd: dec
    sizing_mode: str = "dynamic_proportional"
    dynamic_entry_ratio: dec = dec("0.5")
    breakout_entry_ratio: dec = dec("0.8")

    @property
    def dynamic(self) -> bool:
        return self.sizing_mode == "dynamic_proportional"

    def sizing(self, equity: dec) -> SizingPlan:
        """현재 계좌 총자산 기준 자금 배분(기본: 동적 비례, 대안: 3단 고정)."""
        if self.dynamic:
            return dynamic_plan(equity, self)
        entry, cap = self.tier(equity)
        buffer = self.cash_buffer(equity)
        return SizingPlan(
            mode="tiered",
            buffer_usd=buffer,
            usable_usd=max(equity - buffer, ZERO),
            slot_cap_usd=cap,
            entry_usd=entry,
            add_usd=entry,
            symbol_cap_usd=cap,
            breakout_entry_usd=round_to(cap * self.breakout_entry_ratio, 2),
        )

    def describe_sizing(self) -> str:
        if self.dynamic:
            return (
                f"동적 시드 — 총자산에서 버퍼 max(15%, ${_usd(self.cash_buffer_min_usd)}) 차감 후 "
                f"{self.slots}슬롯 분할, 슬롯의 {int(self.dynamic_entry_ratio * 100)}% 1차 / "
                f"{100 - int(self.dynamic_entry_ratio * 100)}% 물타기"
            )
        return self.describe_tiers()

    def tier(self, equity: dec) -> tuple[dec, dec]:
        """(1회 진입 금액, 종목 상한).

        `plan=A` 3단 사이징: $400 미만 75/150 · $400~$500 미만 85/170 · $500 이상 120/240.
        `plan=B` 부분 물타기 허용: $500 미만은 85/170 단일 구간(두 번째 종목 물타기는 가용현금으로 제한).
        """
        skip_smallest = self.plan == "B" and len(self.tiers) > 1
        for index, tier in enumerate(self.tiers):
            if skip_smallest and index == 0:
                # 대안 B 는 가장 작은 구간(75/150)을 쓰지 않고 85/170 부터 적용한다.
                if tier.max_equity_usd is None or equity < tier.max_equity_usd:
                    continue
            if tier.max_equity_usd is None or equity < tier.max_equity_usd:
                return tier.entry_usd, tier.symbol_cap_usd
        last = self.tiers[-1]
        return last.entry_usd, last.symbol_cap_usd

    def cash_buffer(self, equity: dec) -> dec:
        return max(equity * self.cash_buffer_pct, self.cash_buffer_min_usd)

    def describe_tiers(self) -> str:
        """`자산 < $400 → $75 / $150 · $400~$500 미만 → $85 / $170 …` 요약."""
        parts = []
        low: dec | None = None
        for tier in self.tiers:
            if tier.max_equity_usd is None:
                label = f"${_usd(low)} 이상" if low is not None else "전 구간"
            elif low is None:
                label = f"${_usd(tier.max_equity_usd)} 미만"
            else:
                label = f"${_usd(low)}~${_usd(tier.max_equity_usd)} 미만"
            parts.append(f"{label} → ${_usd(tier.entry_usd)} / ${_usd(tier.symbol_cap_usd)}")
            low = tier.max_equity_usd
        return " · ".join(parts)


@dataclass(frozen=True)
class KrSizingPlan:
    """원화 동적 시드 — 정수 1주 단위 주문을 위한 배분(모두 원 단위 정수)."""

    equity_krw: dec
    buffer_krw: dec
    usable_krw: dec
    slot_cap_krw: dec
    entry_krw: dec
    add_krw: dec
    symbol_cap_krw: dec
    min_order_krw: dec
    mode: str = "dynamic_proportional_krw"
    breakout_entry_krw: dec = ZERO

    def shares(self, price: dec) -> int:
        """배정 금액으로 살 수 있는 정수 주수 = floor(1차 매수금 / 현재가)."""
        if price is None or price <= ZERO:
            return 0
        return int_down(self.entry_krw / price)

    def add_shares(self, price: dec) -> int:
        if price is None or price <= ZERO:
            return 0
        return int_down(self.add_krw / price)

    def as_dict(self) -> dict[str, str]:
        return {
            "mode": self.mode,
            "equity_krw": str(self.equity_krw),
            "buffer_krw": str(self.buffer_krw),
            "usable_krw": str(self.usable_krw),
            "slot_cap_krw": str(self.slot_cap_krw),
            "entry_krw": str(self.entry_krw),
            "add_krw": str(self.add_krw),
            "breakout_entry_krw": str(self.breakout_entry_krw if self.breakout_entry_krw > ZERO else self.entry_krw),
            "symbol_cap_krw": str(self.symbol_cap_krw),
            "min_order_krw": str(self.min_order_krw),
            "formula": "버퍼 max(총자산 15%, 100,000원) → 운용가능 ÷ 2슬롯 → 눌림 50%+50% / 돌파 80%(물타기 없음) → floor(금액/현재가) 정수 주문",
        }


def kr_dynamic_plan(equity_krw: dec, capital: "KrCapitalConfig") -> KrSizingPlan:
    """원화 동적 시드 — 계좌 원화 총자산에서 매 사이클 비례 계산한다.

    안전 버퍼 = max(총자산 x 15%, 100,000원) · 운용 가능 = 총자산 - 버퍼 · 슬롯 한도 = 운용 가능 / 2
    1차 매수 = 슬롯 한도 x 50% · 물타기 = 슬롯 한도 x 50% (모두 원 단위 반올림)

    1,000,000원 -> 버퍼 150,000 · 운용 850,000 · 슬롯 425,000 · 1차 212,500 · 물타기 212,500
    3,000,000원 -> 버퍼 450,000 · 운용 2,550,000 · 슬롯 1,275,000 · 1차 637,500 · 물타기 637,500
    10,000,000원 -> 버퍼 1,500,000 · 운용 8,500,000 · 슬롯 4,250,000 · 1차 2,125,000 · 물타기 2,125,000
    500,000원 -> 버퍼 100,000(최소) · 운용 400,000 · 슬롯 200,000 · 1차 100,000 · 물타기 100,000
    """
    total = equity_krw if equity_krw > ZERO else ZERO
    buffer = max(won(total * capital.cash_buffer_pct), capital.cash_buffer_min_krw)
    usable = total - buffer
    if usable < ZERO:
        usable = ZERO
    slot_cap = won(usable / capital.slots)
    entry = won(slot_cap * capital.dynamic_entry_ratio)
    add = slot_cap - entry
    breakout_entry = won(slot_cap * capital.breakout_entry_ratio)
    return KrSizingPlan(
        equity_krw=won(total),
        buffer_krw=won(buffer),
        usable_krw=won(usable),
        slot_cap_krw=won(slot_cap),
        entry_krw=won(entry),
        add_krw=won(add),
        symbol_cap_krw=won(slot_cap),
        min_order_krw=capital.min_order_krw,
        breakout_entry_krw=won(breakout_entry),
    )


@dataclass(frozen=True)
class KrCapitalConfig:
    """코스피(원화) 자금 규칙 — 2슬롯 고정, 원화 동적 시드, 정수 1주 주문."""

    slots: int
    cash_buffer_pct: dec
    cash_buffer_min_krw: dec
    min_order_krw: dec
    dynamic_entry_ratio: dec = dec("0.5")
    breakout_entry_ratio: dec = dec("0.8")

    def sizing(self, equity_krw: dec) -> KrSizingPlan:
        return kr_dynamic_plan(equity_krw, self)

    def cash_buffer(self, equity_krw: dec) -> dec:
        return max(won(equity_krw * self.cash_buffer_pct), self.cash_buffer_min_krw)

    def describe_sizing(self) -> str:
        return (
            f"원화 동적 시드 — 총자산에서 버퍼 max(15%, {_krw(self.cash_buffer_min_krw)}원) 차감 후 "
            f"{self.slots}슬롯 분할, 슬롯의 {int(self.dynamic_entry_ratio * 100)}% 1차 / "
            f"{100 - int(self.dynamic_entry_ratio * 100)}% 물타기, 정수 1주 주문"
        )


@dataclass(frozen=True)
class KrSessionConfig:
    """한국장 세션 — 09:00~15:20 KST, 15:10~15:18 선제 청산·점검."""

    open_time: str
    close_time: str
    entry_open_delay_min: int
    entry_close_buffer_min: int
    preemptive_start_min: int
    preemptive_end_min: int

    @staticmethod
    def _shift(base: str, minutes: int) -> str:
        hour, minute = (int(part) for part in base.split(":"))
        total = hour * 60 + minute + minutes
        return f"{total // 60:02d}:{total % 60:02d}"

    def describe(self) -> str:
        entry_from = self._shift(self.open_time, self.entry_open_delay_min)
        entry_to = self._shift(self.close_time, -self.entry_close_buffer_min)
        pre_from = self._shift(self.close_time, -self.preemptive_start_min)
        pre_to = self._shift(self.close_time, -self.preemptive_end_min)
        return (
            f"한국장 {self.open_time}~{self.close_time} KST · 신규 매수 {entry_from}~{entry_to} · "
            f"선제 청산/점검 {pre_from}~{pre_to} KST"
        )


@dataclass(frozen=True)
class KrPaperConfig:
    starting_cash_krw: dec
    slippage_bps: dec
    commission_bps: dec
    tax_bps: dec


@dataclass(frozen=True)
class KrStrategyConfig:
    """코스피 대형주 10종목 전략(ALPHA_SHIELD KR)."""

    universe: Universe
    capital: KrCapitalConfig
    entry: EntryConfig
    add: AddConfig
    exit: ExitConfig
    session: KrSessionConfig
    paper: KrPaperConfig
    names: Mapping[str, str]
    market: str = "KR"

    @property
    def currency(self) -> str:
        return "KRW"

    def name(self, symbol: str) -> str:
        return self.names.get(symbol, symbol)


@dataclass(frozen=True)
class EntryConfig:
    atr_period: int
    atr_drawdown_multiple: dec
    rsi_period: int
    rsi_max: dec
    chase_rsi_block: dec
    sma_period: int
    sma_floor_ratio: dec
    score_cap_multiple: dec
    crash_atr_multiple: dec
    atr_fallback_pct: Mapping[str, dec]
    fallback_default_pct: dec
    signal_ttl_seconds: int
    signal_redelivery_rsi_max: dec
    hod_outlier_filter: bool
    volume_spike_multiple: dec = dec("1.8")
    volume_score_boost: dec = dec("1.25")
    volume_dump_block_multiple: dec = dec("4.5")
    breakout_enabled: bool = True
    breakout_volume_multiple: dec = dec("2.5")
    breakout_min_surge_pct: dec = dec("0.8")
    breakout_near_hod_pct: dec = dec("0.35")
    breakout_rsi_max: dec = dec("95")
    breakout_max_daily_gain_pct: dec = dec("5.0")
    breakout_latest_entry_et: str = "14:00"

    def fallback_threshold_pct(self, symbol: str) -> dec:
        return self.atr_fallback_pct.get(symbol, self.fallback_default_pct)


@dataclass(frozen=True)
class AddConfig:
    trigger_pct: dec
    atr_multiple: dec
    rsi_max: dec
    max_adds: int
    min_interval_hours: int


@dataclass(frozen=True)
class ExitConfig:
    stop_loss_pct: dec
    stop_loss_added_pct: dec
    preemptive_near_stop_pct: dec
    take_profit_vix_low: dec
    take_profit_low_vix_pct: dec
    take_profit_high_vix_pct: dec
    time_exit_trading_days: int
    time_exit_calendar_days: int
    trailing_on_time_exit: bool
    trailing_trigger_pct: dec
    trailing_drawdown_pct: dec
    cooldown_seconds: int
    stop_loss_eod_cooldown: bool
    stop_loss_breakout_pct: dec = dec("3.0")
    early_trailing_on_profit: bool = True
    stop_loss_atr_multiple: dec = dec("1.5")
    stop_loss_max_pct: dec = dec("9.0")
    early_trailing_trigger_pct: dec = dec("4.5")
    crash_exit_enabled: bool = True
    panic_dump_drop_pct: dec = dec("2.0")
    panic_dump_rvol: dec = dec("2.5")
    panic_dump_lookback_bars: int = 10
    vwap_breakdown_pnl_pct: dec = dec("3.5")
    vwap_breakdown_hod_pct: dec = dec("3.5")
    vwap_breakdown_bars: int = 3
    market_crash_index_pct: dec = dec("2.0")
    market_crash_vix: dec = dec("28.0")
    market_crash_stop_pct: dec = dec("3.0")
    kr_take_profit_pct: dec = dec("5.0")


@dataclass(frozen=True)
class PaperConfig:
    starting_cash_usd: dec
    slippage_bps: dec
    commission_bps: dec


@dataclass(frozen=True)
class StrategyConfig:
    universe: Universe
    capital: CapitalConfig
    entry: EntryConfig
    add: AddConfig
    exit: ExitConfig
    paper: PaperConfig


@dataclass(frozen=True)
class MarketGuardConfig:
    nq_symbol: str
    nq_block_pct: dec
    vix_symbol: str
    vix_block: dec
    fail_closed: bool


@dataclass(frozen=True)
class SessionGuardConfig:
    entry_open_delay_min: int
    entry_close_buffer_min: int
    fractional_close_buffer_min: int
    preemptive_start_min: int
    preemptive_end_min: int
    overnight_stop_after_open_min: int
    premarket_flush_min: int


@dataclass(frozen=True)
class AccountGuardConfig:
    settlement: str
    unsettled_rebuy_block: bool
    settlement_business_days: int
    pdt_min_equity_usd: dec
    pdt_day_trade_limit: int
    pdt_window_business_days: int

    @property
    def is_cash(self) -> bool:
        return self.settlement == "cash"


@dataclass(frozen=True)
class KillSwitchConfig:
    daily_loss_pct: dec
    mdd_pct: dec
    duplicate_window_seconds: int
    api_error_threshold: int
    halt_on_mismatch: bool
    halt_sells: bool = True
    api_error_window_seconds: int = 300
    api_error_recovery_minutes: int = 30


@dataclass(frozen=True)
class EventsGuardConfig:
    earnings_block_before_days: int
    earnings_fail_closed: bool
    earnings_cache_seconds: int


@dataclass(frozen=True)
class FilingsGuardConfig:
    lookback_days: int
    fail_closed: bool
    block_on_error: bool
    block_keywords: tuple[str, ...]
    sec_user_agent: str
    cik: Mapping[str, str]


@dataclass(frozen=True)
class NewsGuardConfig:
    enabled: bool
    fail_closed: bool
    lookback_items: int
    feed_url: str
    block_keywords: tuple[str, ...]


@dataclass(frozen=True)
class MacroGuardConfig:
    calendar_file: str
    drawdown_boost_pct: dec
    fail_closed: bool


@dataclass(frozen=True)
class DataGuardConfig:
    max_quote_age_seconds: int
    max_daily_bar_age_days: int
    require_sma200: bool
    tick_guard_pct: dec
    tick_guard_bar_minutes: int
    tick_guard_tolerance_pct: dec
    tick_guard_fail_closed: bool


@dataclass(frozen=True)
class ExtendedGuardConfig:
    """프리·애프터마켓(연장시간) 시세 · 개장 전 갭 급락 가드."""

    enabled: bool = True
    index_symbol: str = "QQQ"
    symbol_gap_block_pct: dec = dec("2.5")
    index_gap_block_pct: dec = dec("1.8")
    block_minutes_after_open: int = 30
    refresh_seconds: int = 300
    max_age_hours: dec = dec("12")


@dataclass(frozen=True)
class RiskConfig:
    daily_loss_limit_pct: dec
    max_orders_per_minute: int
    duplicate_order_window_seconds: int
    reconcile_qty_tolerance: dec


@dataclass(frozen=True)
class GuardsConfig:
    market: MarketGuardConfig
    session: SessionGuardConfig
    account: AccountGuardConfig
    kill_switch: KillSwitchConfig
    events: EventsGuardConfig
    filings: FilingsGuardConfig
    news: NewsGuardConfig
    macro: MacroGuardConfig
    data: DataGuardConfig
    risk: RiskConfig
    extended: ExtendedGuardConfig = ExtendedGuardConfig()


@dataclass(frozen=True)
class Settings:
    mode: str
    root: Path
    data_dir: Path
    log_level: str
    live_orders_env: bool
    toss_client_id: str
    toss_client_secret: str
    toss_account_seq: int | None
    toss_base_url: str
    sec_user_agent: str
    alert_webhook_url: str
    paper_starting_cash: dec
    allow_fractional_premarket_sell: bool = False

    @property
    def normalized_mode(self) -> str:
        return "dry-run" if self.mode in ("dry-run", "dry_run") else self.mode

    @property
    def armed_file(self) -> Path:
        return self.data_dir / "ARMED"

    @property
    def halt_file(self) -> Path:
        return self.data_dir / "halt.flag"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "alpha_shield.db"

    @property
    def token_path(self) -> Path:
        return self.data_dir / "toss_token.json"

    @property
    def log_dir(self) -> Path:
        return self.root / "logs"

    def as_safe_dict(self) -> dict[str, object]:
        """로그에 남겨도 되는 설정 요약 (비밀값 제외)."""
        return {
            "mode": self.normalized_mode,
            "data_dir": str(self.data_dir),
            "toss_client_id_set": bool(self.toss_client_id),
            "toss_secret_set": bool(self.toss_client_secret),
            "toss_account_seq": self.toss_account_seq,
            "armed_file_exists": self.armed_file.exists(),
            "live_orders_env": self.live_orders_env,
            "allow_fractional_premarket_sell": self.allow_fractional_premarket_sell,
        }


def _load_yaml(path: Path) -> Mapping[str, Any]:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"설정 파일 없음: {path}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"YAML 파싱 실패 {path}: {exc}") from exc
    if not isinstance(raw, Mapping):
        raise ConfigError(f"{path}: 최상위가 매핑이어야 합니다")
    return raw


def _parse_entry(raw: Mapping[str, Any], where: str) -> EntryConfig:
    entry_raw = _require(raw, "entry", where)
    fallback_raw = _require(entry_raw, "atr_fallback_pct", f"{where}:entry")
    if not isinstance(fallback_raw, Mapping):
        raise ConfigError(f"{where}: entry.atr_fallback_pct 는 매핑이어야 합니다")
    fallback = {
        str(symbol).upper(): dec(value)
        for symbol, value in fallback_raw.items()
        if str(symbol) != "__default__"
    }
    fallback_default = dec(fallback_raw.get("__default__", 1.5))
    if fallback_default <= 0:
        raise ConfigError(f"{where}: entry.atr_fallback_pct.__default__ 는 양수여야 합니다")
    entry = EntryConfig(
        atr_period=int(_require(entry_raw, "atr_period", f"{where}:entry")),
        atr_drawdown_multiple=_num(entry_raw, "atr_drawdown_multiple", f"{where}:entry"),
        rsi_period=int(_require(entry_raw, "rsi_period", f"{where}:entry")),
        rsi_max=_num(entry_raw, "rsi_max", f"{where}:entry"),
        chase_rsi_block=_num(entry_raw, "chase_rsi_block", f"{where}:entry"),
        sma_period=int(_require(entry_raw, "sma_period", f"{where}:entry")),
        sma_floor_ratio=_num(entry_raw, "sma_floor_ratio", f"{where}:entry"),
        score_cap_multiple=_num(entry_raw, "score_cap_multiple", f"{where}:entry"),
        crash_atr_multiple=_num(entry_raw, "crash_atr_multiple", f"{where}:entry"),
        atr_fallback_pct=fallback,
        fallback_default_pct=fallback_default,
        signal_ttl_seconds=int(_require(entry_raw, "signal_ttl_seconds", f"{where}:entry")),
        signal_redelivery_rsi_max=_num(entry_raw, "signal_redelivery_rsi_max", f"{where}:entry"),
        hod_outlier_filter=_bool(entry_raw, "hod_outlier_filter", True),
        volume_spike_multiple=dec(entry_raw.get("volume_spike_multiple", "1.8")),
        volume_score_boost=dec(entry_raw.get("volume_score_boost", "1.25")),
        volume_dump_block_multiple=dec(entry_raw.get("volume_dump_block_multiple", "4.5")),
        breakout_enabled=_bool(entry_raw, "breakout_enabled", True),
        breakout_volume_multiple=dec(entry_raw.get("breakout_volume_multiple", "2.5")),
        breakout_min_surge_pct=dec(entry_raw.get("breakout_min_surge_pct", "0.8")),
        breakout_near_hod_pct=dec(entry_raw.get("breakout_near_hod_pct", "0.35")),
        breakout_rsi_max=dec(entry_raw.get("breakout_rsi_max", "95")),
        breakout_max_daily_gain_pct=dec(entry_raw.get("breakout_max_daily_gain_pct", "5.0")),
        breakout_latest_entry_et=str(entry_raw.get("breakout_latest_entry_et", "14:00")),
    )
    if entry.rsi_max >= entry.chase_rsi_block:
        raise ConfigError(f"{where}: rsi_max 는 chase_rsi_block 보다 작아야 합니다")
    if entry.signal_ttl_seconds != 900:
        raise ConfigError(f"{where}: v3.3 BUY 신호 만료는 900초입니다")
    if entry.score_cap_multiple <= 0:
        raise ConfigError(f"{where}: entry.score_cap_multiple 는 양수여야 합니다")
    if entry.crash_atr_multiple <= 0:
        raise ConfigError(f"{where}: entry.crash_atr_multiple 는 양수여야 합니다")
    if entry.volume_spike_multiple <= 0:
        raise ConfigError(f"{where}: entry.volume_spike_multiple 는 양수여야 합니다")
    if entry.volume_dump_block_multiple <= entry.volume_spike_multiple:
        raise ConfigError(f"{where}: entry.volume_dump_block_multiple 는 volume_spike_multiple 보다 커야 합니다")
    if entry.breakout_volume_multiple <= 0:
        raise ConfigError(f"{where}: entry.breakout_volume_multiple 는 양수여야 합니다")
    if entry.breakout_near_hod_pct < 0:
        raise ConfigError(f"{where}: entry.breakout_near_hod_pct 는 0 이상이어야 합니다")
    return entry


def _parse_add(raw: Mapping[str, Any], where: str) -> AddConfig:
    add_raw = _require(raw, "add", where)
    add = AddConfig(
        trigger_pct=_num(add_raw, "trigger_pct", f"{where}:add"),
        atr_multiple=_num(add_raw, "atr_multiple", f"{where}:add"),
        rsi_max=_num(add_raw, "rsi_max", f"{where}:add"),
        max_adds=int(_require(add_raw, "max_adds", f"{where}:add")),
        min_interval_hours=int(_require(add_raw, "min_interval_hours", f"{where}:add")),
    )
    if add.max_adds != 1:
        raise ConfigError(f"{where}: v3.3 물타기는 종목당 1회입니다")
    if add.min_interval_hours < 0:
        raise ConfigError(f"{where}: add.min_interval_hours 는 0 이상이어야 합니다")
    return add


def _parse_exit(raw: Mapping[str, Any], where: str) -> ExitConfig:
    exit_raw = _require(raw, "exit", where)
    exit_cfg = ExitConfig(
        stop_loss_pct=_num(exit_raw, "stop_loss_pct", f"{where}:exit"),
        stop_loss_added_pct=_num(exit_raw, "stop_loss_added_pct", f"{where}:exit"),
        preemptive_near_stop_pct=_num(exit_raw, "preemptive_near_stop_pct", f"{where}:exit"),
        take_profit_vix_low=_num(exit_raw, "take_profit_vix_low", f"{where}:exit"),
        take_profit_low_vix_pct=_num(exit_raw, "take_profit_low_vix_pct", f"{where}:exit"),
        take_profit_high_vix_pct=_num(exit_raw, "take_profit_high_vix_pct", f"{where}:exit"),
        time_exit_trading_days=int(_require(exit_raw, "time_exit_trading_days", f"{where}:exit")),
        time_exit_calendar_days=int(_require(exit_raw, "time_exit_calendar_days", f"{where}:exit")),
        trailing_on_time_exit=_bool(exit_raw, "trailing_on_time_exit", True),
        trailing_trigger_pct=_num(exit_raw, "trailing_trigger_pct", f"{where}:exit"),
        trailing_drawdown_pct=_num(exit_raw, "trailing_drawdown_pct", f"{where}:exit"),
        cooldown_seconds=int(_require(exit_raw, "cooldown_seconds", f"{where}:exit")),
        stop_loss_eod_cooldown=_bool(exit_raw, "stop_loss_eod_cooldown", True),
        stop_loss_breakout_pct=dec(exit_raw.get("stop_loss_breakout_pct", "3.0")),
        early_trailing_on_profit=_bool(exit_raw, "early_trailing_on_profit", True),
        stop_loss_atr_multiple=dec(exit_raw.get("stop_loss_atr_multiple", "1.5")),
        stop_loss_max_pct=dec(exit_raw.get("stop_loss_max_pct", "9.0")),
        early_trailing_trigger_pct=dec(exit_raw.get("early_trailing_trigger_pct", "4.5")),
        crash_exit_enabled=_bool(exit_raw, "crash_exit_enabled", True),
        panic_dump_drop_pct=dec(exit_raw.get("panic_dump_drop_pct", "2.0")),
        panic_dump_rvol=dec(exit_raw.get("panic_dump_rvol", "2.5")),
        panic_dump_lookback_bars=int(exit_raw.get("panic_dump_lookback_bars", 10)),
        vwap_breakdown_pnl_pct=dec(exit_raw.get("vwap_breakdown_pnl_pct", "3.5")),
        vwap_breakdown_hod_pct=dec(exit_raw.get("vwap_breakdown_hod_pct", "3.5")),
        vwap_breakdown_bars=int(exit_raw.get("vwap_breakdown_bars", 3)),
        market_crash_index_pct=dec(exit_raw.get("market_crash_index_pct", "2.0")),
        market_crash_vix=dec(exit_raw.get("market_crash_vix", "28.0")),
        market_crash_stop_pct=dec(exit_raw.get("market_crash_stop_pct", "3.0")),
        kr_take_profit_pct=dec(exit_raw.get("kr_take_profit_pct", "5.0")),
    )
    if exit_cfg.stop_loss_added_pct >= exit_cfg.stop_loss_pct:
        raise ConfigError(f"{where}: 물타기 손절은 단일 손절보다 타이트해야 합니다")
    if exit_cfg.stop_loss_breakout_pct <= ZERO or exit_cfg.stop_loss_breakout_pct > exit_cfg.stop_loss_pct:
        raise ConfigError(f"{where}: 돌파 손절은 양수이고 단일 손절 이하여야 합니다")
    if exit_cfg.preemptive_near_stop_pct >= exit_cfg.stop_loss_added_pct:
        raise ConfigError(f"{where}: 선제 청산 근접 폭이 물타기 손절보다 작아야 합니다")
    if exit_cfg.stop_loss_atr_multiple <= ZERO:
        raise ConfigError(f"{where}: exit.stop_loss_atr_multiple 은 0보다 커야 합니다")
    if exit_cfg.stop_loss_max_pct < exit_cfg.stop_loss_pct:
        raise ConfigError(f"{where}: exit.stop_loss_max_pct 는 stop_loss_pct 이상이어야 합니다")
    if exit_cfg.early_trailing_trigger_pct <= ZERO:
        raise ConfigError(f"{where}: exit.early_trailing_trigger_pct 는 0보다 커야 합니다")
    return exit_cfg


def load_strategy(path: Path | None = None) -> StrategyConfig:
    path = path or DEFAULT_ROOT / "config" / "strategy.yaml"
    raw = _load_yaml(path)
    where = str(path)

    universe_raw = _require(raw, "universe", where)
    if not isinstance(universe_raw, Mapping) or not universe_raw:
        raise ConfigError(f"{where}: universe 는 비어있지 않은 매핑이어야 합니다")
    weights = {}
    for symbol, weight in universe_raw.items():
        value = dec(weight)
        if value <= 0:
            raise ConfigError(f"{where}: universe.{symbol} 가중치는 양수여야 합니다")
        weights[str(symbol).upper()] = value

    cap = _require(raw, "capital", where)
    tiers_raw = _require(cap, "tiers", f"{where}:capital")
    if not isinstance(tiers_raw, list) or not tiers_raw:
        raise ConfigError(f"{where}: capital.tiers 는 비어있지 않은 목록이어야 합니다")
    tiers: list[CapitalTier] = []
    for index, item in enumerate(tiers_raw):
        if not isinstance(item, Mapping):
            raise ConfigError(f"{where}: capital.tiers[{index}] 는 매핑이어야 합니다")
        limit_raw = item.get("max_equity_usd")
        limit = None if limit_raw is None else dec(limit_raw)
        entry_usd = _num(item, "entry_usd", f"{where}:capital.tiers[{index}]")
        symbol_cap = _num(item, "symbol_cap_usd", f"{where}:capital.tiers[{index}]")
        if symbol_cap < entry_usd:
            raise ConfigError(f"{where}: capital.tiers[{index}] 종목 상한이 1회 진입 금액보다 작습니다")
        tiers.append(CapitalTier(limit, entry_usd, symbol_cap))
    if tiers[-1].max_equity_usd is not None:
        raise ConfigError(f"{where}: capital.tiers 의 마지막 구간은 max_equity_usd: null 이어야 합니다")
    bounded = [tier.max_equity_usd for tier in tiers[:-1]]
    if any(bound is None for bound in bounded) or bounded != sorted(bounded):  # type: ignore[type-var]
        raise ConfigError(f"{where}: capital.tiers 는 자산 오름차순이어야 합니다")
    plan = str(cap.get("plan", "A")).strip().upper()
    if plan not in VALID_CAPITAL_PLANS:
        raise ConfigError(f"{where}: capital.plan 은 A 또는 B 입니다 (입력: {plan})")
    sizing_mode = str(cap.get("sizing_mode", "dynamic_proportional")).strip().lower()
    if sizing_mode not in VALID_SIZING_MODES:
        raise ConfigError(
            f"{where}: capital.sizing_mode 은 dynamic_proportional 또는 tiered 입니다 (입력: {sizing_mode})"
        )
    entry_ratio = dec(cap.get("dynamic_entry_ratio", 0.5))
    if not (ZERO < entry_ratio < dec("1")):
        raise ConfigError(f"{where}: capital.dynamic_entry_ratio 는 0 과 1 사이여야 합니다")
    breakout_ratio = dec(cap.get("breakout_entry_ratio", 0.8))
    if not (ZERO < breakout_ratio <= dec("1")):
        raise ConfigError(f"{where}: capital.breakout_entry_ratio 는 0 초과 1 이하여야 합니다")

    capital = CapitalConfig(
        slots=int(_require(cap, "slots", f"{where}:capital")),
        plan=plan,
        tiers=tuple(tiers),
        cash_buffer_pct=_num(cap, "cash_buffer_pct", f"{where}:capital"),
        cash_buffer_min_usd=_num(cap, "cash_buffer_min_usd", f"{where}:capital"),
        min_order_usd=_num(cap, "min_order_usd", f"{where}:capital"),
        sizing_mode=sizing_mode,
        dynamic_entry_ratio=entry_ratio,
        breakout_entry_ratio=breakout_ratio,
    )
    if capital.slots != 2:
        raise ConfigError(f"{where}: v3.3 는 2슬롯 고정입니다 (slots={capital.slots})")
    for tier in capital.tiers:
        if tier.entry_usd < capital.min_order_usd:
            raise ConfigError(f"{where}: 1회 진입 금액이 최소 주문 금액보다 작습니다")


    entry = _parse_entry(raw, where)
    add = _parse_add(raw, where)
    exit_cfg = _parse_exit(raw, where)

    paper_raw = _require(raw, "paper", where)
    paper = PaperConfig(
        starting_cash_usd=_num(paper_raw, "starting_cash_usd", f"{where}:paper"),
        slippage_bps=_num(paper_raw, "slippage_bps", f"{where}:paper"),
        commission_bps=_num(paper_raw, "commission_bps", f"{where}:paper"),
    )
    return StrategyConfig(universe=Universe(weights), capital=capital, entry=entry, add=add, exit=exit_cfg, paper=paper)


def load_guards(path: Path | None = None) -> GuardsConfig:
    path = path or DEFAULT_ROOT / "config" / "guards.yaml"
    raw = _load_yaml(path)
    where = str(path)

    market_raw = _require(raw, "market", where)
    market = MarketGuardConfig(
        nq_symbol=str(_require(market_raw, "nq_symbol", f"{where}:market")),
        nq_block_pct=_num(market_raw, "nq_block_pct", f"{where}:market"),
        vix_symbol=str(_require(market_raw, "vix_symbol", f"{where}:market")),
        vix_block=_num(market_raw, "vix_block", f"{where}:market"),
        fail_closed=_bool(market_raw, "fail_closed", True),
    )

    session_raw = _require(raw, "session", where)
    session = SessionGuardConfig(
        entry_open_delay_min=int(_require(session_raw, "entry_open_delay_min", f"{where}:session")),
        entry_close_buffer_min=int(_require(session_raw, "entry_close_buffer_min", f"{where}:session")),
        fractional_close_buffer_min=int(
            _require(session_raw, "fractional_close_buffer_min", f"{where}:session")
        ),
        preemptive_start_min=int(session_raw.get("preemptive_start_min", 10)),
        preemptive_end_min=int(session_raw.get("preemptive_end_min", 2)),
        overnight_stop_after_open_min=int(session_raw.get("overnight_stop_after_open_min", 2)),
        premarket_flush_min=int(session_raw.get("premarket_flush_min", 2)),
    )
    if session.preemptive_end_min >= session.preemptive_start_min:
        raise ConfigError(f"{where}: session.preemptive_end_min 은 start_min 보다 작아야 합니다")

    account_raw = _require(raw, "account", where)
    settlement = str(account_raw.get("settlement", "cash")).strip().lower()
    if settlement not in VALID_SETTLEMENTS:
        raise ConfigError(f"{where}: account.settlement 는 cash 또는 margin 입니다 (입력: {settlement})")
    account = AccountGuardConfig(
        settlement=settlement,
        unsettled_rebuy_block=_bool(account_raw, "unsettled_rebuy_block", True),
        settlement_business_days=int(account_raw.get("settlement_business_days", 1)),
        pdt_min_equity_usd=_num(account_raw, "pdt_min_equity_usd", f"{where}:account"),
        pdt_day_trade_limit=int(account_raw.get("pdt_day_trade_limit", 3)),
        pdt_window_business_days=int(account_raw.get("pdt_window_business_days", 5)),
    )

    kill_raw = _require(raw, "kill_switch", where)
    kill_switch = KillSwitchConfig(
        daily_loss_pct=_num(kill_raw, "daily_loss_pct", f"{where}:kill_switch"),
        mdd_pct=_num(kill_raw, "mdd_pct", f"{where}:kill_switch"),
        duplicate_window_seconds=int(kill_raw.get("duplicate_window_seconds", 300)),
        api_error_threshold=int(kill_raw.get("api_error_threshold", 3)),
        halt_on_mismatch=_bool(kill_raw, "halt_on_mismatch", True),
        halt_sells=_bool(kill_raw, "halt_sells", True),
        api_error_window_seconds=int(kill_raw.get("api_error_window_seconds", 300)),
        api_error_recovery_minutes=int(kill_raw.get("api_error_recovery_minutes", 30)),
    )
    if kill_switch.api_error_threshold < 1:
        raise ConfigError(f"{where}: kill_switch.api_error_threshold 는 1 이상이어야 합니다")
    if kill_switch.api_error_window_seconds < 1:
        raise ConfigError(f"{where}: kill_switch.api_error_window_seconds 는 1 이상이어야 합니다")
    if kill_switch.api_error_recovery_minutes < 0:
        raise ConfigError(f"{where}: kill_switch.api_error_recovery_minutes 는 0 이상이어야 합니다")

    events_raw = _require(raw, "events", where)
    events = EventsGuardConfig(
        earnings_block_before_days=int(
            _require(events_raw, "earnings_block_before_days", f"{where}:events")
        ),
        earnings_fail_closed=_bool(events_raw, "earnings_fail_closed", True),
        earnings_cache_seconds=int(_require(events_raw, "earnings_cache_seconds", f"{where}:events")),
    )

    filings_raw = _require(raw, "filings", where)
    keywords = tuple(str(item).lower() for item in _require(filings_raw, "block_keywords", f"{where}:filings"))
    if not keywords:
        raise ConfigError(f"{where}: filings.block_keywords 가 비어 있습니다")
    cik_raw = _require(filings_raw, "cik", f"{where}:filings")
    filings = FilingsGuardConfig(
        lookback_days=int(_require(filings_raw, "lookback_days", f"{where}:filings")),
        fail_closed=_bool(filings_raw, "fail_closed", False),
        block_on_error=_bool(filings_raw, "block_on_error", True),
        block_keywords=keywords,
        sec_user_agent=str(_require(filings_raw, "sec_user_agent", f"{where}:filings")),
        cik={str(k).upper(): str(v) for k, v in cik_raw.items() if v},
    )

    news_raw = _require(raw, "news", where)
    news = NewsGuardConfig(
        enabled=_bool(news_raw, "enabled", True),
        fail_closed=_bool(news_raw, "fail_closed", True),
        lookback_items=int(news_raw.get("lookback_items", 20)),
        feed_url=str(_require(news_raw, "feed_url", f"{where}:news")),
        block_keywords=tuple(str(item).lower() for item in _require(news_raw, "block_keywords", f"{where}:news")),
    )

    macro_raw = _require(raw, "macro", where)
    macro = MacroGuardConfig(
        calendar_file=str(_require(macro_raw, "calendar_file", f"{where}:macro")),
        drawdown_boost_pct=_num(macro_raw, "drawdown_boost_pct", f"{where}:macro"),
        fail_closed=_bool(macro_raw, "fail_closed", True),
    )

    data_raw = _require(raw, "data", where)
    data = DataGuardConfig(
        max_quote_age_seconds=int(_require(data_raw, "max_quote_age_seconds", f"{where}:data")),
        max_daily_bar_age_days=int(_require(data_raw, "max_daily_bar_age_days", f"{where}:data")),
        require_sma200=_bool(data_raw, "require_sma200", True),
        tick_guard_pct=_num(data_raw, "tick_guard_pct", f"{where}:data") if "tick_guard_pct" in data_raw else dec("10.0"),
        tick_guard_bar_minutes=int(data_raw.get("tick_guard_bar_minutes", 5)),
        tick_guard_tolerance_pct=(
            _num(data_raw, "tick_guard_tolerance_pct", f"{where}:data")
            if "tick_guard_tolerance_pct" in data_raw
            else dec("1.5")
        ),
        tick_guard_fail_closed=_bool(data_raw, "tick_guard_fail_closed", True),
    )

    risk_raw = _require(raw, "risk", where)
    risk = RiskConfig(
        daily_loss_limit_pct=_num(risk_raw, "daily_loss_limit_pct", f"{where}:risk"),
        max_orders_per_minute=int(_require(risk_raw, "max_orders_per_minute", f"{where}:risk")),
        duplicate_order_window_seconds=int(
            _require(risk_raw, "duplicate_order_window_seconds", f"{where}:risk")
        ),
        reconcile_qty_tolerance=_num(risk_raw, "reconcile_qty_tolerance", f"{where}:risk"),
    )

    extended_raw = raw.get("extended") or {}
    extended = ExtendedGuardConfig(
        enabled=_bool(extended_raw, "enabled", True),
        index_symbol=str(extended_raw.get("index_symbol", "QQQ")).upper(),
        symbol_gap_block_pct=(
            _num(extended_raw, "symbol_gap_block_pct", f"{where}:extended")
            if "symbol_gap_block_pct" in extended_raw
            else dec("2.5")
        ),
        index_gap_block_pct=(
            _num(extended_raw, "index_gap_block_pct", f"{where}:extended")
            if "index_gap_block_pct" in extended_raw
            else dec("1.8")
        ),
        block_minutes_after_open=int(extended_raw.get("block_minutes_after_open", 30)),
        refresh_seconds=int(extended_raw.get("refresh_seconds", 300)),
        max_age_hours=(
            _num(extended_raw, "max_age_hours", f"{where}:extended")
            if "max_age_hours" in extended_raw
            else dec("12")
        ),
    )
    if extended.symbol_gap_block_pct <= 0 or extended.index_gap_block_pct <= 0:
        raise ConfigError(f"{where}: extended 갭 임계는 0보다 큰 양수여야 합니다")
    if extended.block_minutes_after_open < 0:
        raise ConfigError(f"{where}: extended.block_minutes_after_open 은 0 이상이어야 합니다")
    return GuardsConfig(
        market=market,
        session=session,
        account=account,
        kill_switch=kill_switch,
        events=events,
        filings=filings,
        news=news,
        macro=macro,
        data=data,
        risk=risk,
        extended=extended,
    )


def _env_bool(env: Mapping[str, str], key: str, default: bool = False) -> bool:
    value = env.get(key)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "y", "on")


def load_dotenv_file(path: Path) -> dict[str, str]:
    """표준 `.env`(KEY=VALUE) 파서. 파일이 없으면 빈 사전을 돌려준다."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    out: dict[str, str] = {}
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, sep, value = line.partition("=")
        if not sep:
            continue
        key = key.strip()
        if not key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        out[key] = value
    return out


def load_settings(
    env: Mapping[str, str] | None = None,
    root: Path | None = None,
    mode: str | None = None,
    data_dir: str | None = None,
) -> Settings:
    root = (root or DEFAULT_ROOT).resolve()
    if env is None:
        merged = load_dotenv_file(root / ".env")
        merged.update(os.environ)
        env = merged
    else:
        env = dict(env)
    resolved_mode = (mode or env.get("ALPHA_MODE", "dry-run")).strip()
    if resolved_mode not in VALID_MODES:
        raise ConfigError(f"알 수 없는 모드: {resolved_mode!r} (dry-run|paper|live)")
    if resolved_mode in ("dry-run", "dry_run"):
        resolved_mode = "dry-run"
    account_raw = env.get("TOSS_ACCOUNT_SEQ", "").strip()
    account_seq = int(account_raw) if account_raw else None
    data_path = Path(data_dir or env.get("ALPHA_DATA_DIR", "state"))
    if not data_path.is_absolute():
        data_path = (root / data_path).resolve()
    paper_cash = dec(env.get("PAPER_STARTING_CASH", "380.00"))
    return Settings(
        mode=resolved_mode,
        root=root,
        data_dir=data_path,
        log_level=env.get("ALPHA_LOG_LEVEL", "INFO").upper(),
        live_orders_env=_env_bool(env, "LIVE_ORDERS", False),
        toss_client_id=env.get("TOSS_CLIENT_ID", "").strip(),
        toss_client_secret=env.get("TOSS_CLIENT_SECRET", "").strip(),
        toss_account_seq=account_seq,
        toss_base_url=env.get("TOSS_BASE_URL", "https://openapi.tossinvest.com").rstrip("/"),
        sec_user_agent=env.get(
            "SEC_USER_AGENT", "alpha-shield/3.3 (https://github.com/jongringer/autostock)"
        ).strip(),
        alert_webhook_url=env.get("ALERT_WEBHOOK_URL", "").strip(),
        paper_starting_cash=paper_cash,
        allow_fractional_premarket_sell=_env_bool(env, "ALLOW_FRACTIONAL_PREMARKET_SELL", False),
    )


def load_strategy_kr(path: Path | None = None) -> KrStrategyConfig:
    """코스피 대형주 10종목 전략(`config/strategy_kr.yaml`) 로딩.

    미국장과 같은 진입·물타기·청산 파라미터를 쓰고, 자금만 원화 동적 시드(정수 1주)로 바꿉니다.
    """
    path = path or DEFAULT_ROOT / "config" / "strategy_kr.yaml"
    raw = _load_yaml(path)
    where = str(path)

    universe_raw = _require(raw, "universe", where)
    if not isinstance(universe_raw, Mapping) or not universe_raw:
        raise ConfigError(f"{where}: universe 는 비어있지 않은 매핑이어야 합니다")
    weights: dict[str, dec] = {}
    for symbol, weight in universe_raw.items():
        code = str(symbol).strip()
        if len(code) != 6 or not code.isdigit():
            raise ConfigError(f"{where}: universe.{symbol} 는 6자리 국내 종목코드여야 합니다")
        value = dec(weight)
        if value <= 0:
            raise ConfigError(f"{where}: universe.{symbol} 가중치는 양수여야 합니다")
        weights[code] = value
    if len(weights) != 10:
        raise ConfigError(f"{where}: ALPHA_SHIELD KR 유니버스는 10종목입니다 (현재 {len(weights)})")

    names_raw = raw.get("names") or {}
    if not isinstance(names_raw, Mapping):
        raise ConfigError(f"{where}: names 는 매핑이어야 합니다")
    names = {str(code): str(name) for code, name in names_raw.items()}
    missing = [code for code in weights if code not in names]
    if missing:
        raise ConfigError(f"{where}: names 에 종목명이 없습니다: {', '.join(missing)}")

    cap = _require(raw, "capital", where)
    slots = int(_require(cap, "slots", f"{where}:capital"))
    if slots != 2:
        raise ConfigError(f"{where}: ALPHA_SHIELD KR 도 2슬롯 고정입니다 (slots={slots})")
    entry_ratio = dec(cap.get("dynamic_entry_ratio", 0.5))
    if not (ZERO < entry_ratio < dec("1")):
        raise ConfigError(f"{where}: capital.dynamic_entry_ratio 는 0 과 1 사이여야 합니다")
    breakout_ratio = dec(cap.get("breakout_entry_ratio", 0.8))
    if not (ZERO < breakout_ratio <= dec("1")):
        raise ConfigError(f"{where}: capital.breakout_entry_ratio 는 0 초과 1 이하여야 합니다")
    capital = KrCapitalConfig(
        slots=slots,
        cash_buffer_pct=_num(cap, "cash_buffer_pct", f"{where}:capital"),
        cash_buffer_min_krw=_num(cap, "cash_buffer_min_krw", f"{where}:capital"),
        min_order_krw=_num(cap, "min_order_krw", f"{where}:capital"),
        dynamic_entry_ratio=entry_ratio,
        breakout_entry_ratio=breakout_ratio,
    )
    if capital.cash_buffer_min_krw <= ZERO:
        raise ConfigError(f"{where}: capital.cash_buffer_min_krw 는 양수여야 합니다")

    session_raw = _require(raw, "session", where)
    session = KrSessionConfig(
        open_time=str(_require(session_raw, "open_time", f"{where}:session")),
        close_time=str(_require(session_raw, "close_time", f"{where}:session")),
        entry_open_delay_min=int(_require(session_raw, "entry_open_delay_min", f"{where}:session")),
        entry_close_buffer_min=int(_require(session_raw, "entry_close_buffer_min", f"{where}:session")),
        preemptive_start_min=int(_require(session_raw, "preemptive_start_min", f"{where}:session")),
        preemptive_end_min=int(_require(session_raw, "preemptive_end_min", f"{where}:session")),
    )
    if session.close_time != "15:20":
        raise ConfigError(f"{where}: ALPHA_SHIELD KR 정규장 마감은 15:20 KST 입니다")
    if session.preemptive_end_min >= session.preemptive_start_min:
        raise ConfigError(f"{where}: session.preemptive_end_min 은 start_min 보다 작아야 합니다")
    if session.entry_close_buffer_min < session.preemptive_start_min:
        raise ConfigError(f"{where}: 신규 매수 금지가 선제 청산창보다 먼저 시작되어야 합니다")

    paper_raw = _require(raw, "paper", where)
    paper = KrPaperConfig(
        starting_cash_krw=_num(paper_raw, "starting_cash_krw", f"{where}:paper"),
        slippage_bps=_num(paper_raw, "slippage_bps", f"{where}:paper"),
        commission_bps=_num(paper_raw, "commission_bps", f"{where}:paper"),
        tax_bps=_num(paper_raw, "tax_bps", f"{where}:paper"),
    )
    return KrStrategyConfig(
        universe=Universe(weights),
        capital=capital,
        entry=_parse_entry(raw, where),
        add=_parse_add(raw, where),
        exit=_parse_exit(raw, where),
        session=session,
        paper=paper,
        names=names,
    )


def load_all(
    root: Path | None = None, mode: str | None = None, data_dir: str | None = None
) -> tuple[Settings, StrategyConfig, GuardsConfig]:
    root = (root or DEFAULT_ROOT).resolve()
    settings = load_settings(root=root, mode=mode, data_dir=data_dir)
    strategy = load_strategy(root / "config" / "strategy.yaml")
    guards = load_guards(root / "config" / "guards.yaml")
    return settings, strategy, guards
