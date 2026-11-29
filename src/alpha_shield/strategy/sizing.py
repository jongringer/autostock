"""자금·슬롯 사이징 — 2슬롯 고정, 동적 비례 시드(기본) · 3단 구간(대안), 현금 버퍼, 최소 주문.

v3.3 `capital.sizing_mode: dynamic_proportional`(기본):
  매 사이클 계좌 총자산으로 다시 계산한다. 추가 입금이 들어오면 다음 사이클부터
  별도 설정 수정 없이 1차 매수금·물타기금·종목 상한이 함께 커진다.
  - 안전 버퍼       = max(총자산 x 15%, $55)
  - 운용 가능 자금  = max(0, 총자산 - 버퍼)
  - 슬롯당 한도     = 운용 가능 자금 / 2
  - 1차 매수        = 슬롯 한도 x 50%   (소수 2자리 반올림, $10 미만이면 진입 보류)
  - 물타기          = 슬롯 한도 x 50%
  - 종목 상한       = 슬롯 한도 (1차 + 물타기 전부 = 한 슬롯의 최대 노출)

  $380 → 버퍼 57.00 · 운용 323.00 · 슬롯 161.50 · 1차 80.75 / 물타기 80.75
  $1,000 → 버퍼 150.00 · 운용 850.00 · 슬롯 425.00 · 1차 212.50 / 물타기 212.50
  $5,000 → 버퍼 750.00 · 운용 4,250.00 · 슬롯 2,125.00 · 1차 1,062.50 / 물타기 1,062.50

`capital.sizing_mode: tiered`(대안, v3.3 이전 기본)는 자산 구간 고정값을 쓴다:
  - 자산 < $400          : 1회 진입 $75 / 종목 상한 $150
  - $400 ~ $500 미만     : $85 / $170
  - $500 이상            : $120 / $240
현금 안전 버퍼는 두 방식 모두 max(자산 x 15%, $55) 상시 보존, $10 미만 주문 금지.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from ..config import CapitalConfig, SizingPlan
from ..models import Position
from ..numeric import ZERO, money_down, qty6


@dataclass(frozen=True)
class Tier:
    """한 사이클의 슬롯 배분 — 1차 매수, (동적이면 다른) 물타기, 돌파(80%), 종목 상한."""

    slot_amount: Decimal
    symbol_cap: Decimal
    add_amount: Decimal | None = None
    breakout_amount: Decimal | None = None

    @property
    def add_entry_amount(self) -> Decimal:
        return self.slot_amount if self.add_amount is None else self.add_amount

    @property
    def breakout_entry_amount(self) -> Decimal:
        if self.breakout_amount is None or self.breakout_amount <= ZERO:
            return self.slot_amount
        return self.breakout_amount


def tier_for(equity: Decimal, capital: CapitalConfig) -> Tier:
    plan = capital.sizing(equity)
    return Tier(
        slot_amount=plan.entry_usd,
        symbol_cap=plan.symbol_cap_usd,
        add_amount=plan.add_usd,
        breakout_amount=plan.breakout_entry_usd,
    )


def plan_for(equity: Decimal, capital: CapitalConfig) -> SizingPlan:
    """화면·로그에 그대로 보여줄 사이징 근거(버퍼·운용가능·슬롯한도·1차·물타기)."""
    return capital.sizing(equity)


def cash_buffer(equity: Decimal, capital: CapitalConfig) -> Decimal:
    return capital.cash_buffer(equity)


def spendable_cash(equity: Decimal, cash: Decimal, capital: CapitalConfig) -> Decimal:
    """현금 안전 버퍼를 뺀, 주문에 쓸 수 있는 금액.

    현금 계좌에서는 미결제 매도대금(T+1)을 뺀 '결제 완료 현금'을 넘긴다(GFV 방지).
    """
    available = cash - cash_buffer(equity, capital)
    return available if available > ZERO else ZERO


class Budget:
    """한 사이클 안에서 매수 예산을 순차적으로 소진한다."""

    def __init__(self, amount: Decimal) -> None:
        self.remaining = amount if amount > ZERO else ZERO

    def take(self, amount: Decimal) -> Decimal:
        granted = min(amount, self.remaining)
        self.remaining -= granted
        return granted


def plan_new_entry(
    equity: Decimal,
    cash: Decimal,
    capital: CapitalConfig,
    budget: Budget,
    *,
    entry_mode: str = "pullback",
) -> Decimal | None:
    """신규 진입 금액 (USD, 소수 2자리 내림). 돌파는 슬롯의 80%(물타기 없음), 눌림은 50%."""
    tier = tier_for(equity, capital)
    available = spendable_cash(equity, cash, capital)
    target = tier.breakout_entry_amount if entry_mode == "breakout" else tier.slot_amount
    amount = min(target, available, budget.remaining)
    amount = money_down(amount)
    if amount < capital.min_order_usd:
        return None
    return budget.take(amount)


def plan_add(
    position: Position,
    last_price: Decimal,
    equity: Decimal,
    cash: Decimal,
    capital: CapitalConfig,
    budget: Budget,
) -> Decimal | None:
    """물타기 금액. 종목 노출 상한(동적: 슬롯 한도) 안에서만, 버퍼·최소주문 준수."""
    tier = tier_for(equity, capital)
    exposure = position.qty * last_price
    room_by_cap = tier.symbol_cap - exposure
    available = spendable_cash(equity, cash, capital)
    amount = min(tier.add_entry_amount, room_by_cap, available, budget.remaining)
    amount = money_down(amount)
    if amount < capital.min_order_usd:
        return None
    return budget.take(amount)


def buy_quantity_for_amount(amount: Decimal, price: Decimal) -> Decimal:
    """금액 주문의 예상 수량 (소수 6자리 내림) — 원장 표시·검증용."""
    if price <= ZERO:
        return ZERO
    return qty6(amount / price)


def exposure_after(position: Position | None, last_price: Decimal, add_amount: Decimal | None = None) -> Decimal:
    base = ZERO if position is None else position.qty * last_price
    return base if add_amount is None else base + add_amount
