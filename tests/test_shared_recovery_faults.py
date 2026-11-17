"""New recovery failures runnable outside market hours against temporary ledgers."""
import json
import sqlite3
from contextlib import closing

import pytest

from qmt_bridge.app.services.shared_account import AccountBlocked
from test_shared_execution_offline import make_coordinator as _fixture, buy, _broker_order, _broker_trade

make_coordinator = _fixture


def ready(make_coordinator):
    ledger,broker,sender = make_coordinator()
    intent = sender.submit("etf_probe",buy("recovery-fault"))["intent_id"]
    order = _broker_order(broker,status=55,filled=0)
    sender.refresh("etf_probe",intent)
    return ledger,broker,sender,intent,order


def test_sqlite_failure_after_fill_insert_rolls_back_all_economics_and_material(make_coordinator):
    ledger,broker,sender,intent,order = ready(make_coordinator)
    before = ledger.view("etf_probe")
    _broker_trade(broker)
    order.update(order_status=56,traded_volume=100)
    with closing(sqlite3.connect(ledger.path)) as db:
        db.execute("CREATE TRIGGER reject_position_update BEFORE UPDATE ON strategy_positions BEGIN SELECT RAISE(ABORT,'injected storage failure'); END")
    with pytest.raises(sqlite3.IntegrityError,match="injected storage failure"):
        sender.refresh("etf_probe",intent)
    assert ledger.view("etf_probe") == before
    assert ledger.intent_view(intent)["filled"] == 0
    assert sender.scoped_events("etf_probe")["trades"] == []
    with closing(sqlite3.connect(ledger.path)) as db:
        assert db.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 0
        db.execute("DROP TRIGGER reject_position_update")
    assert sender.refresh("etf_probe",intent)["state"] == "DONE"
    assert ledger.intent_view(intent)["filled"] == 100
    assert len(broker.calls) == 1


@pytest.mark.parametrize("table",["fills","children"])
@pytest.mark.parametrize("material",["[]","{invalid"])
def test_broken_replay_json_is_reported_as_a_ledger_failure(make_coordinator,table,material):
    ledger,broker,sender,intent,order = ready(make_coordinator)
    _broker_trade(broker)
    order.update(order_status=56,traded_volume=100)
    sender.refresh("etf_probe",intent)
    with closing(sqlite3.connect(ledger.path)) as db:
        db.execute(f"UPDATE {table} SET event_json=?",(material,))
        db.commit()
    with pytest.raises(AccountBlocked,match="replay material"):
        sender.scoped_events("etf_probe")
    assert ledger.intent_view(intent)["filled"] == 100
    assert len(broker.calls) == 1


def test_state_closing_during_broker_query_cannot_be_reopened_by_a_new_fill_id(make_coordinator):
    ledger,broker,sender,intent,order = ready(make_coordinator)
    original = _broker_trade(broker,trade_id="original")
    order.update(order_status=56,traded_volume=100)
    original_query = broker.query_trades
    def raced_query():
        broker.query_trades = original_query
        sender.refresh("etf_probe",intent)
        return [{**original,"traded_id":"late-replacement"}]
    broker.query_trades = raced_query
    with pytest.raises(AccountBlocked):
        sender.refresh("etf_probe",intent)
    assert ledger.intent_view(intent)["state"] == "DONE"
    assert ledger.intent_view(intent)["filled"] == 100
    assert [r["traded_id"] for r in sender.scoped_events("etf_probe")["trades"]] == ["original"]
    assert len(broker.calls) == 1


@pytest.mark.parametrize("field",["traded_price","traded_time"])
def test_missing_legacy_replay_fact_is_not_fabricated_or_rebooked(make_coordinator,field):
    ledger,broker,sender,intent,order = ready(make_coordinator)
    trade = _broker_trade(broker)
    order.update(order_status=56,traded_volume=100)
    sender.refresh("etf_probe",intent)
    before = ledger.view("etf_probe")
    with closing(sqlite3.connect(ledger.path)) as db:
        db.execute("UPDATE fills SET event_json=NULL")
        db.commit()
    del trade[field]
    with pytest.raises(AccountBlocked):
        sender.refresh("etf_probe",intent)
    assert ledger.view("etf_probe") == before
    assert ledger.needs_event_backfill(intent)
    assert sender.scoped_events("etf_probe")["trades"] == []
    assert len(broker.calls) == 1


@pytest.mark.parametrize("field,value",[
    ("stock_code","510500.SH"),("account_id","foreign-account"),("side","SELL"),
    ("traded_price",40),("traded_time",946684800),
])
def test_corrupt_replay_identity_or_economics_cannot_escape_the_scoped_reader(make_coordinator,field,value):
    ledger,broker,sender,intent,order = ready(make_coordinator)
    _broker_trade(broker)
    order.update(order_status=56,traded_volume=100)
    sender.refresh("etf_probe",intent)
    before = ledger.view("etf_probe")
    with closing(sqlite3.connect(ledger.path)) as db:
        event = json.loads(db.execute("SELECT event_json FROM fills").fetchone()[0])
        event[field] = value
        db.execute("UPDATE fills SET event_json=?",(json.dumps(event),))
        db.commit()
    with pytest.raises(AccountBlocked):
        sender.scoped_events("etf_probe")
    assert ledger.view("etf_probe") == before
