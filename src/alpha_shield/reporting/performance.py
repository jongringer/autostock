"""입출금 원장과 성과 계산 — '입금한 돈'과 '번 돈'을 분리한다.

왜 필요한가
-----------
계좌에 $1,000 을 더 넣으면 총자산이 $1,380 이 된다. 이걸 그대로 수익률로 계산하면
+263% 라는 가짜 성과가 나온다. 그래서
  1) 입출금을 `cashflows` 에 기록하고(수동 입력 + 잔고 증가분 자동 감지),
  2) 자산 곡선(`equity_history`)에서 누적 순입금을 뺀 '조정 자산'으로 MDD 를 계산하고,
  3) 수익률 분모는 순입금(투자 원금)을 쓴다.

  투자 손익 = 현재 총자산 - 순입금
  수익률(%) = 투자 손익 / 순입금 x 100
  MDD(%)   = min(조정자산 / 조정자산 고점 - 1) x 100
             (조정자산 = 그 시점 총자산 - 그 시점까지의 누적 순입금)

체결 원장에서 닫힌 거래(매수→매도)를 FIFO 로 짝지어 승률·종목별 손익을 낸다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Iterable, Sequence

from ..clock import KST
from ..numeric import HUNDRED, ZERO, dec, money, round_to
from ..state.repo import Cashflow, EquityPoint, OrderRecord, Repo

TRADE_EPS = Decimal("0.000001")
AUTO_FLOW_TOLERANCE_USD = Decimal("1.00")
KV_CASH_ANCHOR = "cash_flow_anchor"
KV_INITIAL_DEPOSIT = "initial_deposit_recorded"
KV_BASELINE_RESET = "capital_baseline_reset"
KV_DAY_OPEN_FLOW = "day_open_flow"


# ====================================================================== 입출금
def record_cashflow(
    repo: Repo,
    *,
    at: datetime,
    kind: str,
    amount_usd: Decimal,
    note: str = "",
    source: str = "manual",
    currency: str = "USD",
) -> Cashflow:
    """입금/출금 한 건을 원장에 남긴다. 금액은 양수, kind 로 방향을 정한다.

    `currency` 로 미국장(USD)과 코스피(KRW) 원장을 분리 기록한다.
    """
    amount = money(dec(amount_usd))
    if kind not in ("DEPOSIT", "WITHDRAWAL"):
        raise ValueError(f"알 수 없는 입출금 종류: {kind}")
    if amount <= ZERO:
        raise ValueError("입출금 금액은 0보다 커야 합니다")
    flow_id = repo.add_cashflow(
        at=at,
        trade_date=at.astimezone(KST).date() if at.tzinfo else at.date(),
        kind=kind,
        amount_usd=amount,
        note=note,
        source=source,
        currency=currency,
    )
    for flow in repo.cashflows():
        if flow.id == flow_id:
            return flow
    raise RuntimeError("입출금 기록 직후 조회 실패")  # pragma: no cover


def ensure_initial_deposit(
    repo: Repo,
    *,
    at: datetime,
    equity_usd: Decimal,
    tolerance: Decimal = Decimal("1"),
    currency: str = "USD",
) -> Cashflow | None:
    """봇을 처음 켠 시점의 계좌 자산을 최초 1회 '기존 잔고' 입금으로 기록한다.

    순입금(수익률 분모)의 기준점이다. 이미 사용자가 입출금을 적어 두었다면
    그 합계와의 차이만 기록해 이중 계산을 막는다.
    """
    key = KV_INITIAL_DEPOSIT if currency == "USD" else f"{KV_INITIAL_DEPOSIT}:{currency}"
    if repo.kv_get(key):
        return None
    gap = dec(equity_usd) - repo.net_cashflow(currency=currency)
    deposit = None
    if gap > tolerance:
        deposit = record_cashflow(
            repo,
            at=at,
            kind="DEPOSIT",
            amount_usd=gap,
            note="기존 잔고 반영(최초 기록)",
            source="initial",
            currency=currency,
        )
    repo.kv_set(key, at.isoformat())
    return deposit


def _baseline_key(currency: str) -> str:
    code = (currency or "USD").upper()
    return KV_BASELINE_RESET if code == "USD" else f"{KV_BASELINE_RESET}:{code}"


def reset_capital_basis(
    repo: Repo,
    *,
    at: datetime,
    equity_usd: Decimal,
    currency: str = "USD",
    note: str = "",
) -> dict[str, object]:
    """원금(수익률 분모)의 기준을 **지금 계좌 잔고**로 다시 잡는다.

    봇을 처음 연결했거나, 지난 테스트·구버전 기록 때문에 원금이 실제 잔고와 어굴나
    '누적 손익 -$1,700' 처럼 보일 때 쓴다. 입출금 기록을 비우고 지금 잔고를 최초 입금
    1 건으로 다시 남기며, 자산 괕선도 비운다 — 그래서 누적 손익이 정확히 0(0.00%)에서
    시작한다. 체결(주문) 원장은 건드리지 않는다.
    """
    code = (currency or "USD").upper()
    equity = money(dec(equity_usd))
    if equity < ZERO:
        raise ValueError("기준 잔고는 0보다 작을 수 없습니다")
    removed_flows = repo.clear_cashflows(currency=code)
    baseline: Cashflow | None = None
    if equity > ZERO:
        baseline = record_cashflow(
            repo,
            at=at,
            kind="DEPOSIT",
            amount_usd=equity,
            note=note or "지금 잔고 기준(원금 다시 잡음)",
            source="initial",
            currency=code,
        )
    removed_points = repo.clear_equity_history()
    # 당일 기준 자산(일손실 가드 분모)도 지운다 — 옛 원금으로 잡혀 있으면
    # 첫날부터 가짜 -80% 손실로 Kill Switch 가 멈춰 설 수 있다.
    cleared_days = repo.clear_day_state()
    # 자동 감지 기준점(예수금 앵커·당일 기준 자산)도 새로 잡는다 —
    # 옛 기준으로 남아 있으면 다음 사이클에 가짜 입금/출금이 생긴다.
    repo.kv_set(KV_CASH_ANCHOR, "{}")
    repo.kv_set(KV_DAY_OPEN_FLOW, "{}")
    repo.kv_set(_baseline_key(code), at.isoformat())
    return {
        "currency": code,
        "equity_usd": str(equity),
        "removed_flows": removed_flows,
        "removed_points": removed_points,
        "cleared_days": cleared_days,
        "baseline_id": baseline.id if baseline is not None else None,
    }


def reconcile_capital_basis(
    repo: Repo,
    *,
    at: datetime,
    equity_usd: Decimal,
    currency: str = "USD",
    tolerance: Decimal = AUTO_FLOW_TOLERANCE_USD,
    mode: str = "",
) -> dict[str, object] | None:
    """연결된 실제 계좌와 원장의 원금이 어굴나 있으면 **한 번만** 기준을 잔고로 다시 잡는다.

    조건은 좀게 잡는다 — 매매 이력이 전혀 없는데(체결 0건) 원금과 잔고가 $1 넘게 다를 때만.
    매매가 없었다면 그 차이는 손익일 수 없으므로, 지난 테스트·구버전 기록이 섞인 것으로 본다.
    체결 원장이 한 건이라도 있으면 손대지 않는다(사용자가 직접 매도한 기록도 보존).
    """
    code = (currency or "USD").upper()
    equity = money(dec(equity_usd))
    if equity <= ZERO:
        return None
    key = _baseline_key(code)
    if repo.kv_get(key):
        return None  # 이미 한 번 맞췄다 — 이후의 실제 손익은 그대로 둔다
    orders = repo.filled_orders()
    if mode == "live":
        orders = [record for record in orders if (record.mode or "") == "live"]
    if orders:
        return None
    known = money(repo.net_cashflow(currency=code))
    if abs(equity - known) <= tolerance:
        repo.kv_set(key, at.isoformat())
        return None
    result = reset_capital_basis(
        repo,
        at=at,
        equity_usd=equity,
        currency=code,
        note="연결 시 잔고 기준(지난 테스트 기록 정리)",
    )
    result["previous_net_usd"] = str(known)
    result["reason"] = "no-trade-history"
    return result


def _order_cash_effect(record: OrderRecord) -> Decimal:
    """체결 주문이 현금에 준 영향 — 매수는 -, 매도는 + (수수료·세금 반영)."""
    amount = record.filled_amount
    if amount is None:
        return ZERO
    if record.side == "BUY":
        return -(amount + record.commission)
    return amount - record.commission - record.tax


def detect_cashflow(
    repo: Repo,
    *,
    cash_usd: Decimal,
    equity_usd: Decimal | None,
    now: datetime,
    mode: str,
    tolerance: Decimal = AUTO_FLOW_TOLERANCE_USD,
    record: bool = True,
) -> Cashflow | None:
    """기록된 주문으로 설명되지 않는 예수금 변화 = 추가 입금/출금.

    마지막 확인 시점의 예수금 + 그동안 우리가 낸 주문의 현금 영향과 실제 예수금을 비교해
    차이가 허용 오차($1)를 넘으면 자동으로 원장에 남긴다. 사용자가 앱에서 입금만 해 두어도
    다음 사이클에서 잡힌다. 판단이 애매한 구간에서는 기록하지 않는다(fail-safe).
    """
    anchor = repo.kv_get_json(KV_CASH_ANCHOR)
    if not isinstance(anchor, dict) or "cash_usd" not in anchor or "at" not in anchor:
        repo.kv_set_json(
            KV_CASH_ANCHOR,
            {"at": now.isoformat(), "cash_usd": str(cash_usd), "equity_usd": None if equity_usd is None else str(equity_usd)},
        )
        return None
    try:
        anchor_at = datetime.fromisoformat(str(anchor["at"]))
        anchor_cash = dec(anchor["cash_usd"])
        raw_anchor_eq = anchor.get("equity_usd")
        anchor_equity = dec(raw_anchor_eq) if raw_anchor_eq not in (None, "") else None
    except (TypeError, ValueError):
        repo.kv_set_json(
            KV_CASH_ANCHOR,
            {"at": now.isoformat(), "cash_usd": str(cash_usd), "equity_usd": None if equity_usd is None else str(equity_usd)},
        )
        return None

    recent_orders = list(repo.orders_since(anchor_at))
    expected = anchor_cash + sum((_order_cash_effect(order) for order in recent_orders), ZERO)
    drift = dec(cash_usd) - expected

    # 타 기기(스마트폰↔PC)나 토스 앱에서 주식을 매수·매도하면 로컬 주문 기록 없이 예수금(cash_usd)이 변하지만,
    # 그만큼 주식 평가금(equity - cash)이 반대 방향으로 변해 총자산(equity_usd)은 거의 그대로 유지된다.
    # 이를 입금/출금으로 오판하지 않도록 주식 평가금 반대 변동분을 대조해 걸러낸다.
    if abs(drift) > tolerance and anchor_equity is not None and equity_usd is not None:
        anchor_stock = anchor_equity - anchor_cash
        now_stock = dec(equity_usd) - dec(cash_usd)
        order_stock_effect = sum(
            (
                (order.filled_amount or ZERO) if order.side == "BUY" else -(order.filled_amount or ZERO)
                for order in recent_orders
            ),
            ZERO,
        )
        unexplained_stock_delta = (now_stock - anchor_stock) - order_stock_effect
        if drift * unexplained_stock_delta < ZERO:
            net_external = drift + unexplained_stock_delta
            stock_swing_allowance = max(tolerance, abs(unexplained_stock_delta) * Decimal("0.15"))
            if abs(net_external) <= stock_swing_allowance:
                repo.kv_set_json(
                    KV_CASH_ANCHOR,
                    {"at": now.isoformat(), "cash_usd": str(cash_usd), "equity_usd": str(equity_usd)},
                )
                return None
            drift = net_external

    flow: Cashflow | None = None
    if abs(drift) > tolerance and record:
        flow = record_cashflow(
            repo,
            at=now,
            kind="DEPOSIT" if drift > ZERO else "WITHDRAWAL",
            amount_usd=abs(drift),
            note=f"잔고 변화 자동 감지 (기준 {anchor_at.astimezone(KST).strftime('%m-%d %H:%M')} KST)",
            source="auto",
        )
    repo.kv_set_json(
        KV_CASH_ANCHOR,
        {"at": now.isoformat(), "cash_usd": str(cash_usd), "equity_usd": None if equity_usd is None else str(equity_usd)},
    )
    return flow


def sync_equity(
    repo: Repo,
    *,
    equity_usd: Decimal,
    cash_usd: Decimal,
    now: datetime,
    mode: str,
    detect_flow: bool = False,
    currency: str = "USD",
) -> Cashflow | None:
    """자산 곡선 한 점을 남기고(선택) 입출금을 자동 감지한다."""
    flow = None
    if detect_flow:
        flow = detect_cashflow(repo, cash_usd=cash_usd, equity_usd=equity_usd, now=now, mode=mode)
    repo.record_equity_point(
        at=now,
        trade_date=now.astimezone(KST).date() if now.tzinfo else now.date(),
        equity_usd=equity_usd,
        cash_usd=cash_usd,
        net_flow_usd=repo.net_cashflow(currency=currency),
        mode=mode,
    )
    return flow


# ====================================================================== 닫힌 거래
@dataclass(frozen=True)
class ClosedTrade:
    symbol: str
    close_at: datetime
    qty: Decimal
    entry_price: Decimal
    exit_price: Decimal
    cost_usd: Decimal
    pnl_usd: Decimal

    @property
    def pnl_pct(self) -> Decimal:
        return (self.pnl_usd / self.cost_usd * HUNDRED) if self.cost_usd > ZERO else ZERO


@dataclass
class _Lot:
    qty: Decimal
    price: Decimal
    fee_per_share: Decimal


def closed_trades(
    repo: Repo,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[ClosedTrade]:
    """체결 원장을 FIFO 로 짝지어 '닫힌 거래'를 만든다(수수료·세금 반영)."""
    orders: Sequence[OrderRecord] = repo.filled_orders()
    lots: dict[str, list[_Lot]] = {}
    results: list[ClosedTrade] = []
    for record in orders:
        if not record.filled_qty or record.filled_qty <= ZERO:
            continue
        price = record.avg_price or (record.filled_amount / record.filled_qty if record.filled_amount else None)
        if price is None or price <= ZERO:
            continue
        book = lots.setdefault(record.symbol, [])
        if record.side == "BUY":
            fee_per_share = record.commission / record.filled_qty if record.filled_qty else ZERO
            book.append(_Lot(record.filled_qty, price, fee_per_share))
            continue
        # SELL — FIFO 로 매수 로트를 소진하며 손익을 확정한다
        remaining = record.filled_qty
        sell_price = price
        sell_fee = (record.commission + record.tax) / record.filled_qty if record.filled_qty else ZERO
        while remaining > TRADE_EPS and book:
            lot = book[0]
            take = min(lot.qty, remaining)
            cost = take * (lot.price + lot.fee_per_share)
            proceeds = take * (sell_price - sell_fee)
            results.append(
                ClosedTrade(
                    symbol=record.symbol,
                    close_at=record.filled_at or record.created_at,
                    qty=take,
                    entry_price=lot.price,
                    exit_price=sell_price,
                    cost_usd=cost,
                    pnl_usd=proceeds - cost,
                )
            )
            lot.qty -= take
            remaining -= take
            if lot.qty <= TRADE_EPS:
                book.pop(0)
    if start is not None:
        results = [item for item in results if item.close_at >= start]
    if end is not None:
        results = [item for item in results if item.close_at < end]
    return results


def _aggregate_by_symbol(trades: Iterable[ClosedTrade]) -> list[dict[str, object]]:
    buckets: dict[str, dict[str, object]] = {}
    for trade in trades:
        bucket = buckets.setdefault(trade.symbol, {"pnl": ZERO, "cost": ZERO, "count": 0})
        bucket["pnl"] = bucket["pnl"] + trade.pnl_usd  # type: ignore[operator]
        bucket["cost"] = bucket["cost"] + trade.cost_usd  # type: ignore[operator]
        bucket["count"] = int(bucket["count"]) + 1  # type: ignore[arg-type]
    out = []
    for symbol, bucket in buckets.items():
        pnl = bucket["pnl"]
        cost = bucket["cost"]
        pct = (pnl / cost * HUNDRED) if cost > ZERO else ZERO  # type: ignore[operator]
        out.append(
            {
                "symbol": symbol,
                "pnl_usd": money(pnl),  # type: ignore[arg-type]
                "pnl_pct": round_to(pct, 2),
                "trades": int(bucket["count"]),  # type: ignore[arg-type]
            }
        )
    return out


# ====================================================================== 자산 곡선
def daily_curve(points: Sequence[EquityPoint]) -> list[dict[str, object]]:
    """같은 날 마지막 점만 남긴 일별 자산 곡선."""
    by_day: dict[date, EquityPoint] = {}
    for point in points:
        by_day[point.trade_date] = point
    return [
        {
            "date": day.isoformat(),
            "equity_usd": point.equity_usd,
            "net_flow_usd": point.net_flow_usd,
            "adjusted_usd": point.equity_usd - point.net_flow_usd,
            "pnl_usd": point.equity_usd - point.net_flow_usd,
        }
        for day, point in sorted(by_day.items())
    ]


def max_drawdown(values: Sequence[Decimal]) -> tuple[Decimal, Decimal, int | None, int | None]:
    """(현재 MDD%, 역대 MDD%, 고점 index, 저점 index) — 조정 자산 기준."""
    peak = ZERO
    peak_index: int | None = None
    worst = ZERO
    worst_peak: int | None = None
    worst_trough: int | None = None
    for index, value in enumerate(values):
        if value > peak:
            peak = value
            peak_index = index
        if peak > ZERO:
            drawdown = (value / peak - 1) * HUNDRED
            if drawdown < worst:
                worst = drawdown
                worst_peak = peak_index
                worst_trough = index
    current = ZERO
    if values and peak > ZERO:
        current = (values[-1] / peak - 1) * HUNDRED
    return round_to(current, 2), round_to(worst, 2), worst_peak, worst_trough


def _period_bounds(period: str, now: datetime) -> datetime | None:
    today = now.astimezone(KST).date() if now.tzinfo else now.date()
    if period in ("all", "", "처음부터"):
        return None
    if period == "today":
        return datetime.combine(today, datetime.min.time(), tzinfo=KST)
    if period in ("week", "이번 주"):
        monday = today - timedelta(days=today.weekday())
        return datetime.combine(monday, datetime.min.time(), tzinfo=KST)
    if period in ("month", "이번 달"):
        return datetime.combine(today.replace(day=1), datetime.min.time(), tzinfo=KST)
    if period.startswith("days:"):
        days = int(period.split(":", 1)[1])
        return datetime.combine(today - timedelta(days=days - 1), datetime.min.time(), tzinfo=KST)
    if period.startswith("from:"):
        return datetime.fromisoformat(period.split(":", 1)[1]).replace(tzinfo=KST)
    raise ValueError(f"알 수 없는 기간 지정: {period}")


def _bucket(period: str, now: datetime, trades: Sequence[ClosedTrade], points: Sequence[EquityPoint]) -> dict[str, object]:
    """오늘/이번 주/이번 달 요약 — 기간 시작 자산 대비 손익 + 승률."""
    start = _period_bounds(period, now)
    if start is None:
        start = points[0].at if points else now
    base: Decimal | None = None
    denom: Decimal = ZERO
    for point in points:
        if point.at >= start:
            base = point.equity_usd - point.net_flow_usd
            denom = point.equity_usd if point.equity_usd > ZERO else point.net_flow_usd
            break
    if base is None and points:
        base = points[-1].equity_usd - points[-1].net_flow_usd
        denom = points[-1].equity_usd if points[-1].equity_usd > ZERO else points[-1].net_flow_usd
    current = (points[-1].equity_usd - points[-1].net_flow_usd) if points else ZERO
    pnl = (current - base) if base is not None else ZERO
    pct = (pnl / denom * HUNDRED) if denom > ZERO else ZERO
    period_trades = [trade for trade in trades if (trade.close_at.astimezone(KST) if trade.close_at.tzinfo else trade.close_at) >= start]
    wins = sum(1 for trade in period_trades if trade.pnl_usd > ZERO)
    losses = sum(1 for trade in period_trades if trade.pnl_usd < ZERO)
    closed = wins + losses
    return {
        "pnl_usd": str(money(pnl)),
        "pnl_pct": str(round_to(pct, 2)),
        "wins": wins,
        "losses": losses,
        "trades": len(period_trades),
        "win_rate_pct": str(round_to(Decimal(wins) / Decimal(closed) * HUNDRED, 1)) if closed else None,
    }


def summarize(
    repo: Repo,
    *,
    equity_usd: Decimal,
    cash_usd: Decimal,
    now: datetime,
    period: str = "all",
    currency: str = "USD",
) -> dict[str, object]:
    """성과판 한 장에 필요한 모든 수치(입출금 분리 · 수익률 · MDD · 랭킹 · 곡선).

    `currency` 는 화면 표기·원장 통화다(USD=미국장, KRW=코스피).
    """
    start = _period_bounds(period, now)
    flows = repo.cashflows()
    net_contributed = sum((flow.signed_usd for flow in flows), ZERO)
    deposits = sum((flow.amount_usd for flow in flows if flow.kind == "DEPOSIT"), ZERO)
    withdrawals = sum((flow.amount_usd for flow in flows if flow.kind == "WITHDRAWAL"), ZERO)

    all_points = repo.equity_points()
    points = [point for point in all_points if start is None or point.at >= start]
    # 투자 원금(분모) = 순입금. 입출금 기록이 아직 없으면 현재 자산을 원금으로 본다(손익 0).
    invested = net_contributed if net_contributed > ZERO else equity_usd

    total_pnl = (equity_usd - invested) if invested > ZERO else ZERO
    pnl_pct = (total_pnl / invested * HUNDRED) if invested > ZERO else ZERO

    # 조정 자산 = 총자산 - 누적 순입금 → 입금이 섞여도 MDD 가 왜곡되지 않는다.
    # MDD 는 '시작 시점 투자 원금'을 기준 자산으로 놓고 계산한다(첫 조정자산이 0 이어도 비율이 산다).
    adjusted = [point.equity_usd - point.net_flow_usd for point in points]
    scale = points[0].net_flow_usd if points and points[0].net_flow_usd > ZERO else invested
    normalized = [value + scale for value in adjusted] if scale > ZERO else adjusted
    current_mdd, peak_mdd, peak_index, trough_index = max_drawdown(normalized)

    trades_in_period = closed_trades(repo, start=start, end=None)
    wins = sum(1 for trade in trades_in_period if trade.pnl_usd > ZERO)
    losses = sum(1 for trade in trades_in_period if trade.pnl_usd < ZERO)
    closed = wins + losses
    per_symbol = _aggregate_by_symbol(trades_in_period)
    winners = sorted([row for row in per_symbol if row["pnl_usd"] > ZERO], key=lambda row: row["pnl_usd"], reverse=True)[:3]
    losers = sorted([row for row in per_symbol if row["pnl_usd"] < ZERO], key=lambda row: row["pnl_usd"])[:3]

    # 기간 손익 = 기간 첫 조정자산 대비 마지막 조정자산
    if points:
        period_base = adjusted[0]
        period_pnl = adjusted[-1] - period_base
        period_pct = (period_pnl / period_base * HUNDRED) if period_base > ZERO else ZERO
    else:
        period_pnl, period_pct = ZERO, ZERO

    trade_dates = sorted({point.trade_date for point in all_points})
    curve = [
        {
            "date": row["date"],
            "pnl_usd": str(money(row["pnl_usd"])),  # type: ignore[arg-type]
            "equity_usd": str(money(row["equity_usd"])),  # type: ignore[arg-type]
        }
        for row in daily_curve(points)
    ]

    return {
        "period": period,
        "currency": currency,
        "market": "KR" if currency == "KRW" else "US",
        "generated_at": now.isoformat(),
        "equity_usd": str(money(equity_usd)),
        "cash_usd": str(money(cash_usd)),
        "net_contributed_usd": str(money(net_contributed)),
        "deposits_usd": str(money(deposits)),
        "withdrawals_usd": str(money(withdrawals)),
        "invested_usd": str(money(invested)),
        "pnl_usd": str(money(period_pnl)),
        "pnl_pct": str(round_to(period_pct, 2)),
        "lifetime_pnl_usd": str(money(total_pnl)),
        "lifetime_pnl_pct": str(round_to(pnl_pct, 2)),
        "mdd": {
            "current_pct": str(current_mdd),
            "peak_pct": str(peak_mdd),
            "peak_index": peak_index,
            "trough_index": trough_index,
        },
        "trades": {"total": len(trades_in_period), "wins": wins, "losses": losses,
                   "win_rate_pct": str(round_to(Decimal(wins) / Decimal(closed) * HUNDRED, 1)) if closed else None},
        "trading_days": len(trade_dates),
        "buckets": {
            "today": _bucket("today", now, trades_in_period, all_points),
            "week": _bucket("week", now, trades_in_period, all_points),
            "month": _bucket("month", now, trades_in_period, all_points),
        },
        "top_winners": [
            {"symbol": row["symbol"], "pnl_usd": str(row["pnl_usd"]), "pnl_pct": str(row["pnl_pct"]),
             "trades": row["trades"]}
            for row in winners
        ],
        "top_losers": [
            {"symbol": row["symbol"], "pnl_usd": str(row["pnl_usd"]), "pnl_pct": str(row["pnl_pct"]),
             "trades": row["trades"]}
            for row in losers
        ],
        "curve": curve,
        "cashflows": [
            {
                "id": flow.id,
                "at": flow.at.isoformat(),
                "at_kst": flow.at.astimezone(KST).strftime("%Y-%m-%d %H:%M"),
                "kind": flow.kind,
                "amount_usd": str(money(flow.amount_usd)),
                "currency": flow.currency,
                "note": flow.note,
                "source": flow.source,
            }
            for flow in reversed(flows)
        ][:100],
    }
