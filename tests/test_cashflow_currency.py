"""입출금 원장 통화 분리(USD/KRW) 테스트 — 코스피 원화 원장과 미국장 달러 원장."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from decimal import Decimal

from alpha_shield.clock import KST
from alpha_shield.reporting.performance import (
    ensure_initial_deposit,
    record_cashflow,
    summarize,
)
from alpha_shield.state.db import Database
from alpha_shield.state.repo import Repo


def d(value: object) -> Decimal:
    return Decimal(str(value))


def kst(hour: int = 10) -> datetime:
    return datetime(2026, 12, 1, hour, 0, tzinfo=KST)


def build_repo(tmp_path) -> Repo:
    database = Database(tmp_path / "state.db")
    database.initialize()
    return Repo(database)


def test_cashflow_records_currency_and_filters(tmp_path):
    repo = build_repo(tmp_path)
    try:
        record_cashflow(repo, at=kst(), kind="DEPOSIT", amount_usd=d("380"), currency="USD", note="달러 입금")
        record_cashflow(repo, at=kst(), kind="DEPOSIT", amount_usd=d("1000000"), currency="KRW", note="원화 입금")
        record_cashflow(repo, at=kst(), kind="WITHDRAWAL", amount_usd=d("200000"), currency="KRW", note="원화 출금")

        assert len(repo.cashflows()) == 3
        usd_flows = repo.cashflows(currency="USD")
        krw_flows = repo.cashflows(currency="KRW")
        assert [flow.note for flow in usd_flows] == ["달러 입금"]
        assert [flow.note for flow in krw_flows] == ["원화 입금", "원화 출금"]
        assert {flow.currency for flow in usd_flows} == {"USD"}
        assert {flow.currency for flow in krw_flows} == {"KRW"}

        assert repo.net_cashflow(currency="USD") == d("380")
        assert repo.net_cashflow(currency="KRW") == d("800000")
        totals = repo.cashflow_totals("KRW")
        assert totals == {"deposits": d("1000000"), "withdrawals": d("200000"), "net": d("800000")}
    finally:
        repo.close()


def test_cashflow_defaults_to_usd(tmp_path):
    repo = build_repo(tmp_path)
    try:
        flow = record_cashflow(repo, at=kst(), kind="DEPOSIT", amount_usd=d("100"))
        assert flow.currency == "USD"
        assert flow.amount == d("100")
        assert flow.signed == d("100")
    finally:
        repo.close()


def test_cashflow_rejects_unknown_currency(tmp_path):
    repo = build_repo(tmp_path)
    try:
        try:
            repo.add_cashflow(at=kst(), trade_date=date(2026, 12, 1), kind="DEPOSIT", amount_usd=d("1"), currency="JPY")
        except ValueError as exc:
            assert "통화" in str(exc)
        else:  # pragma: no cover
            raise AssertionError("알 수 없는 통화가 통과했습니다")
    finally:
        repo.close()


def test_initial_deposit_is_recorded_per_currency(tmp_path):
    repo = build_repo(tmp_path)
    try:
        ensure_initial_deposit(repo, at=kst(), equity_usd=d("1000000"), currency="KRW", tolerance=d("100"))
        assert repo.net_cashflow(currency="KRW") == d("1000000")
        assert repo.net_cashflow(currency="USD") == d("0")
        # KRW 원장은 채워졌지만 USD 기준점은 아직 없다
        assert ensure_initial_deposit(repo, at=kst(), equity_usd=d("380"), currency="USD") is not None
        assert repo.net_cashflow(currency="USD") == d("380")
    finally:
        repo.close()


def test_summarize_marks_currency_and_flow_currency(tmp_path):
    repo = build_repo(tmp_path)
    try:
        record_cashflow(repo, at=kst(), kind="DEPOSIT", amount_usd=d("1000000"), currency="KRW")
        board = summarize(repo, equity_usd=d("1000000"), cash_usd=d("1000000"), now=kst(), period="all", currency="KRW")
        assert board["currency"] == "KRW"
        assert board["market"] == "KR"
        assert board["net_contributed_usd"] == "1000000.00"
        assert board["pnl_usd"] == "0.00"
        assert board["cashflows"][0]["currency"] == "KRW"
    finally:
        repo.close()


def test_legacy_database_gets_currency_column(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE cashflows (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            at TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            kind TEXT NOT NULL,
            amount_usd TEXT NOT NULL,
            note TEXT,
            source TEXT NOT NULL DEFAULT 'manual'
        );
        INSERT INTO cashflows (at, trade_date, kind, amount_usd, note, source)
        VALUES ('2026-11-01T10:00:00+09:00', '2026-11-01', 'DEPOSIT', '380', '기존 기록', 'initial');
        """
    )
    conn.commit()
    conn.close()

    repo = Repo(Database(path))
    try:
        flows = repo.cashflows()
        assert len(flows) == 1
        assert flows[0].currency == "USD"      # 예전 기록은 모두 달러
        assert flows[0].amount_usd == d("380")
    finally:
        repo.close()
