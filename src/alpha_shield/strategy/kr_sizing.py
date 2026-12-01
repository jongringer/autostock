"""코스피 원화 자금 배분 — 정수 1주 주문과 '1주도 못 사면 차순위' 규칙.

국내주식은 소수점 주문이 없으므로 규칙이 하나 더 붙는다.

- `주문 수량 = floor(배정금액 / 현재가)` — 배정 금액을 넘지 않는 최대 정수 주수
- `수량 == 0` (1주 가격이 배정 금액보다 비쌈) → 그 종목은 **건너뛰고** 차순위 시그널 종목을 산다
- 주문 금액(`수량 × 현재가`)이 최소 주문 금액(1,000원) 미만이면 역시 건너뛴다
- 슬롯이 2개뿐이므로, 예산·현금(안전 버퍼 차감 후)·슬롯을 모두 존중한다

배분 결과는 그대로 감사 로그·웹 화면에 남길 수 있게 사유와 함께 돌려준다.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Mapping, Sequence

from ..config import KrSizingPlan
from ..numeric import ZERO, int_down


@dataclass(frozen=True)
class KrAllocation:
    symbol: str
    price: Decimal
    qty: int
    amount_krw: Decimal
    slot_cap_krw: Decimal
    reason: str = ""  # "" 이면 발주 가능, 그 외에는 건너뛴 사유

    @property
    def tradable(self) -> bool:
        return self.qty > 0 and not self.reason

    def to_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "price": str(self.price),
            "qty": self.qty,
            "amount_krw": str(self.amount_krw),
            "slot_cap_krw": str(self.slot_cap_krw),
            "reason": self.reason or "ok",
        }


@dataclass(frozen=True)
class KrEntryPlan:
    allocations: tuple[KrAllocation, ...] = ()
    skipped: tuple[KrAllocation, ...] = ()
    budget_left_krw: Decimal = ZERO
    spendable_left_krw: Decimal = ZERO

    @property
    def buys(self) -> tuple[KrAllocation, ...]:
        return tuple(item for item in self.allocations if item.tradable)

    def to_dict(self) -> dict[str, object]:
        return {
            "buys": [item.to_dict() for item in self.buys],
            "skipped": [item.to_dict() for item in self.skipped],
            "budget_left_krw": str(self.budget_left_krw),
            "spendable_left_krw": str(self.spendable_left_krw),
        }


def shares_for(amount_krw: Decimal, price: Decimal) -> int:
    """배정 금액으로 살 수 있는 정수 주수 (내림)."""
    if price <= ZERO or amount_krw <= ZERO:
        return 0
    return int_down(amount_krw / price)


def allocate_entries(
    ranked: Sequence[tuple[str, Decimal]],
    *,
    plan: KrSizingPlan,
    budget_krw: Decimal,
    spendable_krw: Decimal,
    free_slots: int,
    min_order_krw: Decimal | None = None,
    symbol_cap_krw: Decimal | None = None,
    entry_modes: Mapping[str, str] | None = None,
) -> KrEntryPlan:
    """점수 순위대로 1차 매수 배분을 채운다.

    `ranked` 는 (종목코드, 현재가) 를 점수 내림차순으로 나열한 것.
    수량이 0 이 되는 종목은 **슬롯을 쓰지 않고** 다음 후보로 넘어간다.
    """
    min_order = plan.min_order_krw if min_order_krw is None else min_order_krw
    cap_limit = plan.slot_cap_krw if symbol_cap_krw is None else symbol_cap_krw
    allocations: list[KrAllocation] = []
    skipped: list[KrAllocation] = []
    budget = budget_krw if budget_krw > ZERO else ZERO
    spendable = spendable_krw if spendable_krw > ZERO else ZERO
    open_slots = max(0, free_slots)

    for symbol, price in ranked:
        if price is None or price <= ZERO:
            skipped.append(KrAllocation(symbol, ZERO, 0, ZERO, cap_limit, "invalid-price"))
            continue
        is_breakout = bool(entry_modes and entry_modes.get(symbol) == "breakout")
        base_entry = (
            plan.breakout_entry_krw
            if (is_breakout and plan.breakout_entry_krw > ZERO)
            else plan.entry_krw
        )
        amount = min(base_entry, budget, spendable, cap_limit)
        qty = shares_for(amount, price)
        if qty <= 0:
            skipped.append(KrAllocation(symbol, price, 0, ZERO, cap_limit, "qty-zero"))
            continue
        notional = price * qty
        if notional < min_order:
            skipped.append(KrAllocation(symbol, price, 0, notional, cap_limit, "min-order-amount"))
            continue
        if open_slots <= 0:
            skipped.append(KrAllocation(symbol, price, qty, notional, cap_limit, "no-free-slot"))
            continue
        allocations.append(KrAllocation(symbol, price, qty, notional, cap_limit))
        open_slots -= 1
        budget -= notional
        spendable -= notional

    return KrEntryPlan(
        allocations=tuple(allocations),
        skipped=tuple(skipped),
        budget_left_krw=max(budget, ZERO),
        spendable_left_krw=max(spendable, ZERO),
    )


def allocate_add(
    *,
    symbol: str,
    price: Decimal,
    position_qty: Decimal,
    position_avg: Decimal,
    plan: KrSizingPlan,
    budget_krw: Decimal,
    spendable_krw: Decimal,
    symbol_cap_krw: Decimal | None = None,
    min_order_krw: Decimal | None = None,
) -> KrAllocation:
    """물타기 배분 — 종목 노출 상한(슬롯 한도) 안에서만 정수 주를 더한다."""
    min_order = plan.min_order_krw if min_order_krw is None else min_order_krw
    cap_limit = plan.slot_cap_krw if symbol_cap_krw is None else symbol_cap_krw
    if price is None or price <= ZERO:
        return KrAllocation(symbol, ZERO, 0, ZERO, cap_limit, "invalid-price")
    exposure = position_qty * position_avg
    room = cap_limit - exposure
    amount = min(plan.add_krw, budget_krw, spendable_krw, room if room > ZERO else ZERO)
    qty = shares_for(amount, price)
    if qty <= 0:
        return KrAllocation(symbol, price, 0, ZERO, cap_limit, "qty-zero")
    notional = price * qty
    if notional < min_order:
        return KrAllocation(symbol, price, 0, notional, cap_limit, "min-order-amount")
    return KrAllocation(symbol, price, qty, notional, cap_limit)
