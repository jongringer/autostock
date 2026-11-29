"""수동(토스 앱) 매도·감액 감지 — 로컬 슬롯과 브로커 보유의 차이를 원장에 반영한다.

사용자는 필요하면 토스증권 앱에서 직접 보유 종목을 매도할 수 있다(현금화·출금은 언제나 사용자 몫).
그때 봇이 로컬 슬롯을 그대로 들고 있으면 ① 없는 수량을 팔려다 매도 거절이 나고
② 슬롯이 잠겨 신규 매수가 막힌다. 그래서 매 사이클 브로커 보유(`holdings`)와 비교해

- 브로커에 0주: 수동 청산으로 보고 로컬 포지션을 지운다 (슬롯 즉시 해제)
- 브로커 수량이 더 적음: 수동 부분 매도로 보고 로컬 수량을 줄인다 (과매도 방지)
- 브로커에만 있는 수량: 자동 처리하지 않고 불일치로 남겨 신규 매수를 멈춘다(안전)

이 모듈은 판정만 하고, 반영(원장 기록·쿨다운)은 엔진이 한다. 청산 이유는
`manual-close` 로 남겨 봇의 손절·익절과 구분한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Mapping, Sequence

from ..models import (
    ORDER_STATUS_FILLED,
    OrderRequest,
    OrderResult,
    Position,
    PositionView,
)
from ..numeric import ZERO, dec
from ..state.repo import Repo

MANUAL_CLOSE = "manual-close"
MANUAL_REDUCE = "manual-close-partial"

# 체결 직후에는 브로커 보유(holdings) 반영이 몇 분 늦을 수 있다. 그 구간에 '로컬에만 있는 수량'을
# 수동 매도로 오판해 포지션을 지우면 안 되므로, 최근 주문이 있는 종목은 대조에서 건너뛴다.
RECENT_ORDER_GRACE_SECONDS = 600


def recent_order_symbols(repo: Repo, now: datetime, seconds: int = RECENT_ORDER_GRACE_SECONDS) -> set[str]:
    """최근 `seconds` 안에 주문이 나간 종목 — 브로커 잔고 반영 지연 보호 구간."""
    from datetime import timedelta

    since = now - timedelta(seconds=seconds)
    return {order.symbol.upper() for order in repo.orders_since(since)}


@dataclass(frozen=True)
class ManualAdjustment:
    symbol: str
    local_qty: Decimal
    broker_qty: Decimal

    @property
    def delta(self) -> Decimal:
        """사라진 수량(양수)."""
        return self.local_qty - self.broker_qty

    @property
    def kind(self) -> str:
        return MANUAL_CLOSE if self.broker_qty <= ZERO else MANUAL_REDUCE


def detect_manual_changes(
    local_positions: Sequence[Position],
    broker_positions: Mapping[str, PositionView],
    tolerance: Decimal = Decimal("0.000001"),
) -> list[ManualAdjustment]:
    """로컬보다 브로커 보유가 적은 종목(=수동 매도 흔적)을 찾는다."""
    changes: list[ManualAdjustment] = []
    for position in local_positions:
        view = broker_positions.get(position.symbol)
        broker_qty = view.qty if view is not None else ZERO
        if position.qty - broker_qty > tolerance:
            changes.append(
                ManualAdjustment(
                    symbol=position.symbol,
                    local_qty=position.qty,
                    broker_qty=max(broker_qty, ZERO),
                )
            )
    return changes


def _client_order_id(prefix: str, symbol: str, now: datetime) -> str:
    """토스 clientOrderId 규격(영숫자·-·_, 36자 이하)."""
    stamp = now.strftime("%y%m%d%H%M%S")
    return f"{prefix}-{symbol}-{stamp}"[:36]


def apply_manual_adjustments(
    repo: Repo,
    adjustments: Sequence[ManualAdjustment],
    *,
    now: datetime,
    today: date,
    mode: str,
    prices: Mapping[str, Decimal | None] | None = None,
) -> list[str]:
    """수동 청산·감액을 원장에 반영하고 사람이 읽을 메모를 돌려준다.

    - 로컬 포지션 수량을 줄이거나(전량이면 삭제) 슬롯을 비운다.
    - 매도 1건을 `manual-close` 이유로 주문 원장에 남겨 손익·성과판이 어긋나지 않게 한다.
    - 실현 손익을 day_state 에 더한다(가격을 모르면 평단으로 계산해 0).
    """
    prices = prices or {}
    notes: list[str] = []
    for item in adjustments:
        position = repo.position(item.symbol)
        if position is None:
            continue
        price = prices.get(item.symbol)
        if price is None or price <= ZERO:
            price = position.avg_price
        qty = item.delta
        if qty > position.qty:
            qty = position.qty
        if qty <= ZERO:
            continue
        amount = qty * price
        request = OrderRequest(
            symbol=item.symbol,
            side="SELL",
            client_order_id=_client_order_id("as-man", item.symbol, now),
            qty=qty,
            reason=item.kind,
            ref_price=price,
        )
        result = OrderResult(
            client_order_id=request.client_order_id,
            status=ORDER_STATUS_FILLED,
            broker_order_id=None,
            filled_qty=qty,
            avg_price=price,
            filled_amount=amount,
            commission=ZERO,
            tax=ZERO,
            filled_at=now,
            message="토스증권 앱에서 직접 매도한 수량(봇 대조로 반영)",
        )
        repo.record_order(request, result, mode=mode, created_at=now)
        realized = (price - position.avg_price) * qty
        repo.add_realized_pnl(today, realized, now)
        remaining = position.qty - qty
        if remaining <= Decimal("0.000001"):
            repo.delete_position(item.symbol)
            notes.append(
                f"{item.symbol}: 수동 매도 감지 — 로컬 {item.local_qty}주 → 0주, 슬롯 해제"
            )
        else:
            from dataclasses import replace as _replace

            repo.save_position(_replace(position, qty=remaining))
            notes.append(
                f"{item.symbol}: 수동 부분 매도 감지 — 로컬 {item.local_qty}주 → {remaining}주"
            )
    return notes


def describe_mismatches(local_positions: Sequence[Position], broker_positions: Mapping[str, PositionView]) -> list[str]:
    """수동 조정 뒤에도 남는 불일치(브로커에만 있는 수량 등) — 신규 매수 중단 사유."""
    local = {position.symbol: position.qty for position in local_positions}
    problems: list[str] = []
    for symbol, view in broker_positions.items():
        held = local.get(symbol, ZERO)
        if view.qty - held > dec("0.000001"):
            problems.append(f"{symbol}: 브로커에만 {view.qty - held}주 (수동 매수 추정 — 신규 매수 중단)")
    return problems
