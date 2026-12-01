"""Final fee evidence is separate from native DEAL and execution finality."""
import copy
import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from test_shared_execution_offline import (
    _broker_order,
    _broker_trade,
)
from test_shared_execution_offline import (
    make_coordinator as _fixture,
)

from qmt_bridge.app.services.shared_account import AccountBlocked, SharedAccountLedger
from qmt_bridge.app.services.shared_execution import StrategyOrder

make_coordinator = _fixture


def completed(make, *, native=.132, split=False):
    ledger, broker, sender = make()
    intent = sender.submit('etf_probe', StrategyOrder('fee-proof','510300.SH',100,23,'4.40','10'))['intent_id']
    _broker_order(broker,status=56,filled=100)
    if split:
        _broker_trade(broker,price=4.4,quantity=40,fee=.0528,trade_id='one')
        _broker_trade(broker,price=4.4,quantity=60,fee=.0792,trade_id='two')
    else:
        _broker_trade(broker,price=4.4,fee=native)
    result = sender.refresh('etf_probe',intent)
    assert not result['reconciled'] and not result['fees_confirmed']
    return ledger, broker, sender, intent


def receipt(ledger, intent, fee=500, source='settlement-one'):
    view = ledger.intent_view(intent)
    return {'source_id':source,'source_kind':'BROKER_ORDER_SETTLEMENT',
            'account_id':ledger.broker_account,'trade_day':view['trade_day'],
            'security':view['security'],'side':view['side'],
            'children':[{k:c[k] for k in ('trade_day','exchange','broker_order_id')} for c in view['children']],
            'gross_cents':44000,'net_cash_cents':-44000-fee,'fee_cents':fee}


def test_default_coordinator_never_treats_deal_as_complete_fee(make_coordinator):
    ledger, broker, sender, intent = completed(make_coordinator)
    assert ledger.view('etf_probe')['accounting_cash'] == '499559.87'
    assert ledger.view('etf_probe')['available_cash'] == '499550'
    assert ledger.view('etf_probe')['reserved_buy_fees'] == '9.87'
    assert ledger.intent_view(intent)['state'] == 'DONE'
    assert not ledger.has_pending_execution() and ledger.has_pending_intents()
    assert ledger.pending_intents('etf_probe')[0]['execution_pending'] == 0
    calls = len(broker.calls)
    broker.query_orders = lambda *_: pytest.fail('DONE fee-only recovery must not query old orders')
    for _ in range(2):
        assert sender.refresh('etf_probe',intent)['reason'] == 'FINAL_FEE_UNCONFIRMED'
    assert len(broker.calls) == calls
    assert ledger.confirm_final_fee(intent,receipt(ledger,intent))
    assert not ledger.confirm_final_fee(intent,receipt(ledger,intent))
    assert ledger.view('etf_probe')['accounting_cash'] == '499555'
    assert ledger.view('etf_probe')['available_cash'] == '499555'
    assert ledger.view('etf_probe')['reserved_cash'] == '0'
    assert not ledger.has_pending_intents()
    assert ledger.intent_view(intent)['final_fee_cents'] == 500
    assert str(sender.scoped_events('etf_probe')['trades'][0]['commission']) == '0.132'


def test_multiple_fills_have_one_order_final_fee_not_per_fill_minima(make_coordinator):
    ledger, _, _, intent = completed(make_coordinator,split=True)
    assert ledger.intent_view(intent)['booked_fee_cents'] == 13
    ledger.confirm_final_fee(intent,receipt(ledger,intent))
    assert ledger.view('etf_probe')['accounting_cash'] == '499555'


def test_confirmed_total_can_be_less_than_native_and_refunds_delta_once(make_coordinator):
    ledger, _, _, intent = completed(make_coordinator,native=8)
    assert ledger.view('etf_probe')['accounting_cash'] == '499552'
    ledger.confirm_final_fee(intent,receipt(ledger,intent,500))
    assert ledger.view('etf_probe')['accounting_cash'] == '499555'
    assert not ledger.confirm_final_fee(intent,receipt(ledger,intent,500))


