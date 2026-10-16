"""Local no-dispatch proof is distinct from an uncertain cancel outcome."""
from datetime import timedelta

import pytest

from qmt_bridge.cancel_dispatch import CancelNotDispatched
from qmt_bridge.pipe_control import PipeControlError
from qmt_bridge.app.services.shared_account import AccountBlocked
from qmt_bridge.app.services.shared_execution import StrategyOrder
from test_shared_execution_offline import FakeBroker, make_coordinator, _broker_order


class LocalCancelBroker(FakeBroker):
    mode = "local"
    preflights = 0
    dispatches = 0

    def cancel_order(self, order_id):
        self.preflights += 1
        if self.mode in ("local", "wrong-account", "wrong-day", "wrong-order"):
            raise CancelNotDispatched(
                account_id="other" if self.mode == "wrong-account" else "broker-mock",
                trade_day="20000101" if self.mode == "wrong-day" else self.day,
                order_id="different" if self.mode == "wrong-order" else str(order_id),
                reason="events not ready before sender entry")
        if self.mode == "ordinary-local":
            raise AssertionError("events not ready before sender entry")
        self.dispatches += 1
        if self.mode == "timeout":
            raise TimeoutError("response lost after sender entry")
        if self.mode == "native-rejection":
            return -1
        return super().cancel_order(order_id)


def prepared(make):
    ledger, broker, sender = make(LocalCancelBroker())
    intent = sender.submit("policy", StrategyOrder(
        "cancel-local", "600036.SH", 100, 24, "4.00", "20"))["intent_id"]
    _broker_order(broker, side="SELL", security="600036.SH")
    sender.refresh("policy", intent)
    broker.day = ledger.intent_view(intent)["trade_day"]
    return ledger, broker, sender, intent


def test_local_no_dispatch_preserves_resources_and_fresh_retry_is_once(make_coordinator):
    ledger, broker, sender, intent = prepared(make_coordinator)
    before = ledger.view("policy")
    result = sender.cancel("policy", intent)
    assert result["status"] == "LOCAL_NOT_DISPATCHED"
    assert result["confirmed"] is False
    assert result["orders"][0]["not_dispatched"] is True
    assert ledger.intent_view(intent)["state"] == "ACTIVE"
    assert ledger.view("policy") == before
    assert broker.dispatches == 0
    broker.mode = "ack"
    assert sender.cancel("policy", intent)["status"] == "CANCEL_PENDING"
    assert broker.dispatches == 1
    assert ledger.view("policy") == before
    with pytest.raises(AccountBlocked):
        sender.cancel("policy", intent)
    assert broker.dispatches == 1


@pytest.mark.parametrize("mode,dispatches", [
    ("ordinary-local", 0), ("timeout", 1),
    ("wrong-account", 0), ("wrong-day", 0), ("wrong-order", 0)])
def test_unproven_or_unknown_does_not_unlock(mode, dispatches, make_coordinator):
    ledger, broker, sender, intent = prepared(make_coordinator)
    before = ledger.view("policy")
    broker.mode = mode
    assert sender.cancel("policy", intent)["status"] == "CANCEL_PENDING"
    assert ledger.intent_view(intent)["state"] == "CANCEL_PENDING"
    assert ledger.view("policy") == before
    with pytest.raises(AccountBlocked):
        sender.cancel("policy", intent)
    assert broker.dispatches == dispatches
    assert broker.preflights == 1


def test_explicit_native_rejection_remains_distinct(make_coordinator):
    ledger, broker, sender, intent = prepared(make_coordinator)
    before = ledger.view("policy")
    broker.mode = "native-rejection"
    assert sender.cancel("policy", intent)["status"] == "CANCEL_REJECTED"
    assert ledger.intent_view(intent)["state"] == "ACTIVE"
    assert ledger.view("policy") == before


@pytest.mark.parametrize("fault", ["owner", "day", "child", "duplicate", "omitted"])
def test_ledger_refuses_invalid_cancel_proof_without_resource_changes(fault, make_coordinator):
    ledger, broker, sender, intent = prepared(make_coordinator)
    pending = ledger.cancel_requested("policy", intent)
    before = ledger.intent_view(intent), ledger.view("policy")
    strategy, day = "policy", broker.day
    if fault == "owner": strategy = "etf_probe"
    if fault == "day": day = "20000101"
    if fault == "child": pending = [(day, "SH", "wrong-child")]
    if fault == "duplicate": pending = pending * 2
    if fault == "omitted": pending = []
    with pytest.raises(AccountBlocked):
        ledger.record_cancel_not_dispatched(strategy, intent, day, pending)
    assert (ledger.intent_view(intent), ledger.view("policy")) == before


