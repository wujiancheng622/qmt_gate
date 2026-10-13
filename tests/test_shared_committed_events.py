"""Adversarial admission, durable replay and compatibility checks with fake QMT."""
import copy
from contextlib import closing
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest

from qmt_bridge.app.services.shared_account import AccountBlocked
from test_shared_execution_offline import make_coordinator as _coordinator_fixture, buy, _broker_order, _broker_trade

make_coordinator = _coordinator_fixture


def opening(make, *, status=56, filled=100, price="4.00"):
    ledger, broker, sender = make()
    intent = sender.submit("etf_probe", buy("committed-events", price=price))["intent_id"]
    order = _broker_order(broker, status=status, filled=filled)
    return ledger, broker, sender, intent, order


@pytest.mark.parametrize("change", [
    {"traded_price":4.5,"traded_amount":450}, {"traded_amount":1},
    {"commission":-1}, {"commission":float("nan")}, {"commission":float("inf")},
    {"commission":"bad-fee"}, {"commission":True}, {"traded_price":True},
    {"traded_volume":100.0}, {"traded_price":float("nan")},
])
def test_rejected_economics_never_enter_the_ledger_or_any_scoped_export(make_coordinator, change):
    ledger, broker, sender, intent, _ = opening(make_coordinator)
    trade = _broker_trade(broker)
    trade.update(change)
    before = ledger.view("etf_probe")
    with pytest.raises(AccountBlocked):
        sender.refresh("etf_probe", intent)
    assert ledger.intent_view(intent)["filled"] == 0
    assert ledger.view("etf_probe") == before
    assert sender.scoped_events("etf_probe") == {"orders":[],"trades":[]}
    assert len(broker.calls) == 1


@pytest.mark.parametrize("fee", [None, 0])
def test_fee_pending_fill_is_replayed_and_late_fee_settles_only_once(make_coordinator, fee):
    ledger, broker, sender, intent, _ = opening(make_coordinator)
    trade = _broker_trade(broker, fee=fee)
    result = sender.refresh("etf_probe", intent)
    assert result["reason"] == "BROKER_FEE_UNKNOWN"
    assert len(sender.scoped_events("etf_probe")["trades"]) == 1
    assert len(sender.scoped_events("etf_probe")["orders"]) == 1
    cash_before_fee = Decimal(ledger.view("etf_probe")["accounting_cash"])
    trade["commission"] = 5
    assert sender.refresh("etf_probe", intent)["state"] == "DONE"
    after = ledger.view("etf_probe")
    assert Decimal(after["accounting_cash"]) == cash_before_fee - 5
    sender.refresh("etf_probe", intent)
    assert ledger.view("etf_probe") == after
    assert ledger.intent_view(intent)["filled"] == 100


def test_historical_fills_cannot_disappear_from_cumulative_admission(make_coordinator):
    ledger, broker, sender, intent, order = opening(make_coordinator,status=55,filled=40)
    _broker_trade(broker,quantity=40,fee=2,trade_id="known-40")
    sender.refresh("etf_probe",intent)
    before = ledger.view("etf_probe")
    broker.trades.clear()
    _broker_trade(broker,quantity=80,fee=3,trade_id="new-80")
    order["traded_volume"] = 100
    with pytest.raises(AccountBlocked,match="overfill"):
        sender.refresh("etf_probe",intent)
    assert ledger.view("etf_probe") == before
    assert [t["traded_id"] for t in sender.scoped_events("etf_probe")["trades"]] == ["known-40"]


def test_two_step_valid_partial_replay_and_restart_do_not_depend_on_the_fresh_list(make_coordinator):
    ledger, broker, sender, intent, order = opening(make_coordinator,status=55,filled=40)
    first = _broker_trade(broker,quantity=40,fee=2,trade_id="first-40")
    sender.refresh("etf_probe",intent)
    _broker_trade(broker,quantity=60,fee=3,trade_id="remaining-60")
    broker.trades.append(copy.deepcopy(first))
    order.update(order_status=56,traded_volume=100)
    broker.get_positions = lambda:[{"account_id":"broker-mock","stock_code":"600036.SH","volume":1000,"can_use_volume":1000},
                                  {"account_id":"broker-mock","stock_code":"510300.SH","volume":100,"can_use_volume":0}]
    assert sender.refresh("etf_probe",intent)["state"] == "DONE"
    before = ledger.view("etf_probe")
    broker.query_orders = broker.query_trades = lambda *args: (_ for _ in ()).throw(AssertionError("GET must not query QMT"))
    _, _, restarted = make_coordinator(broker)
    events = restarted.scoped_events("etf_probe")
    assert sum(t["traded_volume"] for t in events["trades"]) == 100
    assert len(events["trades"]) == 2
    assert events["orders"][0]["order_status"] == 56
    assert ledger.view("etf_probe") == before


def test_settled_trade_id_replacement_never_renames_the_committed_fill(make_coordinator):
    ledger, broker, sender, intent, _ = opening(make_coordinator)
    original = _broker_trade(broker,trade_id="original-100")
    sender.refresh("etf_probe",intent)
    before = ledger.view("etf_probe")
    broker.trades = [{**original,"traded_id":"replacement-100"}]
    assert [t["traded_id"] for t in sender.scoped_events("etf_probe")["trades"]] == ["original-100"]
    with pytest.raises(AccountBlocked,match="late|overfill"):
        ledger.record_broker_fills(intent,broker.trades)
    assert ledger.view("etf_probe") == before


@pytest.mark.parametrize("field,value",[("traded_price",4.001),("traded_time",1_000_000_000),
                                       ("traded_amount",399),("commission",6)])