@pytest.mark.parametrize('change',[
    {'account_id':'another-account'}, {'trade_day':'20000101'},
    {'security':'510500.SH'}, {'side':'SELL'}, {'gross_cents':43999},
    {'net_cash_cents':-44499}, {'children':[{'trade_day':'20261013','exchange':'SH','broker_order_id':'wrong'}]},
    {'children':[]}, {'source_id':''}, {'source_kind':'CASH_DELTA_ESTIMATE'},
    {'fee_cents':-1}, {'fee_cents':True}, {'fee_cents':float('nan')},
    {'children':[{'trade_day':'20261013','exchange':'SH','broker_order_id':713}]},
])
def test_bad_or_unidentified_final_evidence_cannot_change_cash(make_coordinator,change):
    ledger, _, _, intent = completed(make_coordinator)
    proof = receipt(ledger,intent)
    proof.update(change)
    before = ledger.view('etf_probe')
    with pytest.raises((ValueError,AccountBlocked)):
        ledger.confirm_final_fee(intent,proof)
    assert ledger.view('etf_probe') == before
    assert not ledger.intent_view(intent)['fees_confirmed']


def test_source_revision_and_second_source_are_rejected(make_coordinator):
    ledger, _, _, intent = completed(make_coordinator)
    proof = receipt(ledger,intent)
    ledger.confirm_final_fee(intent,proof)
    before = ledger.view('etf_probe')
    revised = copy.deepcopy(proof)
    revised.update(fee_cents=501,net_cash_cents=-44501)
    with pytest.raises(AccountBlocked,match='reused or revised'):
        ledger.confirm_final_fee(intent,revised)
    with pytest.raises(AccountBlocked,match='already has'):
        ledger.confirm_final_fee(intent,receipt(ledger,intent,source='other-source'))
    assert ledger.view('etf_probe') == before


def test_trusted_fee_over_budget_commits_block_but_not_economic_changes(make_coordinator):
    ledger, _, _, intent = completed(make_coordinator)
    before = ledger.view('etf_probe')
    with pytest.raises(AccountBlocked,match='exceeds'):
        ledger.confirm_final_fee(intent,receipt(ledger,intent,1001))
    proof = receipt(ledger,intent)
    del proof['source_id']
    with pytest.raises(ValueError):
        ledger.confirm_final_fee(intent,proof)
    after = ledger.view('etf_probe')
    assert after['blocked']
    assert {k:v for k,v in after.items() if k!='blocked'} == {k:v for k,v in before.items() if k!='blocked'}


def test_valid_fee_overrun_persists_evidence_and_fences_prepared_dispatch(make_coordinator):
    ledger, _, _, intent = completed(make_coordinator)
    ledger.register_security('510500.SH','ETF','etf_probe')
    prepared = ledger.reserve('etf_probe','before-overrun','510500.SH','BUY',100,400,1000,
                              intent_id='before-overrun',trade_day=ledger.intent_view(intent)['trade_day'])
    before = ledger.view('etf_probe')
    token = ledger.observation_token()
    proof = receipt(ledger,intent,1001)
    for _ in range(2):
        with pytest.raises(AccountBlocked,match='account blocked'):
            ledger.confirm_final_fee(intent,proof)
    restored = SharedAccountLedger(ledger.path,ledger.broker_account)
    after = restored.view('etf_probe')
    assert after['blocked']
    assert {k:v for k,v in after.items() if k!='blocked'} == {k:v for k,v in before.items() if k!='blocked'}
    assert restored.intent_view(intent)['fee_status'] == 'BUDGET_EXCEEDED'
    assert not restored.intent_view(intent)['fees_confirmed']
    with closing(sqlite3.connect(ledger.path)) as db:
        row = db.execute('SELECT booked_cents,final_cents,receipt_json FROM fee_accounting WHERE intent_id=?',
                         (intent,)).fetchone()
    assert row[:2] == (13,None)
    assert json.loads(row[2]) == proof
    with pytest.raises(AccountBlocked,match='no longer permits'):
        restored.claim_dispatch(prepared)
    assert restored.intent_view(prepared)['state'] == 'PREPARED'
    with pytest.raises(AccountBlocked,match='changed during'):
        restored.broker_observation(999999999,observed_at=time.time(),expected_token=token)


