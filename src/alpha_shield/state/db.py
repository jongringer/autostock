"""SQLite 상태 저장 (WAL)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS positions (
    symbol            TEXT PRIMARY KEY,
    qty               TEXT NOT NULL,
    avg_price         TEXT NOT NULL,
    entry_at          TEXT NOT NULL,
    first_entry_date  TEXT NOT NULL,
    entry_vix         TEXT,
    tp_target_pct     TEXT NOT NULL,
    add_count         INTEGER NOT NULL DEFAULT 0,
    last_add_at       TEXT,
    entry_mode        TEXT NOT NULL DEFAULT 'pullback'
);

CREATE TABLE IF NOT EXISTS signals (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol        TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    score         TEXT,
    threshold_pct TEXT,
    status        TEXT NOT NULL DEFAULT 'PENDING'
);

CREATE TABLE IF NOT EXISTS cooldowns (
    symbol    TEXT PRIMARY KEY,
    until_at  TEXT NOT NULL,
    reason    TEXT
);

CREATE TABLE IF NOT EXISTS orders (
    client_order_id TEXT PRIMARY KEY,
    broker_order_id TEXT,
    symbol          TEXT NOT NULL,
    side            TEXT NOT NULL,
    mode            TEXT NOT NULL,
    amount_usd      TEXT,
    qty             TEXT,
    status          TEXT NOT NULL,
    filled_qty      TEXT NOT NULL DEFAULT '0',
    avg_price       TEXT,
    filled_amount   TEXT,
    commission      TEXT NOT NULL DEFAULT '0',
    tax             TEXT NOT NULL DEFAULT '0',
    reason          TEXT,
    error_code      TEXT,
    message         TEXT,
    created_at      TEXT NOT NULL,
    filled_at       TEXT
);
CREATE INDEX IF NOT EXISTS idx_orders_created ON orders(created_at);
CREATE INDEX IF NOT EXISTS idx_orders_symbol ON orders(symbol);

CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS day_state (
    trade_date          TEXT PRIMARY KEY,
    equity_open         TEXT NOT NULL,
    buys_halted_reason  TEXT,
    realized_pnl        TEXT NOT NULL DEFAULT '0',
    updated_at          TEXT NOT NULL
);

-- 입출금 원장: 투자 성과(수익률·MDD)를 '입금'과 분리해 계산하기 위한 기록.
--  kind = DEPOSIT | WITHDRAWAL · source = manual(사용자 입력) | auto(잔고 증가분 감지) | initial(모의매매 시작금)
--  currency = USD(미국장) | KRW(코스피) — 통화별로 분리 기록·조회한다.
CREATE TABLE IF NOT EXISTS cashflows (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT NOT NULL,
    trade_date  TEXT NOT NULL,
    kind        TEXT NOT NULL,
    amount_usd  TEXT NOT NULL,
    note        TEXT,
    source      TEXT NOT NULL DEFAULT 'manual',
    currency    TEXT NOT NULL DEFAULT 'USD'
);
CREATE INDEX IF NOT EXISTS idx_cashflows_at ON cashflows(at);

-- 자산 곡선: 매 사이클(또는 화면 갱신)의 계좌 총자산·예수금·누적 순입금 스냅샷.
CREATE TABLE IF NOT EXISTS equity_history (
    at            TEXT PRIMARY KEY,
    trade_date    TEXT NOT NULL,
    equity_usd    TEXT NOT NULL,
    cash_usd      TEXT NOT NULL,
    net_flow_usd  TEXT NOT NULL DEFAULT '0',
    mode          TEXT NOT NULL DEFAULT 'paper'
);
CREATE INDEX IF NOT EXISTS idx_equity_date ON equity_history(trade_date);
"""


def migrate(conn: sqlite3.Connection) -> None:
    """예전 DB 를 그대로 열 수 있게 빠진 열(column)을 보충한다.

    2026-11 코스피(원화) 원장이 붙으면서 `cashflows.currency` 가 추가됐다.
    기존 기록은 모두 미국장 달러이므로 DEFAULT 'USD' 로 채운다.
    """

    def columns(table: str) -> set[str]:
        try:
            return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        except sqlite3.Error:
            return set()

    tables = {
        row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    if "cashflows" in tables:
        cols = columns("cashflows")
        if "currency" not in cols:
            conn.execute("ALTER TABLE cashflows ADD COLUMN currency TEXT NOT NULL DEFAULT 'USD'")
    if "positions" in tables:
        cols = columns("positions")
        if "entry_mode" not in cols:
            conn.execute("ALTER TABLE positions ADD COLUMN entry_mode TEXT NOT NULL DEFAULT 'pullback'")


class Database:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def initialize(self) -> None:
        conn = self.connect()
        try:
            conn.executescript(SCHEMA)
            migrate(conn)
        finally:
            conn.close()
