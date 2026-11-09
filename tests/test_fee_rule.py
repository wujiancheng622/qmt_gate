"""The fixed fee rule against the user's real settled trades, and its use as the final fee."""
from decimal import Decimal as D

import pytest
from test_shared_execution_offline import _broker_order, _broker_trade, make_coordinator  # noqa: F401

from qmt_bridge.app.services.fees import fee_cents
from qmt_bridge.app.services.shared_execution import SharedOrderCoordinator, StrategyOrder

# (security, side, amount in yuan, commission+transfer+stamp shown on the real statement)
REAL = [
    ("000100.SZ", "B", "465.00", "5.00"), ("000100.SZ", "S", "1960.00", "5.98"),
    ("000725.SZ", "B", "866.00", "5.00"), ("000725.SZ", "S", "1174.00", "5.59"),
    ("301295.SZ", "B", "42185.00", "5.00"), ("600732.SH", "B", "43152.00", "5.43"),
    ("600732.SH", "S", "43181.00", "27.02"), ("300274.SZ", "B", "31904.00", "5.00"),
    ("300274.SZ", "S", "91470.00", "53.54"), ("513050.SH", "B", "20016.60", "5.00"),
    ("513050.SH", "S", "85977.00", "5.00"), ("513300.SH", "B", "7219.90", "5.00"),
    ("513300.SH", "S", "86364.80", "5.00"), ("300476.SZ", "B", "26470.00", "5.00"),
    ("300476.SZ", "S", "78345.00", "45.87"), ("603259.SH", "S", "61698.00", "36.74"),
    ("601398.SH", "B", "805.00", "5.01"), ("601398.SH", "S", "801.00", "5.41"),
    ("510300.SH", "B", "465.10", "5.00"), ("510300.SH", "S", "466.10", "5.00"),
    ("002563.SZ", "B", "576.00", "5.00"), ("002563.SZ", "S", "575.00", "5.29"),
    ("688009.SH", "B", "1078.00", "5.01"), ("688009.SH", "B", "1569.00", "5.02"),
    ("300059.SZ", "B", "2085.00", "5.00"), ("300059.SZ", "S", "5574.00", "7.79"),
]


@pytest.mark.parametrize("security,side,amount,shown", REAL)
def test_rule_reproduces_real_statements_within_one_cent_per_item(security, side, amount, shown):
    got = D(fee_cents(security, "BUY" if side == "B" else "SELL", int(D(amount) * 100))) / 100
    assert abs(got - D(shown)) <= D("0.02"), (got, shown)   # up to 0.01 on two of the three items


def test_all_on_exchange_funds_use_the_fund_rate_and_have_no_transfer_fee_or_stamp_tax():
    gross = 200_000_00   # 200,000 yuan: above the minimum, so the rate shows
    for code in ("510300.SH", "588000.SH", "508000.SH", "159915.SZ", "161725.SZ", "180101.SZ"):
        assert fee_cents(code, "BUY", gross) == fee_cents(code, "SELL", gross) == 1000   # 0.5 per ten thousand
    assert fee_cents("600036.SH", "BUY", gross) > 1000 + 0                               # stocks pay more


def test_ordinary_cases_are_exact():
    assert fee_cents("510300.SH", "BUY", 4_000_000) == 500          # ETF: minimum commission only
    assert fee_cents("000001.SZ", "SELL", 10_000_000) == 854 + 5000  # Shenzhen: commission + stamp tax, no transfer fee
    assert fee_cents("600036.SH", "BUY", 4_315_200) == 500 + 43     # Shanghai stock buy: transfer fee, no stamp tax
    assert fee_cents("600036.SH", "SELL", 4_000_000) == 500 + 40 + 2000
    assert fee_cents("601398.SH", "BUY", 80_500) == 500 + 1         # transfer fee has a 0.01 minimum