def test_concurrent_terminal_does_not_regress(make_coordinator):
    ledger, broker, sender, intent = prepared(make_coordinator)
    pending = ledger.cancel_requested("policy", intent)
    broker.orders[0]["order_status"] = 54
    assert sender.refresh("policy", intent)["state"] == "DONE"
    before = ledger.intent_view(intent), ledger.view("policy")
    assert ledger.record_cancel_not_dispatched("policy", intent, broker.day, pending) is False
    assert (ledger.intent_view(intent), ledger.view("policy")) == before


@pytest.mark.parametrize("second", ["ack", "timeout", "native-rejection"])
def test_mixed_children_never_unlock_pending(second, make_coordinator, monkeypatch):
    ledger, broker, sender, intent = prepared(make_coordinator)
    original = ledger.cancel_requested
    def pending_with_second(*args):
        return original(*args) + [(broker.day, "SH", "second-child")]
    monkeypatch.setattr(ledger, "cancel_requested", pending_with_second)
    original_cancel = broker.cancel_order
    def mixed(order_id):
        broker.mode = "local" if order_id == "713" else second
        return original_cancel(order_id)
    broker.cancel_order = mixed
    before = ledger.view("policy")
    assert sender.cancel("policy", intent)["status"] == "CANCEL_PENDING"
    assert ledger.intent_view(intent)["state"] == "CANCEL_PENDING"
    assert ledger.view("policy") == before
    assert broker.dispatches == 1


def test_cross_day_cancel_does_not_reach_adapter(make_coordinator):
    ledger, broker, sender, intent = prepared(make_coordinator)
    current = sender.market_clock()
    sender.market_clock = lambda: current + timedelta(days=1)
    with pytest.raises(AccountBlocked, match="old trading-day"):
        sender.cancel("policy", intent)
    assert broker.preflights == 0


def test_changed_child_terminal_without_full_settlement_cannot_unlock(make_coordinator):
    ledger, broker, sender, intent = prepared(make_coordinator)
    pending = ledger.cancel_requested("policy", intent)
    ledger.observe_child(broker.day, "SH", "713", 54, 0)
    before = ledger.intent_view(intent), ledger.view("policy")
    assert ledger.record_cancel_not_dispatched("policy", intent, broker.day, pending) is False
    assert (ledger.intent_view(intent), ledger.view("policy")) == before


def test_complete_child_set_is_required_for_no_dispatch_proof(make_coordinator):
    ledger, broker, sender = make_coordinator()
    day = sender.market_clock().strftime("%Y%m%d")
    intent = ledger.reserve("policy", "two-local-children", "600036.SH", "SELL",
                            200, 400, 2000, trade_day=day, intent_id="two-local-children")
    assert ledger.claim_dispatch(intent)
    ledger.bind_child(intent, day, "SH", "one", 100)
    ledger.bind_child(intent, day, "SH", "two", 100)
    ledger.mark_send_complete(intent, full_child_set_verified=True)
    pending = ledger.cancel_requested("policy", intent)
    before = ledger.intent_view(intent), ledger.view("policy")
    assert ledger.record_cancel_not_dispatched("policy", intent, day, pending[:1]) is False
    assert (ledger.intent_view(intent), ledger.view("policy")) == before
    assert ledger.record_cancel_not_dispatched("policy", intent, day, pending) is True
    assert ledger.intent_view(intent)["state"] == "ACTIVE"
    assert ledger.view("policy") == before[1]


def test_contract_is_compatible_but_never_identified_from_text():
    proof = CancelNotDispatched(account_id="123", trade_day="20261016", order_id="1")
    assert isinstance(proof, PipeControlError)
    assert (proof.account_id, proof.trade_day, proof.order_id) == ("123", "20261016", "1")
    with pytest.raises(ValueError):
        CancelNotDispatched(account_id="", trade_day="20261016", order_id="1")
