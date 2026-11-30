"""상태 저장소 — 포지션·신호·쿨다운·주문 원장·일일 상태."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Iterable, Mapping

from ..models import OrderRequest, OrderResult, Position
from ..numeric import ZERO, dec
from .db import SCHEMA, Database, migrate


@dataclass(frozen=True)
class SignalRecord:
    id: int
    symbol: str
    created_at: datetime
    expires_at: datetime
    score: Decimal | None
    threshold_pct: Decimal | None
    status: str


@dataclass(frozen=True)
class OrderRecord:
    client_order_id: str
    broker_order_id: str | None
    symbol: str
    side: str
    mode: str
    amount_usd: Decimal | None
    qty: Decimal | None
    status: str
    filled_qty: Decimal
    avg_price: Decimal | None
    filled_amount: Decimal | None
    commission: Decimal
    tax: Decimal
    reason: str
    error_code: str | None
    message: str
    created_at: datetime
    filled_at: datetime | None


@dataclass(frozen=True)
class DayState:
    trade_date: date
    equity_open: Decimal
    buys_halted_reason: str | None
    realized_pnl: Decimal
    updated_at: datetime


CASHFLOW_KINDS = ("DEPOSIT", "WITHDRAWAL")
CASHFLOW_CURRENCIES = ("USD", "KRW")


@dataclass(frozen=True)
class Cashflow:
    id: int
    at: datetime
    kind: str
    amount_usd: Decimal
    note: str
    source: str
    currency: str = "USD"

    @property
    def amount(self) -> Decimal:
        """원 통화 금액(미국장 USD · 코스피 KRW)."""
        return self.amount_usd

    @property
    def signed_usd(self) -> Decimal:
        """입금은 +, 출금은 -."""
        return self.amount_usd if self.kind == "DEPOSIT" else -self.amount_usd

    @property
    def signed(self) -> Decimal:
        return self.signed_usd


@dataclass(frozen=True)
class EquityPoint:
    at: datetime
    trade_date: date
    equity_usd: Decimal
    cash_usd: Decimal
    net_flow_usd: Decimal
    mode: str


def _dt(value: str | None) -> datetime | None:
    return None if not value else datetime.fromisoformat(value)


class Repo:
    def __init__(self, database: Database) -> None:
        self.database = database
        self.conn = database.connect()
        # 초기화가 안 된 DB 로 들어와도 안전하게
        self.conn.executescript(SCHEMA)
        migrate(self.conn)

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:  # pragma: no cover
            pass

    # ------------------------------------------------------------------ 포지션
    def positions(self) -> list[Position]:
        rows = self.conn.execute("SELECT * FROM positions ORDER BY symbol").fetchall()
        return [self._position_from_row(row) for row in rows]

    def position(self, symbol: str) -> Position | None:
        row = self.conn.execute("SELECT * FROM positions WHERE symbol=?", (symbol,)).fetchone()
        return None if row is None else self._position_from_row(row)

    @staticmethod
    def _position_from_row(row) -> Position:
        keys = row.keys() if hasattr(row, "keys") else ()
        return Position(
            symbol=row["symbol"],
            qty=dec(row["qty"]),
            avg_price=dec(row["avg_price"]),
            entry_at=datetime.fromisoformat(row["entry_at"]),
            first_entry_date=date.fromisoformat(row["first_entry_date"]),
            entry_vix=None if row["entry_vix"] is None else dec(row["entry_vix"]),
            tp_target_pct=dec(row["tp_target_pct"]),
            add_count=int(row["add_count"]),
            last_add_at=None if row["last_add_at"] is None else datetime.fromisoformat(row["last_add_at"]),
            entry_mode=str(row["entry_mode"] or "pullback") if "entry_mode" in keys else "pullback",
        )

    def save_position(self, position: Position) -> None:
        self.conn.execute(
            """
            INSERT INTO positions (symbol, qty, avg_price, entry_at, first_entry_date, entry_vix,
                                   tp_target_pct, add_count, last_add_at, entry_mode)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol) DO UPDATE SET
                qty=excluded.qty, avg_price=excluded.avg_price, entry_at=excluded.entry_at,
                first_entry_date=excluded.first_entry_date, entry_vix=excluded.entry_vix,
                tp_target_pct=excluded.tp_target_pct, add_count=excluded.add_count,
                last_add_at=excluded.last_add_at, entry_mode=excluded.entry_mode
            """,
            (
                position.symbol,
                str(position.qty),
                str(position.avg_price),
                position.entry_at.isoformat(),
                position.first_entry_date.isoformat(),
                None if position.entry_vix is None else str(position.entry_vix),
                str(position.tp_target_pct),
                position.add_count,
                None if position.last_add_at is None else position.last_add_at.isoformat(),
                getattr(position, "entry_mode", "pullback") or "pullback",
            ),
        )

    def delete_position(self, symbol: str) -> None:
        self.conn.execute("DELETE FROM positions WHERE symbol=?", (symbol,))

    # ------------------------------------------------------------------ 신호
    def add_signal(
        self,
        symbol: str,
        created_at: datetime,
        expires_at: datetime,
        score: Decimal | None,
        threshold_pct: Decimal | None,
    ) -> int:
        cursor = self.conn.execute(
            "INSERT INTO signals (symbol, created_at, expires_at, score, threshold_pct, status)"
            " VALUES (?, ?, ?, ?, ?, 'PENDING')",
            (
                symbol,
                created_at.isoformat(),
                expires_at.isoformat(),
                None if score is None else str(score),
                None if threshold_pct is None else str(threshold_pct),
            ),
        )
        return int(cursor.lastrowid)

    def signals(self, status: str = "PENDING") -> list[SignalRecord]:
        rows = self.conn.execute(
            "SELECT * FROM signals WHERE status=? ORDER BY created_at", (status,)
        ).fetchall()
        return [
            SignalRecord(
                id=int(row["id"]),
                symbol=row["symbol"],
                created_at=datetime.fromisoformat(row["created_at"]),
                expires_at=datetime.fromisoformat(row["expires_at"]),
                score=None if row["score"] is None else dec(row["score"]),
                threshold_pct=None if row["threshold_pct"] is None else dec(row["threshold_pct"]),
                status=row["status"],
            )
            for row in rows
        ]

    def set_signal_status(self, signal_id: int, status: str) -> None:
        self.conn.execute("UPDATE signals SET status=? WHERE id=?", (status, signal_id))

    def latest_signal(self, symbol: str) -> SignalRecord | None:
        row = self.conn.execute(
            "SELECT * FROM signals WHERE symbol=? ORDER BY id DESC LIMIT 1", (symbol,)
        ).fetchone()
        if row is None:
            return None
        return SignalRecord(
            id=int(row["id"]),
            symbol=row["symbol"],
            created_at=datetime.fromisoformat(row["created_at"]),
            expires_at=datetime.fromisoformat(row["expires_at"]),
            score=None if row["score"] is None else dec(row["score"]),
            threshold_pct=None if row["threshold_pct"] is None else dec(row["threshold_pct"]),
            status=row["status"],
        )

    # ------------------------------------------------------------------ 쿨다운
    def set_cooldown(self, symbol: str, until_at: datetime, reason: str = "exit") -> None:
        self.conn.execute(
            "INSERT INTO cooldowns (symbol, until_at, reason) VALUES (?, ?, ?)"
            " ON CONFLICT(symbol) DO UPDATE SET until_at=excluded.until_at, reason=excluded.reason",
            (symbol, until_at.isoformat(), reason),
        )

    def cooldown_until(self, symbol: str) -> datetime | None:
        row = self.conn.execute("SELECT until_at FROM cooldowns WHERE symbol=?", (symbol,)).fetchone()
        return None if row is None else datetime.fromisoformat(row["until_at"])

    def cooldown_reason(self, symbol: str) -> str | None:
        row = self.conn.execute("SELECT reason FROM cooldowns WHERE symbol=?", (symbol,)).fetchone()
        return None if row is None else row["reason"]

    def clear_cooldown(self, symbol: str) -> None:
        self.conn.execute("DELETE FROM cooldowns WHERE symbol=?", (symbol,))

    # ------------------------------------------------------------------ 주문 원장
    def record_order(
        self,
        request: OrderRequest,
        result: OrderResult,
        *,
        mode: str,
        created_at: datetime,
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO orders (client_order_id, broker_order_id, symbol, side, mode, amount_usd, qty,
                                status, filled_qty, avg_price, filled_amount, commission, tax, reason,
                                error_code, message, created_at, filled_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(client_order_id) DO UPDATE SET
                broker_order_id=excluded.broker_order_id, status=excluded.status,
                filled_qty=excluded.filled_qty, avg_price=excluded.avg_price,
                filled_amount=excluded.filled_amount, commission=excluded.commission,
                tax=excluded.tax, error_code=excluded.error_code, message=excluded.message,
                filled_at=excluded.filled_at
            """,
            (
                request.client_order_id,
                result.broker_order_id,
                request.symbol,
                request.side,
                mode,
                None if request.amount_usd is None else str(request.amount_usd),
                None if request.qty is None else str(request.qty),
                result.status,
                str(result.filled_qty),
                None if result.avg_price is None else str(result.avg_price),
                None if result.filled_amount is None else str(result.filled_amount),
                str(result.commission),
                str(result.tax),
                request.reason,
                result.error_code,
                result.message,
                created_at.isoformat(),
                None if result.filled_at is None else result.filled_at.isoformat(),
            ),
        )

    def order_by_client_id(self, client_order_id: str) -> OrderRecord | None:
        row = self.conn.execute(
            "SELECT * FROM orders WHERE client_order_id=?", (client_order_id,)
        ).fetchone()
        return None if row is None else self._order_from_row(row)

    @staticmethod
    def _order_from_row(row) -> OrderRecord:
        return OrderRecord(
            client_order_id=row["client_order_id"],
            broker_order_id=row["broker_order_id"],
            symbol=row["symbol"],
            side=row["side"],
            mode=row["mode"],
            amount_usd=None if row["amount_usd"] is None else dec(row["amount_usd"]),
            qty=None if row["qty"] is None else dec(row["qty"]),
            status=row["status"],
            filled_qty=dec(row["filled_qty"]),
            avg_price=None if row["avg_price"] is None else dec(row["avg_price"]),
            filled_amount=None if row["filled_amount"] is None else dec(row["filled_amount"]),
            commission=dec(row["commission"]),
            tax=dec(row["tax"]),
            reason=row["reason"] or "",
            error_code=row["error_code"],
            message=row["message"] or "",
            created_at=datetime.fromisoformat(row["created_at"]),
            filled_at=None if row["filled_at"] is None else datetime.fromisoformat(row["filled_at"]),
        )

    def orders_since(self, since: datetime) -> list[OrderRecord]:
        rows = self.conn.execute(
            "SELECT * FROM orders WHERE created_at >= ? ORDER BY created_at", (since.isoformat(),)
        ).fetchall()
        return [self._order_from_row(row) for row in rows]

    def orders_between(self, start: datetime, end: datetime) -> list[OrderRecord]:
        rows = self.conn.execute(
            "SELECT * FROM orders WHERE created_at >= ? AND created_at < ? ORDER BY created_at",
            (start.isoformat(), end.isoformat()),
        ).fetchall()
        return [self._order_from_row(row) for row in rows]

    def pending_orders(self) -> list[OrderRecord]:
        rows = self.conn.execute(
            "SELECT * FROM orders WHERE status IN ('PENDING','PARTIAL_FILLED','PENDING_CANCEL','PENDING_REPLACE')"
            " ORDER BY created_at"
        ).fetchall()
        return [self._order_from_row(row) for row in rows]

    def filled_orders(self, start: datetime | None = None, end: datetime | None = None) -> list[OrderRecord]:
        sql = "SELECT * FROM orders WHERE status IN ('FILLED','PARTIAL_FILLED')"
        params: list[str] = []
        if start is not None:
            sql += " AND created_at >= ?"
            params.append(start.isoformat())
        if end is not None:
            sql += " AND created_at < ?"
            params.append(end.isoformat())
        sql += " ORDER BY created_at"
        rows = self.conn.execute(sql, params).fetchall()
        return [self._order_from_row(row) for row in rows]

    def count_orders(self, since: datetime, symbol: str | None = None, side: str | None = None) -> int:
        sql = "SELECT COUNT(*) AS n FROM orders WHERE created_at >= ?"
        params: list[str] = [since.isoformat()]
        if symbol is not None:
            sql += " AND symbol=?"
            params.append(symbol)
        if side is not None:
            sql += " AND side=?"
            params.append(side)
        row = self.conn.execute(sql, params).fetchone()
        return int(row["n"])

    # ------------------------------------------------------------------ kv / 일일 상태
    def kv_get(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return default if row is None else row["value"]

    def kv_set(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )

    def kv_get_json(self, key: str, default: object | None = None) -> object | None:
        raw = self.kv_get(key)
        if raw is None:
            return default
        try:
            return json.loads(raw)
        except ValueError:
            return default

    def kv_set_json(self, key: str, value: object) -> None:
        self.kv_set(key, json.dumps(value, ensure_ascii=False))

    def day_state(self, trade_date: date) -> DayState | None:
        row = self.conn.execute(
            "SELECT * FROM day_state WHERE trade_date=?", (trade_date.isoformat(),)
        ).fetchone()
        if row is None:
            return None
        return DayState(
            trade_date=date.fromisoformat(row["trade_date"]),
            equity_open=dec(row["equity_open"]),
            buys_halted_reason=row["buys_halted_reason"],
            realized_pnl=dec(row["realized_pnl"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    def clear_day_state(self) -> int:
        """당일 기준 자산(일손실 가드의 분모)을 비운다 — 원금 기준을 다시 잡을 때 쓴다."""
        cursor = self.conn.execute("DELETE FROM day_state")
        return int(cursor.rowcount or 0)

    def ensure_day_state(self, trade_date: date, equity_open: Decimal, now: datetime) -> DayState:
        existing = self.day_state(trade_date)
        if existing is not None:
            return existing
        self.conn.execute(
            "INSERT INTO day_state (trade_date, equity_open, buys_halted_reason, realized_pnl, updated_at)"
            " VALUES (?, ?, NULL, '0', ?)",
            (trade_date.isoformat(), str(equity_open), now.isoformat()),
        )
        self.kv_set_json(
            "day_open_flow",
            {"date": trade_date.isoformat(), "net_flow": str(self.external_net_cashflow())},
        )
        return DayState(trade_date, equity_open, None, ZERO, now)

    def effective_day_open(self, trade_date: date, equity_open: Decimal | None) -> Decimal | None:
        """장중 추가 입금·출금을 보정한 당일 기준 자산."""
        if equity_open is None:
            return None
        anchor = self.kv_get_json("day_open_flow")
        if isinstance(anchor, dict) and anchor.get("date") == trade_date.isoformat() and "net_flow" in anchor:
            delta = self.external_net_cashflow() - dec(anchor["net_flow"])
            return equity_open + delta
        return equity_open

    def halt_buys(self, trade_date: date, reason: str, now: datetime) -> None:
        self.conn.execute(
            "UPDATE day_state SET buys_halted_reason=?, updated_at=? WHERE trade_date=?",
            (reason, now.isoformat(), trade_date.isoformat()),
        )

    def add_realized_pnl(self, trade_date: date, amount: Decimal, now: datetime) -> None:
        state = self.day_state(trade_date)
        current = state.realized_pnl if state is not None else ZERO
        self.conn.execute(
            "UPDATE day_state SET realized_pnl=?, updated_at=? WHERE trade_date=?",
            (str(current + amount), now.isoformat(), trade_date.isoformat()),
        )

    # ------------------------------------------------------------------ 입출금
    def add_cashflow(
        self,
        *,
        at: datetime,
        trade_date: date,
        kind: str,
        amount_usd: Decimal,
        note: str = "",
        source: str = "manual",
        currency: str = "USD",
    ) -> int:
        """입금(DEPOSIT)·출금(WITHDRAWAL) 한 건 기록. 금액은 양수로 넘긴다.

        `currency` 로 미국장(USD)과 코스피(KRW)를 분리해 기록한다.
        """
        if kind not in CASHFLOW_KINDS:
            raise ValueError(f"알 수 없는 입출금 종류: {kind}")
        code = str(currency).upper()
        if code not in CASHFLOW_CURRENCIES:
            raise ValueError(f"알 수 없는 입출금 통화: {currency}")
        if amount_usd <= ZERO:
            raise ValueError("입출금 금액은 0보다 커야 합니다")
        cursor = self.conn.execute(
            "INSERT INTO cashflows (at, trade_date, kind, amount_usd, note, source, currency)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (at.isoformat(), trade_date.isoformat(), kind, str(amount_usd), note, source, code),
        )
        return int(cursor.lastrowid)

    def cashflows(
        self,
        start: datetime | None = None,
        end: datetime | None = None,
        currency: str | None = None,
    ) -> list[Cashflow]:
        """입출금 목록. `currency` 를 주면 그 통화만 돌려준다(USD/KRW)."""
        sql = "SELECT * FROM cashflows"
        params: list[str] = []
        clauses = []
        if start is not None:
            clauses.append("at >= ?")
            params.append(start.isoformat())
        if end is not None:
            clauses.append("at < ?")
            params.append(end.isoformat())
        if currency is not None:
            clauses.append("currency = ?")
            params.append(str(currency).upper())
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY at, id"
        rows = self.conn.execute(sql, params).fetchall()
        return [
            Cashflow(
                id=int(row["id"]),
                at=datetime.fromisoformat(row["at"]),
                kind=row["kind"],
                amount_usd=dec(row["amount_usd"]),
                note=row["note"] or "",
                source=row["source"],
                currency=row["currency"] if "currency" in row.keys() else "USD",
            )
            for row in rows
        ]

    def net_cashflow(
        self,
        start: datetime | None = None,
        end: datetime | None = None,
        currency: str | None = None,
    ) -> Decimal:
        """순입금 = 입금 합계 - 출금 합계 (`currency` 로 통화 선택)."""
        return sum((flow.signed_usd for flow in self.cashflows(start, end, currency)), ZERO)

    def external_net_cashflow(self, currency: str | None = None) -> Decimal:
        """최초 기동 기준점(initial)을 제외한 실제 추가 입금 - 출금 합계."""
        return sum((flow.signed_usd for flow in self.cashflows(currency=currency) if flow.source != "initial"), ZERO)

    def cashflow_totals(self, currency: str | None = None) -> dict[str, Decimal]:
        """통화별 입금·출금 합계."""
        flows = self.cashflows(currency=currency)
        deposits = sum((flow.amount_usd for flow in flows if flow.kind == "DEPOSIT"), ZERO)
        withdrawals = sum((flow.amount_usd for flow in flows if flow.kind == "WITHDRAWAL"), ZERO)
        return {"deposits": deposits, "withdrawals": withdrawals, "net": deposits - withdrawals}

    def delete_cashflow(self, flow_id: int) -> bool:
        cursor = self.conn.execute("DELETE FROM cashflows WHERE id=?", (flow_id,))
        return cursor.rowcount > 0

    def clear_cashflows(self, currency: str | None = None) -> int:
        """입출금 기록을 비운다(`currency` 를 주면 그 통화만). 지운 건수를 돌려준다."""
        if currency is None:
            cursor = self.conn.execute("DELETE FROM cashflows")
        else:
            cursor = self.conn.execute("DELETE FROM cashflows WHERE currency=?", (str(currency).upper(),))
        return int(cursor.rowcount or 0)

    # --------------------------------------------------------------- 자산 곡선
    def record_equity_point(
        self,
        *,
        at: datetime,
        trade_date: date,
        equity_usd: Decimal,
        cash_usd: Decimal,
        net_flow_usd: Decimal,
        mode: str,
    ) -> None:
        """같은 시각(초 단위) 기록은 덮어쓴다 — 5분 사이클 + 화면 갱신이 겹치지 않게."""
        key = at.replace(microsecond=0).isoformat()
        self.conn.execute(
            "INSERT INTO equity_history (at, trade_date, equity_usd, cash_usd, net_flow_usd, mode)"
            " VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(at) DO UPDATE SET equity_usd=excluded.equity_usd, cash_usd=excluded.cash_usd,"
            " net_flow_usd=excluded.net_flow_usd, mode=excluded.mode, trade_date=excluded.trade_date",
            (key, trade_date.isoformat(), str(equity_usd), str(cash_usd), str(net_flow_usd), mode),
        )

    def equity_points(self, start: datetime | None = None, end: datetime | None = None) -> list[EquityPoint]:
        sql = "SELECT * FROM equity_history"
        params: list[str] = []
        clauses = []
        if start is not None:
            clauses.append("at >= ?")
            params.append(start.isoformat())
        if end is not None:
            clauses.append("at < ?")
            params.append(end.isoformat())
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY at"
        rows = self.conn.execute(sql, params).fetchall()
        return [
            EquityPoint(
                at=datetime.fromisoformat(row["at"]),
                trade_date=date.fromisoformat(row["trade_date"]),
                equity_usd=dec(row["equity_usd"]),
                cash_usd=dec(row["cash_usd"]),
                net_flow_usd=dec(row["net_flow_usd"]),
                mode=row["mode"],
            )
            for row in rows
        ]

    def clear_equity_history(self) -> int:
        """자산 곡선을 비운다(원금 기준을 다시 잡을 때). 지운 건수를 돌려준다."""
        cursor = self.conn.execute("DELETE FROM equity_history")
        return int(cursor.rowcount or 0)

    def last_equity_point(self) -> EquityPoint | None:
        row = self.conn.execute("SELECT * FROM equity_history ORDER BY at DESC LIMIT 1").fetchone()
        if row is None:
            return None
        return EquityPoint(
            at=datetime.fromisoformat(row["at"]),
            trade_date=date.fromisoformat(row["trade_date"]),
            equity_usd=dec(row["equity_usd"]),
            cash_usd=dec(row["cash_usd"]),
            net_flow_usd=dec(row["net_flow_usd"]),
            mode=row["mode"],
        )

    # ------------------------------------------------------------------ 유틸
    def bulk(self, statements: Iterable[tuple[str, tuple[object, ...]]]) -> None:
        for sql, params in statements:
            self.conn.execute(sql, params)

    def table_counts(self) -> Mapping[str, int]:
        out = {}
        for table in ("positions", "signals", "cooldowns", "orders", "day_state", "cashflows", "equity_history"):
            row = self.conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()
            out[table] = int(row["n"])
        return out