def test_conflicting_replay_cannot_change_old_committed_facts(make_coordinator,field,value):
    ledger, broker, sender, intent, _ = opening(make_coordinator,status=55,filled=100)
    trade = _broker_trade(broker)
    sender.refresh("etf_probe",intent)
    before = ledger.view("etf_probe")
    trade[field] = value
    with pytest.raises(AccountBlocked):
        sender.refresh("etf_probe",intent)
    assert ledger.view("etf_probe") == before
    assert sender.scoped_events("etf_probe")["trades"][0][field] != value


def test_terminal_order_waits_for_missing_fill_but_fee_pending_fill_can_be_consumed(make_coordinator):
    _, broker, sender, intent, _ = opening(make_coordinator)
    assert sender.refresh("etf_probe",intent)["reason"] == "FRESH_ORDER_TRADE_MISMATCH"
    assert sender.scoped_events("etf_probe") == {"orders":[],"trades":[]}
    _broker_trade(broker,fee=None)
    assert sender.refresh("etf_probe",intent)["reason"] == "BROKER_FEE_UNKNOWN"
    events = sender.scoped_events("etf_probe")
    assert len(events["trades"]) == len(events["orders"]) == 1


def test_a_fill_ahead_of_order_observation_is_not_lost(make_coordinator):
    ledger, broker, sender, intent, order = opening(make_coordinator,status=50,filled=0)
    _broker_trade(broker,fee=None)
    sender.refresh("etf_probe",intent)
    assert ledger.intent_view(intent)["filled"] == 100
    assert len(sender.scoped_events("etf_probe")["trades"]) == 1
    order.update(order_status=56,traded_volume=100)
    sender.refresh("etf_probe",intent)
    assert len(sender.scoped_events("etf_probe")["orders"]) == 1


def test_batch_admission_rolls_back_uncommitted_good_row_but_preserves_prior_batches(make_coordinator):
    ledger, broker, sender, intent, order = opening(make_coordinator,status=55,filled=40)
    _broker_trade(broker,quantity=40,fee=2,trade_id="first")
    sender.refresh("etf_probe",intent)
    before = ledger.view("etf_probe")
    _broker_trade(broker,quantity=20,fee=1,trade_id="second")
    _broker_trade(broker,quantity=20,fee=-1,trade_id="invalid")
    order["traded_volume"] = 80
    with pytest.raises(AccountBlocked):
        sender.refresh("etf_probe",intent)
    assert ledger.view("etf_probe") == before
    assert [t["traded_id"] for t in sender.scoped_events("etf_probe")["trades"]] == ["first"]


def test_concurrent_identical_observations_apply_once(make_coordinator):
    ledger, broker, sender, intent, order = opening(make_coordinator,status=55,filled=0)
    sender.refresh("etf_probe",intent)
    before = ledger.view("etf_probe")
    _broker_trade(broker)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _:ledger.record_broker_fills(intent,broker.trades),range(2)))
    assert len(results) == 2
    assert Decimal(ledger.view("etf_probe")["accounting_cash"]) == Decimal(before["accounting_cash"]) - 400
    assert ledger.intent_view(intent)["filled"] == 100
    assert len(sender.scoped_events("etf_probe")["trades"]) == 1


def test_explicit_old_schema_upgrade_and_done_backfill_do_not_rebook_economics(make_coordinator):
    ledger, broker, sender, intent, _ = opening(make_coordinator)
    _broker_trade(broker)
    sender.refresh("etf_probe",intent)
    before = ledger.view("etf_probe")
    with closing(sqlite3.connect(ledger.path)) as db:
        db.execute("ALTER TABLE fills DROP COLUMN event_json")
        db.execute("ALTER TABLE children DROP COLUMN event_json")
    assert ledger.upgrade_event_schema() == [intent]
    assert ledger.upgrade_event_schema() == [intent]
    assert ledger.view("etf_probe") == before
    result = sender.refresh("etf_probe",intent)
    assert result['reason'] == 'FINAL_FEE_UNCONFIRMED'
    assert not result['fees_confirmed']
    assert not ledger.needs_event_backfill(intent)
    assert ledger.view("etf_probe") == before
    assert len(sender.scoped_events("etf_probe")["trades"]) == 1
    assert len(broker.calls) == 1


@pytest.mark.parametrize("flag",[True,False,None])
@pytest.mark.parametrize("field,value",[("InstrumentStatus",1.0),("InstrumentStatus",None),
                                       ("InstrumentStatus",True),("VolumeMultiple",10),
                                       ("VolumeMultiple",True),("openInt",14),("stockStatus",None)])
def test_common_native_evidence_cannot_be_bypassed_by_the_legacy_flag(make_coordinator,flag,field,value):
    _, broker, sender = make_coordinator()
    detail = broker.get_instrument_detail("510300.SH")
    detail["IsTrading"] = flag
    tick = broker.get_tick_data("510300.SH")
    (detail if field in detail else tick)[field] = value
    broker.get_instrument_detail = lambda _:detail
    broker.get_tick_data = lambda _:tick
    with pytest.raises(AccountBlocked):
        sender.submit("etf_probe",buy("native-common",price="0"))
    assert not broker.calls


@pytest.mark.parametrize("flag",[True,False,None])
def test_normal_native_common_evidence_keeps_all_supported_legacy_flags_usable(make_coordinator,flag):
    _, broker, sender = make_coordinator()
    detail = broker.get_instrument_detail("510300.SH")
    detail["IsTrading"] = flag
    broker.get_instrument_detail = lambda _:detail
    sender.submit("etf_probe",buy("native-common-normal",price="0"))
    assert len(broker.calls) == 1
