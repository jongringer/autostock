"""미국 정규장 세션 — 개장/마감·조기폐장·소수점 주문 마감 판정.

live 모드의 단일 출처는 토스 `GET /api/v1/market-calendar/US` 이고,
API 를 쓸 수 없을 때는 `config/market_calendar_2026.json` 폴백을 쓴다.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Mapping, Protocol

from .clock import ET, KST, at_et, to_et, to_kst
from .config import GuardsConfig, KrSessionConfig

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class SessionWindow:
    """하루 세션 창.

    정규장(regular)은 판단의 기준이고, 프리·애프터·야간(23/5)은 표시·갭 판정용 보조 창이다.
    보조 창은 캘린더 설정(config/`market_calendar_*.json`)이나 토스 market-calendar/US
    응답에서 채운다 — 시각을 코드에 박지 않는다.
    """

    trading_date: date
    regular_start: datetime
    regular_end: datetime
    early_close: bool = False
    source: str = "static"
    pre_start: datetime | None = None
    pre_end: datetime | None = None
    post_start: datetime | None = None
    post_end: datetime | None = None
    overnight_start: datetime | None = None
    overnight_end: datetime | None = None

    # --- 기본 상태 ---------------------------------------------------------
    def is_open(self, now: datetime) -> bool:
        return self.regular_start <= to_et(now) < self.regular_end

    def is_closed(self, now: datetime) -> bool:
        return to_et(now) >= self.regular_end

    def is_before_open(self, now: datetime) -> bool:
        return to_et(now) < self.regular_start

    # --- 스펙 창 -----------------------------------------------------------
    def entry_window(
        self,
        open_delay_min: int = 15,
        close_buffer_min: int = 15,
        fractional_close_buffer_min: int = 60,
    ) -> tuple[datetime, datetime]:
        """신규 매수 가능 창: 개장 +15분 ~ 소수점 마감(15:00 ET) -15분 = 14:45 ET.

        스펙의 '마감 전 15분 유예(정규 14:45~15:00 / 조기 12:45~13:00)'는
        소수점 주문 마감 시각을 기준으로 한다 (그 뒤로는 금액·소수점 주문 자체가 불가).
        """
        return (
            self.regular_start + timedelta(minutes=open_delay_min),
            self.fractional_deadline(fractional_close_buffer_min) - timedelta(minutes=close_buffer_min),
        )

    def entry_allowed(
        self,
        now: datetime,
        open_delay_min: int = 15,
        close_buffer_min: int = 15,
        fractional_close_buffer_min: int = 60,
    ) -> bool:
        start, end = self.entry_window(open_delay_min, close_buffer_min, fractional_close_buffer_min)
        return start <= to_et(now) < end

    def fractional_deadline(self, close_buffer_min: int = 60) -> datetime:
        """소수점(금액 매수·소수 매도) 주문 마감.

        정규장은 종료 1시간 전(15:00 ET). 조기폐장일(13:00 ET)은 스펙대로 종료 시각까지
        소수점 주문·선제 청산 창(12:50~12:58 ET)을 쓴다.
        """
        if self.early_close:
            return self.regular_end
        return self.regular_end - timedelta(minutes=close_buffer_min)

    def fractional_sell_allowed(self, now: datetime, close_buffer_min: int = 60) -> bool:
        return self.regular_start <= to_et(now) < self.fractional_deadline(close_buffer_min)

    def forced_exit_window(
        self, now: datetime, close_buffer_min: int = 15, fractional_close_buffer_min: int = 60
    ) -> bool:
        """마감 전 15분(14:45~15:00 ET) — 신규 매수 금지, 청산만 허용."""
        start = self.fractional_deadline(fractional_close_buffer_min) - timedelta(minutes=close_buffer_min)
        return start <= to_et(now) < self.regular_end

    # --- v3.3 15:00 소수점 마감 프로토콜 ------------------------------------
    def preemptive_window(
        self,
        close_buffer_min: int = 60,
        start_min: int = 10,
        end_min: int = 2,
    ) -> tuple[datetime, datetime]:
        """선제 청산 창 — 14:50~14:58 ET (조기폐장 12:50~12:58 ET)."""
        deadline = self.fractional_deadline(close_buffer_min)
        return deadline - timedelta(minutes=start_min), deadline - timedelta(minutes=end_min)

    def in_preemptive_window(
        self,
        now: datetime,
        close_buffer_min: int = 60,
        start_min: int = 10,
        end_min: int = 2,
    ) -> bool:
        start, end = self.preemptive_window(close_buffer_min, start_min, end_min)
        return start <= to_et(now) < end

    def overnight_stop_allowed(self, now: datetime, open_min: int = 2) -> bool:
        """오버나잇 갭하락 손절 집행 시각(09:32 ET) 이후인가."""
        return to_et(now) >= self.regular_start + timedelta(minutes=open_min)

    def premarket_flush_allowed(self, now: datetime, open_gap_min: int = 2) -> bool:
        """프리마켓 예약 매도 집행 창 — 09:30~09:32 ET."""
        return self.regular_start <= to_et(now) < self.regular_start + timedelta(minutes=open_gap_min)

    def is_premarket(self, now: datetime) -> bool:
        """정규장 개장 전(당일 프리마켓)인가."""
        return to_et(now) < self.regular_start

    # --- 정규장 밖 창 (프리·애프터·야간) -----------------------------------
    @property
    def premarket_start(self) -> datetime | None:
        return self.pre_start

    @property
    def aftermarket_end(self) -> datetime | None:
        return self.post_end

    def in_premarket(self, now: datetime) -> bool:
        et = to_et(now)
        start = self.pre_start if self.pre_start is not None else self.regular_start.replace(hour=4, minute=0)
        return start <= et < self.regular_start

    def in_aftermarket(self, now: datetime) -> bool:
        et = to_et(now)
        end = self.post_end if self.post_end is not None else self.regular_end.replace(hour=20, minute=0)
        return self.regular_end <= et < end

    def in_overnight(self, now: datetime) -> bool:
        """나스닥 23/5 야간장(21:00 ET ~ 익일 03:55 ET) — 절대 시각 비교라 자정을 넘어도 맞는다."""
        if self.overnight_start is None or self.overnight_end is None:
            return False
        return self.overnight_start <= to_et(now) < self.overnight_end

    def extended_session(self, now: datetime) -> str:
        """지금이 어느 세션인가 — pre | regular | post | overnight | ""(휴장·그 밖)."""
        et = to_et(now)
        if self.regular_start <= et < self.regular_end:
            return "regular"
        if self.pre_start is not None and self.pre_start <= et < self.regular_start:
            return "pre"
        if et >= self.regular_end and (self.post_end is None or et < self.post_end):
            return "post"
        if self.in_overnight(et):
            return "overnight"
        return ""

    def minutes_to_close(self, now: datetime) -> int:
        return int((self.regular_end - to_et(now)).total_seconds() // 60)

    def to_dict(self) -> dict[str, object]:
        return {
            "trading_date": self.trading_date.isoformat(),
            "regular_start": self.regular_start.isoformat(),
            "regular_end": self.regular_end.isoformat(),
            "early_close": self.early_close,
            "source": self.source,
            "pre_start": None if self.pre_start is None else self.pre_start.isoformat(),
            "post_end": None if self.post_end is None else self.post_end.isoformat(),
            "overnight_start": None if self.overnight_start is None else self.overnight_start.isoformat(),
            "overnight_end": None if self.overnight_end is None else self.overnight_end.isoformat(),
        }


class MarketCalendar(Protocol):
    def session_on(self, day: date) -> SessionWindow | None: ...

    def is_trading_day(self, day: date) -> bool: ...

    def trading_days_between(self, start: date, end: date) -> int: ...

    def session_at(self, now: datetime) -> str: ...


class _BaseCalendar:
    """휴장일 집합 기반 공통 구현."""

    def __init__(self) -> None:
        self._session_cache: dict[date, SessionWindow | None] = {}

    # 구현체가 채운다
    holidays: frozenset[date] = frozenset()
    early_closes: dict[date, str] = {}

    def is_trading_day(self, day: date) -> bool:
        return day.weekday() < 5 and day not in self.holidays

    def session_on(self, day: date) -> SessionWindow | None:
        raise NotImplementedError

    def trading_days_between(self, start: date, end: date) -> int:
        """start(포함) ~ end(제외) 사이의 거래일 수. end 가 start 이전이면 음수."""
        if end < start:
            return -self.trading_days_between(end, start)
        count = 0
        cursor = start
        while cursor < end:
            if self.is_trading_day(cursor):
                count += 1
            cursor += timedelta(days=1)
        return count

    def session_at(self, now: datetime) -> str:
        """지금 세션 — pre | regular | post | overnight | "".

        야간장(21:00~03:55 ET)은 거래일 기준으로 자정을 넘으므로, 전일 야간은 이 날짜 창에서
        (21:00 전일 ~ 03:55 당일), 당일 저녁 야간은 익일 창에서 찾는다.
        """
        et = to_et(now)
        today = self.session_on(et.date())
        name = "" if today is None else today.extended_session(et)
        if name:
            return name
        tomorrow = self.session_on(et.date() + timedelta(days=1))
        if tomorrow is not None and tomorrow.in_overnight(et):
            return "overnight"
        return name


class StaticUsCalendar(_BaseCalendar):
    """`config/market_calendar_*.json` 기반 폴백 캘린더 (단일 파일·디렉터리·글롭 모두 지원)."""

    def __init__(self, config_path: Path | None = None) -> None:
        super().__init__()
        default_dir = Path(__file__).resolve().parents[2] / "config"
        target = Path(config_path) if config_path is not None else default_dir
        if "*" in target.name:
            files = sorted(target.parent.glob(target.name))
        elif target.is_dir():
            files = sorted(target.glob("market_calendar_*.json"))
        else:
            files = [target]
        if not files:
            raise FileNotFoundError(f"시장 캘린더 파일 없음: {target}")
        holidays: set[date] = set()
        early_closes: dict[date, str] = {}
        open_time = "09:30"
        close_time = "16:00"
        pre_open = "04:00"
        post_close = "20:00"
        overnight_open: str | None = None
        overnight_close: str | None = None
        overnight_since: date | None = None
        for file_path in files:
            raw = json.loads(Path(file_path).read_text(encoding="utf-8"))
            open_time = str(raw.get("regular", {}).get("open", open_time))
            close_time = str(raw.get("regular", {}).get("close", close_time))
            holidays.update(date.fromisoformat(item) for item in raw.get("holidays", []))
            early_closes.update(
                {date.fromisoformat(day): str(close) for day, close in raw.get("early_closes", {}).items()}
            )
            sessions = raw.get("sessions") or {}
            if sessions:
                pre_open = str((sessions.get("pre") or {}).get("open", pre_open))
                post_close = str((sessions.get("post") or {}).get("close", post_close))
                overnight = sessions.get("overnight") or {}
                overnight_open = None if overnight.get("open") is None else str(overnight["open"])
                overnight_close = (
                    None if overnight.get("close") is None else str(overnight["close"])
                )
                if overnight.get("since"):
                    overnight_since = date.fromisoformat(str(overnight["since"]))
        self.open_time = open_time
        self.close_time = close_time
        self.pre_open = pre_open
        self.post_close = post_close
        self.overnight_open = overnight_open
        self.overnight_close = overnight_close
        self.overnight_since = overnight_since
        self.holidays = frozenset(holidays)
        self.early_closes = early_closes
        self.source = f"static:{files[0].name}" if len(files) == 1 else f"static:{files[0].name}..{files[-1].name}"

    def session_on(self, day: date) -> SessionWindow | None:
        if day in self._session_cache:
            return self._session_cache[day]
        if not self.is_trading_day(day):
            self._session_cache[day] = None
            return None
        close = self.early_closes.get(day, self.close_time)
        overnight_ok = (
            self.overnight_open is not None
            and self.overnight_close is not None
            and (self.overnight_since is None or day >= self.overnight_since)
        )
        window = SessionWindow(
            trading_date=day,
            regular_start=at_et(day, self.open_time),
            regular_end=at_et(day, close),
            early_close=day in self.early_closes,
            source=self.source,
            pre_start=at_et(day, self.pre_open),
            pre_end=at_et(day, self.open_time),
            post_start=at_et(day, close),
            post_end=at_et(day, self.post_close),
            overnight_start=(
                at_et(day - timedelta(days=1), str(self.overnight_open)) if overnight_ok else None
            ),
            overnight_end=(
                at_et(day, str(self.overnight_close)) if overnight_ok else None
            ),
        )
        self._session_cache[day] = window
        return window


class TossUsCalendar(_BaseCalendar):
    """토스 market-calendar/US 기반 (live 권장). 실패 시 정적 캘린더 폴백."""

    def __init__(self, client, fallback: StaticUsCalendar | None = None) -> None:
        super().__init__()
        self.client = client
        self.fallback = fallback or StaticUsCalendar()
        self.holidays = self.fallback.holidays
        self.early_closes = self.fallback.early_closes
        self.source = "toss:market-calendar/US"

    def _fetch(self, day: date) -> SessionWindow | None:
        try:
            payload = self.client.get("/api/v1/market-calendar/US", params={"date": day.isoformat()})
        except Exception as exc:  # noqa: BLE001 - 캘린더 실패는 폴백
            LOG.warning("토스 캘린더 조회 실패 (%s): %s — 정적 캘린더로 폴백", day, exc)
            return self.fallback.session_on(day)
        today = (payload or {}).get("today") or {}
        regular = today.get("regularMarket")
        if not regular:
            return None
        start = datetime.fromisoformat(regular["startTime"]).astimezone(ET)
        end = datetime.fromisoformat(regular["endTime"]).astimezone(ET)

        def _at(block: object, key: str) -> datetime | None:
            raw = (block or {}).get(key) if isinstance(block, Mapping) else None
            return None if not raw else datetime.fromisoformat(str(raw)).astimezone(ET)

        pre = today.get("preMarket") or {}
        post = today.get("afterMarket") or {}
        day_market = today.get("dayMarket") or {}
        return SessionWindow(
            trading_date=day,
            regular_start=start,
            regular_end=end,
            early_close=(end.hour, end.minute) != (16, 0),
            source=self.source,
            pre_start=_at(pre, "startTime"),
            pre_end=start,
            post_start=end,
            post_end=_at(post, "endTime"),
            # 토스는 정규장 밖 네 번째 세션을 dayMarket(한국 낮 시간대 = 미국 야간)으로 내려준다.
            overnight_start=_at(day_market, "startTime"),
            overnight_end=_at(day_market, "endTime"),
        )

    def session_on(self, day: date) -> SessionWindow | None:
        if day in self._session_cache:
            return self._session_cache[day]
        # 거래일 판정은 토스 응답이 단일 출처다 (휴장이면 regularMarket 이 null).
        window = self._fetch(day)
        self._session_cache[day] = window
        return window


def build_calendar(mode: str, toss_client=None, root: Path | None = None) -> MarketCalendar:
    static = StaticUsCalendar(None if root is None else root / "config")
    if mode == "live" and toss_client is not None:
        return TossUsCalendar(toss_client, fallback=static)
    return static


class SessionGuard:
    """세션 가드 — 개장 15분·마감 15분 유예, 소수점 마감 1시간 전."""

    def __init__(self, calendar: MarketCalendar, config: GuardsConfig) -> None:
        self.calendar = calendar
        self.config = config.session

    def window_for(self, now: datetime) -> SessionWindow | None:
        return self.calendar.session_on(to_et(now).date())

    def evaluate(self, now: datetime) -> "SessionEvaluation":
        window = self.window_for(now)
        now = to_et(now)
        if window is None:
            return SessionEvaluation(window=None, is_open=False, reason="market-holiday")
        if now < window.regular_start:
            return SessionEvaluation(
                window=window, is_open=False, reason="before-open", extended=window.extended_session(now)
            )
        if now >= window.regular_end:
            return SessionEvaluation(
                window=window, is_open=False, reason="after-close", extended=window.extended_session(now)
            )
        open_delay = self.config.entry_open_delay_min
        close_buffer = self.config.entry_close_buffer_min
        entry_start, entry_end = window.entry_window(
            open_delay, close_buffer, self.config.fractional_close_buffer_min
        )
        if now < entry_start:
            return SessionEvaluation(
                window=window,
                is_open=True,
                reason="opening-grace",
                extended="regular",
                fractional_sell_allowed=window.fractional_sell_allowed(
                    now, self.config.fractional_close_buffer_min
                ),
            )
        if now >= entry_end:
            return SessionEvaluation(
                window=window,
                is_open=True,
                reason="closing-grace",
                entry_allowed=False,
                extended="regular",
                fractional_sell_allowed=window.fractional_sell_allowed(
                    now, self.config.fractional_close_buffer_min
                ),
            )
        return SessionEvaluation(
            window=window,
            is_open=True,
            entry_allowed=True,
            extended="regular",
            fractional_sell_allowed=window.fractional_sell_allowed(
                now, self.config.fractional_close_buffer_min
            ),
        )


@dataclass(frozen=True)
class KrSessionWindow:
    """한국장 정규장(연속매매) 한 거래일 — 09:00~15:20 KST."""

    trading_date: date
    regular_start: datetime
    regular_end: datetime
    single_price_auction_start: datetime | None = None
    source: str = "static"

    def is_open(self, now: datetime) -> bool:
        return self.regular_start <= to_kst(now) < self.regular_end

    def entry_window(self, open_delay_min: int = 5, close_buffer_min: int = 10) -> tuple[datetime, datetime]:
        """신규 매수 창: 개장 +5분 ~ 마감 10분 전(15:10 KST)."""
        return (
            self.regular_start + timedelta(minutes=open_delay_min),
            self.regular_end - timedelta(minutes=close_buffer_min),
        )

    def entry_allowed(self, now: datetime, open_delay_min: int = 5, close_buffer_min: int = 10) -> bool:
        start, end = self.entry_window(open_delay_min, close_buffer_min)
        return start <= to_kst(now) < end

    def preemptive_window(self, start_min: int = 10, end_min: int = 2) -> tuple[datetime, datetime]:
        """선제 청산/점검 창 — 15:10~15:18 KST."""
        return (
            self.regular_end - timedelta(minutes=start_min),
            self.regular_end - timedelta(minutes=end_min),
        )

    def in_preemptive_window(self, now: datetime, start_min: int = 10, end_min: int = 2) -> bool:
        start, end = self.preemptive_window(start_min, end_min)
        return start <= to_kst(now) < end

    def minutes_to_close(self, now: datetime) -> int:
        return int((self.regular_end - to_kst(now)).total_seconds() // 60)

    def to_dict(self) -> dict[str, object]:
        return {
            "trading_date": self.trading_date.isoformat(),
            "regular_start": self.regular_start.isoformat(),
            "regular_end": self.regular_end.isoformat(),
            "single_price_auction_start": (
                None if self.single_price_auction_start is None else self.single_price_auction_start.isoformat()
            ),
            "source": self.source,
        }


class StaticKrCalendar(_BaseCalendar):
    """`config/kr_market_calendar_2026.json` 기반 한국장 폴백 캘린더."""

    def __init__(self, config_path: Path | None = None) -> None:
        super().__init__()
        path = config_path or Path(__file__).resolve().parents[2] / "config" / "kr_market_calendar_2026.json"
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        regular = raw.get("regular") or {}
        self.open_time = str(regular.get("open", "09:00"))
        self.close_time = str(regular.get("close", "15:20"))
        self.auction_time = regular.get("single_price_auction")
        self.holidays = frozenset(date.fromisoformat(item) for item in raw.get("holidays", []))
        self.source = f"static:{Path(path).name}"

    @staticmethod
    def _at(day: date, hhmm: str) -> datetime:
        hour, minute = (int(part) for part in hhmm.split(":"))
        return datetime.combine(day, time(hour, minute), tzinfo=KST)

    def session_on(self, day: date) -> KrSessionWindow | None:
        if day in self._session_cache:
            return self._session_cache[day]
        if not self.is_trading_day(day):
            self._session_cache[day] = None
            return None
        window = KrSessionWindow(
            trading_date=day,
            regular_start=self._at(day, self.open_time),
            regular_end=self._at(day, self.close_time),
            single_price_auction_start=(
                None if not self.auction_time else self._at(day, str(self.auction_time))
            ),
            source=self.source,
        )
        self._session_cache[day] = window
        return window


class TossKrCalendar(_BaseCalendar):
    """토스 `GET /api/v1/market-calendar/KR` 기반 (live 권장). 실패 시 정적 캘린더 폴백."""

    def __init__(self, client, fallback: StaticKrCalendar | None = None) -> None:
        super().__init__()
        self.client = client
        self.fallback = fallback or StaticKrCalendar()
        self.holidays = self.fallback.holidays
        self.source = "toss:market-calendar/KR"

    def _fetch(self, day: date) -> KrSessionWindow | None:
        try:
            payload = self.client.get("/api/v1/market-calendar/KR", params={"date": day.isoformat()})
        except Exception as exc:  # noqa: BLE001 - 캘린더 실패는 폴백
            LOG.warning("토스 KR 캘린더 조회 실패 (%s): %s — 정적 캘린더로 폴백", day, exc)
            return self.fallback.session_on(day)
        today = (payload or {}).get("today") or {}
        regular = ((today.get("integrated") or {}).get("regularMarket")) or None
        if not regular:
            return None
        start = datetime.fromisoformat(regular["startTime"]).astimezone(KST)
        end = datetime.fromisoformat(regular["endTime"]).astimezone(KST)
        auction_raw = regular.get("singlePriceAuctionStartTime")
        auction = datetime.fromisoformat(auction_raw).astimezone(KST) if auction_raw else None
        return KrSessionWindow(
            trading_date=day,
            regular_start=start,
            # 종가단일가(15:20~15:30)는 연속매매가 아니므로 정규장 끝을 단일가 시작으로 자른다.
            regular_end=auction if auction is not None else min(end, start.replace(hour=15, minute=20)),
            single_price_auction_start=auction,
            source=self.source,
        )

    def session_on(self, day: date) -> KrSessionWindow | None:
        if day in self._session_cache:
            return self._session_cache[day]
        window = self._fetch(day)
        self._session_cache[day] = window
        return window


class KrSessionGuard:
    """한국장 세션 가드 — 신규 매수 09:05~15:10, 선제 청산 15:10~15:18 KST."""

    def __init__(self, calendar: MarketCalendar, config: KrSessionConfig) -> None:
        self.calendar = calendar
        self.config = config

    def window_for(self, now: datetime) -> KrSessionWindow | None:
        return self.calendar.session_on(to_kst(now).date())

    def evaluate(self, now: datetime) -> "KrSessionEvaluation":
        kst = to_kst(now)
        window = self.window_for(now)
        if window is None:
            return KrSessionEvaluation(window=None, is_open=False, reason="market-holiday")
        if kst < window.regular_start:
            return KrSessionEvaluation(window=window, is_open=False, reason="before-open")
        if kst >= window.regular_end:
            return KrSessionEvaluation(window=window, is_open=False, reason="after-close")
        preemptive = window.in_preemptive_window(
            now, self.config.preemptive_start_min, self.config.preemptive_end_min
        )
        if preemptive:
            return KrSessionEvaluation(
                window=window, is_open=True, entry_allowed=False, preemptive=True, reason="preemptive-window"
            )
        if not window.entry_allowed(now, self.config.entry_open_delay_min, self.config.entry_close_buffer_min):
            start, _end = window.entry_window(self.config.entry_open_delay_min, self.config.entry_close_buffer_min)
            reason = "opening-grace" if kst < start else "closing-grace"
            return KrSessionEvaluation(window=window, is_open=True, entry_allowed=False, reason=reason)
        return KrSessionEvaluation(window=window, is_open=True, entry_allowed=True, reason="")


@dataclass(frozen=True)
class KrSessionEvaluation:
    window: KrSessionWindow | None
    is_open: bool
    entry_allowed: bool = False
    preemptive: bool = False
    reason: str = ""

    @property
    def can_trade_sell(self) -> bool:
        """청산은 장중이면 항상 시도한다 (fail-open)."""
        return self.is_open

    def to_dict(self) -> dict[str, object]:
        return {
            "is_open": self.is_open,
            "entry_allowed": self.entry_allowed,
            "preemptive": self.preemptive,
            "reason": self.reason,
            "window": None if self.window is None else self.window.to_dict(),
        }


@dataclass(frozen=True)
class SessionEvaluation:
    window: SessionWindow | None
    is_open: bool
    entry_allowed: bool = False
    fractional_sell_allowed: bool = False
    reason: str = ""
    extended: str = ""  # pre | regular | post | overnight | "" — 표시·갭 판정용

    @property
    def can_trade_sell(self) -> bool:
        """매도(청산)는 세션 중이면 항상 시도한다 (fail-open)."""
        return self.is_open

    def to_dict(self) -> dict[str, object]:
        return {
            "is_open": self.is_open,
            "entry_allowed": self.entry_allowed,
            "fractional_sell_allowed": self.fractional_sell_allowed,
            "reason": self.reason,
            "extended": self.extended,
            "window": None if self.window is None else self.window.to_dict(),
        }
