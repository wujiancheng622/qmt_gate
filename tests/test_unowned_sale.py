"""Orders of no strategy (OPERATOR) trade holdings and cash that belong to no strategy; strategies trade only their own
(user's decisions, 2026-11-09)."""
import pytest
from test_shared_execution_offline import FakeBroker, _broker_order, _broker_trade, make_coordinator  # noqa: F401

from qmt_bridge.app.services.shared_account import OPERATOR, SharedAccountLedger
from qmt_bridge.app.services.shared_execution import AccountBlocked, SharedOrderCoordinator, StrategyOrder


class HeldBroker(FakeBroker):
    """The counter holds what `held` says and moves with the trades, like a real account."""

    def __init__(self, held):
        super().__init__()
        self.held = {"600036.SH": 1000, **held}

    def get_positions(self):
        qty = dict(self.held)
        for t in self.trades:
            qty[t["stock_code"]] = qty.get(t["stock_code"], 0) + t["traded_volume"] * (1 if t["side"] == "BUY" else -1)
        return [{"account_id": "broker-mock", "stock_code": c, "volume": q, "can_use_volume": q, "market_value": q * 100}
                for c, q in qty.items()]


def _order(sender, strategy, request, security, quantity, direction=24, price="88.50"):
    return sender.submit(strategy, StrategyOrder(request, security, quantity, direction, price, "5"))["intent_id"]


def _row(ledger, security):
    with ledger._transaction() as db:
        r = ledger._instrument(db, security)
    return (r["owner"], r["quantity"], r["sellable"]) if r else None


def _transfers(ledger, prefix):
    with ledger._transaction() as db:
        return [tuple(r) for r in db.execute(
            "SELECT source,destination,amount_cents FROM transfers WHERE transfer_id LIKE ? ORDER BY created_at",
            (prefix + "%",))]


def _cash(ledger):
    return {s: ledger.view(s)["accounting_cash"] for s in ("policy", "etf_probe")}


def _sender(make, held):
    ledger, broker, _ = make(HeldBroker(held))
    return ledger, broker, SharedOrderCoordinator(ledger, broker=broker, require_market_session=False, fee_rule=True)


def test_the_operator_sells_a_hand_bought_holding_and_the_proceeds_belong_to_no_strategy(make_coordinator):  # noqa: F811
    ledger, broker, sender = _sender(make_coordinator, {"110081.SH": 10})
    cash = _cash(ledger)
    assert _row(ledger, "110081.SH") is None                      # bought by hand: no ledger row at all
    intent = _order(sender, OPERATOR, "u1", "110081.SH", 10)
    assert _row(ledger, "110081.SH")[0] == OPERATOR               # lent while the order is open
    _broker_order(broker, volume=10, status=56, filled=10, side="SELL", security="110081.SH")
    _broker_trade(broker, quantity=10, price=88.5, side="SELL", fee=0.27, security="110081.SH")
    result = sender.refresh(OPERATOR, intent)
    assert result["state"] == "DONE" and result["reason"] == "FINAL_FEE_RULE" and result["final_fee_cents"] == 100
    assert _cash(ledger) == cash                                  # no strategy's cash moved
    assert _row(ledger, "110081.SH") == ("UNASSIGNED", 0, 0)
    assert _transfers(ledger, "op-fund:") == []
    assert _transfers(ledger, "op-ret:") == [(OPERATOR, "ACCOUNT", 88500 - 100)]
    assert ledger.view(OPERATOR)["accounting_cash"] == "0"
    assert ledger.release_operator() == 0                         # idempotent
    sender.refresh(OPERATOR, intent)                              # a replay changes nothing
    assert len(_transfers(ledger, "op-ret:")) == 1


def test_strategies_may_not_sell_what_belongs_to_no_strategy(make_coordinator):  # noqa: F811
    ledger, broker, sender = _sender(make_coordinator, {"110081.SH": 10})
    for strategy in ("policy", "etf_probe"):
        with pytest.raises(AccountBlocked):
            _order(sender, strategy, "s-" + strategy, "110081.SH", 10)
    assert broker.calls == [] and _row(ledger, "110081.SH") is None


def test_the_operator_buys_with_cash_of_no_strategy_and_the_holding_belongs_to_no_strategy(make_coordinator):  # noqa: F811
    ledger, broker, sender = _sender(make_coordinator, {})
    cash = _cash(ledger)
    intent = _order(sender, OPERATOR, "b1", "110081.SH", 10, direction=23)
    assert _transfers(ledger, "op-fund:") == [("ACCOUNT", OPERATOR, 88500 + 500)]   # price cap + fee budget
    assert ledger.release_operator() == 0 and _row(ledger, "110081.SH")[0] == OPERATOR  # open: nothing handed back
    _broker_order(broker, volume=10, status=56, filled=10, side="BUY", security="110081.SH")
    _broker_trade(broker, quantity=10, price=88.5, side="BUY", fee=0.27, security="110081.SH")
    assert sender.refresh(OPERATOR, intent)["state"] == "DONE"
    assert _cash(ledger) == cash
    assert _row(ledger, "110081.SH")[:2] == ("UNASSIGNED", 10)
    assert _transfers(ledger, "op-ret:") == [(OPERATOR, "ACCOUNT", 89000 - 88500 - 100)]
    assert ledger.view(OPERATOR)["accounting_cash"] == "0"
    broker.orders, broker.calls = [], []                          # and sells it again, still as no strategy's
    second = _order(sender, OPERATOR, "b2", "110081.SH", 10)
    _broker_order(broker, volume=10, status=56, filled=10, side="SELL", security="110081.SH")["order_id"] = "714"
    _broker_trade(broker, quantity=10, price=88.5, side="SELL", fee=0.27, security="110081.SH",
                  trade_id="deal2")["order_id"] = "714"
    assert sender.refresh(OPERATOR, second)["state"] == "DONE"
    assert _row(ledger, "110081.SH")[:2] == ("UNASSIGNED", 0) and _cash(ledger) == cash