@pytest.mark.parametrize('change',[
    {'account_id':'wrong-account'}, {'net_cash_cents':-45000},
    {'children':[{'trade_day':'20261013','exchange':'SH','broker_order_id':'wrong'}]},
])
def test_malformed_over_budget_claim_cannot_persist_account_block(make_coordinator,change):
    ledger, _, _, intent = completed(make_coordinator)
    proof = receipt(ledger,intent,1001)
    proof.update(change)
    before = ledger.view('etf_probe')
    with pytest.raises(AccountBlocked):
        ledger.confirm_final_fee(intent,proof)
    assert ledger.view('etf_probe') == before
    assert ledger.intent_view(intent)['fee_source_id'] is None


def test_reused_valid_source_over_budget_claim_cannot_persist_new_block(make_coordinator):
    ledger, _, _, intent = completed(make_coordinator)
    proof = receipt(ledger,intent)
    ledger.confirm_final_fee(intent,proof)
    second = another_completed(ledger,day=proof['trade_day'])
    before = ledger.view('etf_probe')
    with pytest.raises(AccountBlocked,match='reused'):
        ledger.confirm_final_fee(second,receipt(ledger,second,1001))
    assert ledger.view('etf_probe') == before
    assert ledger.intent_view(second)['fee_source_id'] is None


def test_same_receipt_concurrently_deducts_difference_once(make_coordinator):
    ledger, _, _, intent = completed(make_coordinator)
    proof = receipt(ledger,intent)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: ledger.confirm_final_fee(intent,proof),range(2))) == [False,True]
    assert ledger.view('etf_probe')['accounting_cash'] == '499555'


@pytest.mark.parametrize("drop_table", [False, True], ids=["missing-row", "missing-table"])
def test_legacy_done_never_guesses_prior_booked_fee_and_migration_preserves_economics(
    make_coordinator, drop_table,
):
    ledger, _, _, intent = completed(make_coordinator)
    with closing(sqlite3.connect(ledger.path)) as db:
        if drop_table:
            db.execute('DROP TABLE fee_accounting')
        else:
            db.execute('DELETE FROM fee_accounting WHERE intent_id=?', (intent,))
        db.commit()
    restored = SharedAccountLedger(ledger.path,ledger.broker_account)
    assert restored.intent_view(intent)['fee_status'] == 'LEGACY_BOOKED_UNKNOWN'
    pending = next(row for row in restored.pending_intents('etf_probe') if row['intent_id'] == intent)
    assert not pending['execution_pending'] and not pending['fees_confirmed']
    assert restored.has_pending_intents()
    token = restored.observation_token()
    before = restored.view('etf_probe')
    with restored.read_only() as db:
        if drop_table:
            assert db.execute("SELECT 1 FROM sqlite_master WHERE name='fee_accounting'").fetchone() is None
        else:
            assert db.execute('SELECT 1 FROM fee_accounting WHERE intent_id=?', (intent,)).fetchone() is None
    with restored._transaction() as db:
        assert restored._observation_token(db) == token
    assert before['accounting_cash'] == '499559.87'
    assert before['available_cash'] == '499549.87'
    assert restored.intent_view(intent)['fee_status'] == 'LEGACY_BOOKED_UNKNOWN'
    with pytest.raises(AccountBlocked,match='migration required'):
        restored.confirm_final_fee(intent,receipt(restored,intent))
    assert restored.record_legacy_booked_fee(intent,13,evidence_id='verified-prior-debit')
    assert not restored.record_legacy_booked_fee(intent,13,evidence_id='verified-prior-debit')
    assert restored.view('etf_probe')['accounting_cash'] == before['accounting_cash']
    with pytest.raises(AccountBlocked,match='conflicts'):
        restored.record_legacy_booked_fee(intent,14,evidence_id='verified-prior-debit')
    restored.confirm_final_fee(intent,receipt(restored,intent))
    assert restored.view('etf_probe')['accounting_cash'] == '499555'


