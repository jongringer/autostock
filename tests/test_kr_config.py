"""코스피 전략 설정(`config/strategy_kr.yaml`) 로딩 테스트."""

from __future__ import annotations

from decimal import Decimal

import pytest

from alpha_shield.config import ConfigError, load_strategy_kr

from helpers import ROOT


def krw(value: object) -> Decimal:
    return Decimal(str(value))


CODES = ["005930", "000660", "005380", "000270", "035420", "035720", "068270", "373220", "005490", "105560"]


def test_universe_has_ten_kospi_large_caps_with_korean_names():
    strategy = load_strategy_kr()
    assert strategy.universe.symbols == tuple(CODES)
    assert strategy.market == "KR"
    assert strategy.currency == "KRW"
    assert strategy.name("005930") == "삼성전자"
    assert strategy.name("000660") == "SK하이닉스"
    assert strategy.name("373220") == "LG에너지솔루션"
    assert strategy.name("105560") == "KB금융"


def test_capital_is_two_slots_with_krw_buffer_floor():
    strategy = load_strategy_kr()
    capital = strategy.capital
    assert capital.slots == 2
    assert capital.cash_buffer_pct == krw("0.15")
    assert capital.cash_buffer_min_krw == krw("100000")
    assert capital.min_order_krw == krw("1000")
    assert "100,000원" in capital.describe_sizing()


@pytest.mark.parametrize(
    "equity, buffer, usable, slot, entry, add",
    [
        ("1000000", "150000", "850000", "425000", "212500", "212500"),
        ("3000000", "450000", "2550000", "1275000", "637500", "637500"),
        ("10000000", "1500000", "8500000", "4250000", "2125000", "2125000"),
        ("500000", "100000", "400000", "200000", "100000", "100000"),
    ],
)
def test_krw_dynamic_sizing_examples(equity, buffer, usable, slot, entry, add):
    plan = load_strategy_kr().capital.sizing(krw(equity))
    assert plan.buffer_krw == krw(buffer)
    assert plan.usable_krw == krw(usable)
    assert plan.slot_cap_krw == krw(slot)
    assert plan.entry_krw == krw(entry)
    assert plan.add_krw == krw(add)
    assert plan.entry_krw + plan.add_krw == plan.slot_cap_krw
    assert plan.mode == "dynamic_proportional_krw"


def test_plan_shares_uses_integer_floor():
    plan = load_strategy_kr().capital.sizing(krw("1000000"))
    assert plan.shares(krw("71000")) == 2          # 212,500 / 71,000 = 2.99 -> 2주
    assert plan.shares(krw("300000")) == 0         # 1주 값이 배정보다 비쌈
    assert plan.add_shares(krw("50000")) == 4      # 212,500 / 50,000 = 4.25 -> 4주


def test_session_window_matches_korea_rules():
    session = load_strategy_kr().session
    assert (session.open_time, session.close_time) == ("09:00", "15:20")
    assert session.entry_open_delay_min == 5
    assert session.entry_close_buffer_min == 10
    assert (session.preemptive_start_min, session.preemptive_end_min) == (10, 2)
    assert "09:05~15:10" in session.describe()
    assert "15:10~15:18" in session.describe()


def test_entry_add_exit_parameters_match_us_engine():
    strategy = load_strategy_kr()
    assert strategy.entry.atr_drawdown_multiple == krw("0.45")
    assert strategy.entry.rsi_max == krw("25")
    assert strategy.entry.sma_floor_ratio == krw("0.93")
    assert strategy.entry.signal_redelivery_rsi_max == krw("30")
    assert strategy.add.trigger_pct == krw("1.5")
    assert strategy.add.atr_multiple == krw("0.8")
    assert strategy.add.max_adds == 1
    assert strategy.exit.stop_loss_pct == krw("5.0")
    assert strategy.exit.stop_loss_added_pct == krw("3.5")
    assert strategy.exit.take_profit_high_vix_pct == krw("5.0")
    assert strategy.exit.take_profit_low_vix_pct == krw("8.0")
    assert strategy.exit.time_exit_trading_days == 10


def test_paper_fee_defaults_are_korean(tmp_path):
    strategy = load_strategy_kr()
    assert strategy.paper.starting_cash_krw == krw("1000000")
    assert strategy.paper.commission_bps == krw("1.4")
    assert strategy.paper.tax_bps == krw("15")


def test_rejects_wrong_symbol_count(tmp_path):
    text = (ROOT / "config" / "strategy_kr.yaml").read_text(encoding="utf-8")
    broken = text.replace('  "105560": 0.8   # KB금융\n', "")
    path = tmp_path / "strategy_kr.yaml"
    path.write_text(broken, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_strategy_kr(path)


def test_rejects_bad_code_format(tmp_path):
    text = (ROOT / "config" / "strategy_kr.yaml").read_text(encoding="utf-8")
    broken = text.replace('"005930": 1.5', '"5930": 1.5')
    path = tmp_path / "strategy_kr.yaml"
    path.write_text(broken, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_strategy_kr(path)


def test_rejects_non_korea_close_time(tmp_path):
    text = (ROOT / "config" / "strategy_kr.yaml").read_text(encoding="utf-8")
    broken = text.replace('close_time: "15:20"', 'close_time: "16:00"')
    path = tmp_path / "strategy_kr.yaml"
    path.write_text(broken, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_strategy_kr(path)
