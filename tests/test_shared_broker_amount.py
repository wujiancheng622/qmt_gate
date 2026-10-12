"""Native money tails must not block real fills or change client budgets."""
import pytest
from decimal import Decimal
import copy
from contextlib import closing
import sqlite3

from qmt_bridge.app.services.shared_account import broker_amount_cents, to_cents, same_native_fee, AccountBlocked
from test_shared_execution_offline import make_coordinator as _fixture, buy, _broker_order, _broker_trade

make_coordinator = _fixture


def test_observed_native_440_yuan_binary_tail_is_exactly_44000_cents():
    assert broker_amount_cents(440.00000000000006) == 44000
    with pytest.raises(ValueError):
        to_cents(440.00000000000006)


@pytest.mark.parametrize("value",[12.001,440.0001,float('nan'),float('inf'),-1,True,'440.00000000000006'])
def test_fractional_cent_or_invalid_money_is_not_relabelled_as_roundoff(value):
    with pytest.raises(ValueError):
        broker_amount_cents(value)


@pytest.mark.parametrize('raw,allowed', [(27.839100000000002,True),('27.839100000000002',False),
                                       (27.839100001,False),(27.84,False)])
def test_observed_fee_tail_does_not_relax_actual_fee_revision_or_exact_text(raw, allowed):
    assert same_native_fee(Decimal('27.8391'),Decimal(str(raw)),raw) is allowed


@pytest.mark.parametrize('settled,old,new', [(False,5.0,5.000000000000001),
                                          (True,5.0,5.000000000000001),
                                          (True,5.000000000000001,5.0)])
def test_repeated_float_fee_preserves_original_journal_and_settlement(make_coordinator, settled, old, new):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit('etf_probe',buy())['intent_id']
    order = _broker_order(broker,status=56 if settled else 55,filled=100)
    trade = _broker_trade(broker,fee=old)
    sender.refresh('etf_probe',intent)
    before = ledger.view('etf_probe')
    with closing(sqlite3.connect(ledger.path)) as db:
        stored = db.execute('SELECT commission_raw FROM fills').fetchone()[0]
    changed = copy.deepcopy(trade)
    changed['commission'] = new
    # Exercise the persistent duplicate check even for DONE backfill, rather
    # than taking refresh's ALREADY_SETTLED shortcut.
    assert ledger.record_broker_fills(intent,[changed,copy.deepcopy(trade)]) == {'713':100}
    assert ledger.view('etf_probe') == before
    with closing(sqlite3.connect(ledger.path)) as db:
        assert db.execute('SELECT commission_raw FROM fills').fetchone()[0] == stored
    if not settled:
        order['order_status'] = 56
        trade['commission'] = new
        sender.refresh('etf_probe',intent)
        assert ledger.view('etf_probe')['accounting_cash'] == '499595'
    changed['commission'] = 5.000001
    with pytest.raises(AccountBlocked,match='commission'):
        ledger.record_broker_fills(intent,[changed])