def test_convertible_bonds_have_their_own_rule_and_are_owned_like_etfs():
    from qmt_bridge.app.services.fees import is_bond
    from qmt_bridge.app.services.shared_account import SharedAccountLedger
    for code in ("110081.SH", "113575.SH", "118027.SH", "127061.SZ", "123117.SZ", "128044.SZ"):
        assert is_bond(code) and SharedAccountLedger._asset_type(code) == "ETF"
    for code in ("600036.SH", "000001.SZ", "510300.SH", "159915.SZ", "110081.SZ"):
        assert not is_bond(code)
    # no 5 yuan minimum, no stamp tax, no transfer fee; 1 yuan (Shanghai) / 0.1 yuan (Shenzhen) minimum, 0.2 per thousand
    assert fee_cents("110081.SH", "BUY", 88_463) == fee_cents("110081.SH", "SELL", 88_463) == 100
    assert fee_cents("123117.SZ", "SELL", 110_761) == 22      # 1107.61 yuan x 0.2 per thousand, above the 0.1 yuan minimum
    assert fee_cents("123117.SZ", "SELL", 20_000) == 10
    assert fee_cents("110081.SH", "SELL", 100_000_00) == 2000


def test_convertible_bond_buys_are_whole_10_bond_lots(make_coordinator):  # noqa: F811
    from qmt_bridge.app.services.shared_execution import AccountBlocked
    ledger, broker, _ = make_coordinator()
    sender = SharedOrderCoordinator(ledger, broker=broker, require_market_session=False, fee_rule=True)
    with pytest.raises(AccountBlocked, match="10-bond lot"):
        sender.submit("etf_probe", StrategyOrder("bond-lot", "110081.SH", 5, 23, "88.429", "10"))
    with pytest.raises(AccountBlocked, match="10-bond lot"):
        sender.submit("etf_probe", StrategyOrder("bond-lot2", "110081.SH", 15, 23, "88.429", "10"))


def test_rule_is_the_final_fee_when_enabled(make_coordinator):  # noqa: F811
    ledger, broker, _ = make_coordinator()
    sender = SharedOrderCoordinator(ledger, broker=broker, require_market_session=False, fee_rule=True)
    intent = sender.submit("etf_probe", StrategyOrder("rule-final", "510300.SH", 100, 23, "4.40", "10"))["intent_id"]
    _broker_order(broker, status=56, filled=100)
    _broker_trade(broker, price=4.4, fee=0.132)
    result = sender.refresh("etf_probe", intent)
    assert result["reason"] == "FINAL_FEE_RULE" and result["fees_confirmed"] and result["final_fee_cents"] == 500
    assert not ledger.has_pending_intents()
    assert ledger.view("etf_probe")["reserved_cash"] == "0"
    assert ledger.view("etf_probe")["accounting_cash"] == "499555"   # 500000 - 440 - 5.00


def test_one_order_filled_in_several_trades_pays_the_minimum_once(make_coordinator):  # noqa: F811
    """国金按委托单收费：一个委托分成几笔成交只收一次最低5元；两个委托各收一次。"""
    ledger, broker, _ = make_coordinator()
    sender = SharedOrderCoordinator(ledger, broker=broker, require_market_session=False, fee_rule=True)
    intent = sender.submit("etf_probe", StrategyOrder("one-order", "510300.SH", 300, 23, "4.40", "10"))["intent_id"]
    _broker_order(broker, volume=300, status=56, filled=300)
    for n in range(3):
        _broker_trade(broker, quantity=100, price=4.4, fee=0.044, trade_id=f"deal{n}")
    result = sender.refresh("etf_probe", intent)
    assert result["reason"] == "FINAL_FEE_RULE" and result["final_fee_cents"] == 500   # not 3 x 500

    # per-order basis in the rule itself: two orders of 100 each pay 2 x 5.00 (not one 5.00 on the merged amount)
    assert fee_cents("510300.SH", "BUY", 44_000) * 2 == 1000