def test_fee_metadata_changes_invalidate_stale_broker_observation(make_coordinator):
    ledger, _, _, intent = completed(make_coordinator)
    token = ledger.observation_token()
    ledger.confirm_final_fee(intent,receipt(ledger,intent))
    with pytest.raises(AccountBlocked,match='changed during'):
        ledger.broker_observation(99999999,observed_at=time.time(),expected_token=token)


def test_unknown_partial_cancel_releases_unspent_principal_not_fee_budget(make_coordinator):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit('etf_probe',StrategyOrder('partial','510300.SH',100,23,'4.4','10'))['intent_id']
    _broker_order(broker,status=53,filled=40)
    _broker_trade(broker,price=4.4,quantity=40,fee=None)
    assert sender.refresh('etf_probe',intent)['reason'] == 'BROKER_FEE_UNKNOWN'
    assert ledger.view('etf_probe')['accounting_cash'] == '499824'
    assert ledger.view('etf_probe')['reserved_cash'] == '10'
    assert ledger.view('etf_probe')['available_cash'] == '499814'


def test_fee_only_hold_is_enforced_by_new_buy_admission(make_coordinator):
    ledger, _, _, intent = completed(make_coordinator)
    with closing(sqlite3.connect(ledger.path)) as db:
        db.execute("UPDATE strategies SET cash_cents=1000 WHERE strategy_id='etf_probe'")
        db.commit()
    ledger.register_security('510500.SH','ETF','etf_probe')
    with pytest.raises(AccountBlocked,match='cash insufficient'):
        ledger.reserve('etf_probe','spend-fee','510500.SH','BUY',100,1,0,
                       intent_id='spend-fee',trade_day=ledger.intent_view(intent)['trade_day'])


def another_completed(ledger, *, day, code='510500.SH', broker_id='714', request='second'):
    ledger.register_security(code,'ETF','etf_probe')
    intent = ledger.reserve('etf_probe',request,code,'BUY',100,440,1000,
                            intent_id=request,trade_day=day)
    ledger.claim_dispatch(intent)
    ledger.bind_child(intent,day,'SH',broker_id,100)
    ledger.fill(day,'SH',broker_id,'same-fill-id',100,44000,.132)
    ledger.observe_child(day,'SH',broker_id,56,100)
    ledger.mark_send_complete(intent,full_child_set_verified=True)
    ledger.close_native_execution(intent,13)
    return intent


def test_same_daily_source_id_is_rejected_across_orders_but_can_recur_next_day(make_coordinator):
    ledger, _, _, intent = completed(make_coordinator)
    proof = receipt(ledger,intent,source='daily流水1')
    ledger.confirm_final_fee(intent,proof)
    second = another_completed(ledger,day=proof['trade_day'])
    with pytest.raises(AccountBlocked,match='reused'):
        ledger.confirm_final_fee(second,receipt(ledger,second,source='daily流水1'))
    next_day = '20261014' if proof['trade_day'] != '20261014' else '20261015'
    third = another_completed(ledger,day=next_day,broker_id='714',request='third')
    assert ledger.confirm_final_fee(third,receipt(ledger,third,source='daily流水1'))