def test_the_operator_never_spends_a_strategys_cash(make_coordinator):  # noqa: F811
    ledger, broker, sender = _sender(make_coordinator, {})
    # 10 million yuan: inside the broker's 9.1 million? no; inside what no strategy owns (9.1m - 1m)? no either.
    with pytest.raises(AccountBlocked, match="belongs to no strategy"):
        _order(sender, OPERATOR, "big", "110081.SH", 90_000, direction=23, price="95.00")
    assert broker.calls == [] and _transfers(ledger, "op-fund:") == []
    assert ledger.view(OPERATOR)["accounting_cash"] == "0"


def test_the_operator_stays_away_from_a_strategys_holding(make_coordinator):  # noqa: F811
    ledger, broker, sender = _sender(make_coordinator, {"159915.SZ": 300})
    with pytest.raises(AccountBlocked):                           # policy holds 600036
        _order(sender, OPERATOR, "x1", "600036.SH", 100)
    with pytest.raises(AccountBlocked):
        _order(sender, OPERATOR, "x2", "600036.SH", 100, direction=23, price="42.00")
    with ledger._transaction() as db:
        SharedAccountLedger._put_exclusive(db, "159915.SZ", "ETF", "UNASSIGNED", 300, 300)
        db.execute("UPDATE instruments SET blocked=1 WHERE security=?", ("159915.SZ",))   # blocked by the operator
    with pytest.raises(AccountBlocked):
        _order(sender, OPERATOR, "x3", "159915.SZ", 100)
    with pytest.raises(AccountBlocked):                           # nothing held at all
        _order(sender, OPERATOR, "x4", "113575.SH", 10)
    assert broker.calls == []


def test_more_than_the_counter_lets_us_sell_is_refused(make_coordinator):  # noqa: F811
    ledger, broker, sender = _sender(make_coordinator, {"110081.SH": 10})
    with pytest.raises(AccountBlocked):
        _order(sender, OPERATOR, "x5", "110081.SH", 20)
    assert broker.calls == []


def test_an_unfilled_sale_hands_the_holding_back_too(make_coordinator):  # noqa: F811
    ledger, broker, sender = _sender(make_coordinator, {"127061.SZ": 10})
    cash = _cash(ledger)
    intent = _order(sender, OPERATOR, "u2", "127061.SZ", 10, price="98.00")
    _broker_order(broker, volume=10, status=54, filled=0, side="SELL", security="127061.SZ")
    assert sender.refresh(OPERATOR, intent)["state"] == "DONE"
    assert _row(ledger, "127061.SZ") == ("UNASSIGNED", 10, 10)
    assert _cash(ledger) == cash and _transfers(ledger, "op-ret:") == []


def test_the_quantity_noted_on_an_unowned_row_does_not_matter(make_coordinator):  # noqa: F811
    ledger, broker, sender = _sender(make_coordinator, {"118027.SH": 10})
    with ledger._transaction() as db:
        SharedAccountLedger._put_exclusive(db, "118027.SH", "ETF", "UNASSIGNED", 0, 0)      # stale note: bought more by hand
    _order(sender, OPERATOR, "n1", "118027.SH", 10)
    assert _row(ledger, "118027.SH") == (OPERATOR, 10, 0)         # lent at the broker's quantity, all reserved


def test_a_hand_buy_into_a_row_a_strategy_emptied_is_unowned_and_freezes_nothing(make_coordinator):  # noqa: F811
    """110081 on 2026-11-09: policy adopted and sold it (row policy/0), then 10 bonds were bought by hand."""
    ledger, broker, sender = _sender(make_coordinator, {"110081.SH": 10})
    with ledger._transaction() as db:
        SharedAccountLedger._put_exclusive(db, "110081.SH", "ETF", "policy", 0, 0)
    cash = _cash(ledger)
    intent = _order(sender, OPERATOR, "h1", "110081.SH", 10)      # the reconcile before the order frees the row
    assert not ledger.view("policy")["blocked"]
    assert _transfers(ledger, "free:") == [("policy", "UNASSIGNED", 0)]
    _broker_order(broker, volume=10, status=56, filled=10, side="SELL", security="110081.SH")
    _broker_trade(broker, quantity=10, price=88.5, side="SELL", fee=0.27, security="110081.SH")
    assert sender.refresh(OPERATOR, intent)["state"] == "DONE"
    assert _cash(ledger) == cash
    assert _row(ledger, "110081.SH") == ("UNASSIGNED", 0, 0)
