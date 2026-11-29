"""코스피 원화 자금 배분 — 정수 1주 주문과 '1주도 못 사면 차순위' 규칙 테스트."""

from __future__ import annotations

from decimal import Decimal

from alpha_shield.config import load_strategy_kr
from alpha_shield.strategy.kr_sizing import allocate_add, allocate_entries, shares_for


def d(value: object) -> Decimal:
    return Decimal(str(value))


def plan_for(equity: object):
    return load_strategy_kr().capital.sizing(d(equity))


def test_shares_for_floors_to_integer():
    assert shares_for(d("212500"), d("71000")) == 2
    assert shares_for(d("212500"), d("300000")) == 0
    assert shares_for(d("212500"), d("212500")) == 1
    assert shares_for(d("212500"), d("0")) == 0


def test_allocate_entries_skips_symbol_too_expensive_and_buys_next_ranked():
    plan = plan_for("1000000")  # 1차 212,500
    ranked = [("005930", d("300000")), ("000660", d("200000")), ("035720", d("50000"))]
    result = allocate_entries(
        ranked,
        plan=plan,
        budget_krw=d("850000"),
        spendable_krw=d("850000"),
        free_slots=2,
    )
    bought = {item.symbol: item for item in result.buys}
    assert "005930" not in bought                     # 1주 값이 배정 금액보다 비쌈
    assert bought["000660"].qty == 1                  # 212,500 / 200,000 -> 1주
    assert bought["000660"].amount_krw == d("200000")
    assert bought["035720"].qty == 4                  # 212,500 / 50,000 -> 4주
    skipped = {item.symbol: item.reason for item in result.skipped}
    assert skipped["005930"] == "qty-zero"


def test_allocate_entries_respects_free_slots():
    plan = plan_for("1000000")
    ranked = [("005930", d("71000")), ("000660", d("200000"))]
    result = allocate_entries(ranked, plan=plan, budget_krw=d("850000"), spendable_krw=d("850000"), free_slots=1)
    assert [item.symbol for item in result.buys] == ["005930"]
    assert any(item.reason == "no-free-slot" for item in result.skipped)


def test_allocate_entries_respects_min_order_amount():
    plan = plan_for("500000")  # 1차 100,000
    ranked = [("105560", d("400"))]                   # 250주면 100,000 이지만 수량 규칙상 250주
    result = allocate_entries(ranked, plan=plan, budget_krw=d("400000"), spendable_krw=d("400000"), free_slots=2)
    assert result.buys[0].qty == 250
    assert result.buys[0].amount_krw == d("100000")
    tiny = allocate_entries(
        [("105560", d("100"))], plan=plan, budget_krw=d("900"), spendable_krw=d("900"), free_slots=2
    )
    assert tiny.buys == ()
    assert tiny.skipped[0].reason == "min-order-amount"


def test_allocate_entries_stops_when_budget_runs_out():
    plan = plan_for("1000000")
    ranked = [("005930", d("200000")), ("000660", d("200000"))]
    result = allocate_entries(ranked, plan=plan, budget_krw=d("212500"), spendable_krw=d("212500"), free_slots=2)
    assert [item.symbol for item in result.buys] == ["005930"]
    assert result.budget_left_krw == d("12500")


def test_allocate_add_uses_slot_room_and_integer_shares():
    plan = plan_for("1000000")  # 슬롯 한도 425,000 · 물타기 212,500
    allocation = allocate_add(
        symbol="005930",
        price=d("70000"),
        position_qty=d("2"),
        position_avg=d("71000"),
        plan=plan,
        budget_krw=d("500000"),
        spendable_krw=d("500000"),
    )
    # 노출 142,000 → 남은 슬롯 여유 283,000, 물타기 배정 212,500 → 3주
    assert allocation.qty == 3
    assert allocation.amount_krw == d("210000")


def test_allocate_add_returns_qty_zero_when_price_too_high():
    plan = plan_for("500000")  # 슬롯 200,000 · 물타기 100,000
    allocation = allocate_add(
        symbol="373220",
        price=d("420000"),
        position_qty=d("0"),
        position_avg=d("0"),
        plan=plan,
        budget_krw=d("400000"),
        spendable_krw=d("400000"),
    )
    assert allocation.qty == 0
    assert allocation.reason == "qty-zero"


def test_allocate_entries_ignores_invalid_price():
    plan = plan_for("1000000")
    result = allocate_entries(
        [("005930", d("0"))], plan=plan, budget_krw=d("850000"), spendable_krw=d("850000"), free_slots=2
    )
    assert result.buys == ()
    assert result.skipped[0].reason == "invalid-price"
