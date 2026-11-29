"""한국장 세션 가드 — 09:00~15:20 KST, 신규 매수 09:05~15:10, 선제 청산 15:10~15:18."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from alpha_shield.calendar import KrSessionGuard, StaticKrCalendar
from alpha_shield.clock import KST
from alpha_shield.config import load_strategy_kr

from helpers import ROOT

CALENDAR = ROOT / "config" / "kr_market_calendar_2026.json"


def kst(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=KST)


@pytest.fixture()
def guard() -> KrSessionGuard:
    return KrSessionGuard(StaticKrCalendar(CALENDAR), load_strategy_kr().session)


def test_weekend_is_holiday(guard):
    session = guard.evaluate(kst(2026, 12, 5, 10, 0))  # 토요일
    assert session.is_open is False
    assert session.reason == "market-holiday"


def test_configured_holiday_is_holiday(guard):
    session = guard.evaluate(kst(2026, 12, 25, 10, 0))  # 성탄절
    assert session.is_open is False
    assert session.reason == "market-holiday"


def test_before_open(guard):
    session = guard.evaluate(kst(2026, 12, 1, 8, 59))
    assert session.is_open is False
    assert session.reason == "before-open"


def test_opening_grace_blocks_entries(guard):
    session = guard.evaluate(kst(2026, 12, 1, 9, 3))
    assert session.is_open is True
    assert session.entry_allowed is False
    assert session.reason == "opening-grace"


def test_entry_allowed_after_five_minutes(guard):
    session = guard.evaluate(kst(2026, 12, 1, 9, 5))
    assert session.is_open is True
    assert session.entry_allowed is True
    assert session.reason == ""


def test_entry_open_in_midday(guard):
    session = guard.evaluate(kst(2026, 12, 1, 13, 30))
    assert session.entry_allowed is True


def test_preemptive_window_starts_1510(guard):
    session = guard.evaluate(kst(2026, 12, 1, 15, 10))
    assert session.is_open is True
    assert session.preemptive is True
    assert session.entry_allowed is False
    assert session.reason == "preemptive-window"


def test_closing_grace_after_preemptive_window(guard):
    session = guard.evaluate(kst(2026, 12, 1, 15, 18))
    assert session.is_open is True
    assert session.entry_allowed is False
    assert session.preemptive is False
    assert session.reason == "closing-grace"


def test_after_close(guard):
    session = guard.evaluate(kst(2026, 12, 1, 15, 20))
    assert session.is_open is False
    assert session.reason == "after-close"


def test_window_reports_minutes_to_close(guard):
    session = guard.evaluate(kst(2026, 12, 1, 15, 0))
    assert session.window is not None
    assert session.window.minutes_to_close(kst(2026, 12, 1, 15, 0)) == 20


def test_trading_days_between_skips_weekend_and_holiday():
    calendar = StaticKrCalendar(CALENDAR)
    # 2026-12-24(목) ~ 2026-12-28(월): 25일은 성탄절, 26~27 주말
    assert calendar.trading_days_between(date(2026, 12, 24), date(2026, 12, 28)) == 1


def test_single_price_auction_time_is_recorded():
    calendar = StaticKrCalendar(CALENDAR)
    window = calendar.session_on(date(2026, 12, 1))
    assert window is not None
    assert window.single_price_auction_start is not None
    assert window.single_price_auction_start.strftime("%H:%M") == "15:20"