def test_prepared_local_rejection_closes_zero_fees_and_lost_ack_replay(make_coordinator):
    ledger, _, _ = make_coordinator()
    intent = ledger.reserve('etf_probe','prepared-reject','510300.SH','BUY',100,440,1000,
                            intent_id='prepared-reject',trade_day='20261013',submission='original')
    kwargs = {'intent_id':intent,'security':'510300.SH','side':'BUY','quantity':100,
              'trade_day':'20261013','remark':'','reason':'safety gate before dispatch'}
    ledger.reject_unsubmitted('etf_probe','prepared-reject','original',**kwargs)
    assert ledger.intent_view(intent)['fees_confirmed']
    assert ledger.intent_view(intent)['final_fee_cents'] == 0
    assert ledger.pending_intents('etf_probe') == []
    assert not ledger.has_pending_intents()
    assert ledger.view('etf_probe')['available_cash'] == '500000'
    replay = ledger.reject_unsubmitted('etf_probe','prepared-reject','original',**kwargs)
    assert replay['state'] == 'DONE' and replay['local_rejection']
    assert not ledger.claim_dispatch(intent)
    assert ledger.pending_intents('etf_probe') == []


def test_confirmed_native_fee_metadata_cannot_be_evaded_by_transfer(make_coordinator):
    ledger, _, _, intent = completed(make_coordinator)
    with pytest.raises(AccountBlocked,match='pending'):
        ledger.transfer('evade','etf_probe','policy',1000,'test')
    ledger.confirm_final_fee(intent,receipt(ledger,intent))
    assert ledger.transfer('allowed','etf_probe','policy',1000,'test')


def test_new_fee_hold_invalidates_prepared_dispatch_when_cash_no_longer_backs_it(make_coordinator):
    ledger, _, _, intent = completed(make_coordinator)
    ledger.register_security('510500.SH','ETF','etf_probe')
    with closing(sqlite3.connect(ledger.path)) as db:
        db.execute("UPDATE strategies SET cash_cents=1090 WHERE strategy_id='etf_probe'")
        db.commit()
    prepared = ledger.reserve('etf_probe','prepared','510500.SH','BUY',100,1,0,
                              intent_id='prepared',trade_day=ledger.intent_view(intent)['trade_day'])
    with closing(sqlite3.connect(ledger.path)) as db:
        # A historical booking becomes unverifiable: reserve the full budget.
        db.execute('UPDATE fee_accounting SET booked_cents=NULL WHERE intent_id=?',(intent,))
        db.commit()
    with pytest.raises(AccountBlocked,match='no longer backs'):
        ledger.claim_dispatch(prepared)
    assert ledger.intent_view(prepared)['state'] == 'PREPARED'


def test_nonterminal_fill_cannot_be_finalized_by_even_identified_receipt(make_coordinator):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit('etf_probe',StrategyOrder('working','510300.SH',100,23,'4.4','10'))['intent_id']
    _broker_order(broker,status=55,filled=40)
    _broker_trade(broker,price=4.4,quantity=40,fee=.0528)
    sender.refresh('etf_probe',intent)
    before = ledger.view('etf_probe')
    proof = receipt(ledger,intent)
    proof.update(gross_cents=17600,net_cash_cents=-18100)
    with pytest.raises(AccountBlocked,match='terminal'):
        ledger.confirm_final_fee(intent,proof)
    assert ledger.view('etf_probe') == before


@pytest.mark.parametrize('cap',[0,12])
def test_invalid_legacy_buy_fee_budget_cannot_release_uncertain_cash(make_coordinator,cap):
    ledger, _, _, intent = completed(make_coordinator)
    with closing(sqlite3.connect(ledger.path)) as db:
        db.execute('UPDATE intents SET fee_cap_cents=? WHERE intent_id=?',(cap,intent))
        db.commit()
    assert ledger.view('etf_probe')['reserved_buy_fees'] == '439.87'
    assert ledger.view('etf_probe')['available_cash'] == '499120'
