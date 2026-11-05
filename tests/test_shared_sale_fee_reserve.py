"""Terminal sale cash recycling with a separate, unbooked fee budget."""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import sqlite3

import pytest

from qmt_bridge.app.services.shared_account import AccountBlocked, SharedAccountLedger
from qmt_bridge.app.services.shared_execution import StrategyOrder
from test_shared_execution_offline import make_coordinator as _coordinator_fixture, _broker_order, _broker_trade

make_coordinator = _coordinator_fixture


def sale(make, *, status=56, filled=100, fee=5):
    ledger, broker, sender = make()
    with closing(sqlite3.connect(ledger.path)) as db:
        db.execute("UPDATE strategies SET cash_cents=10000 WHERE strategy_id='policy'")
        db.commit()
    intent = sender.submit('policy', StrategyOrder('sale', '600036.SH', 100, 24, '41', '30'))['intent_id']
    _broker_order(broker, side='SELL', security='600036.SH', status=status, filled=filled)
    _broker_trade(broker, side='SELL', security='600036.SH', quantity=filled, price=41, fee=fee)
    sender.refresh('policy', intent)
    return ledger, broker, sender, intent


@pytest.mark.parametrize('fee', [None, 0, 5])
def test_terminal_sale_recycles_principal_but_does_not_invent_final_expense(make_coordinator, fee):
    ledger, broker, sender, intent = sale(make_coordinator, fee=fee)
    view = ledger.view('policy')
    assert view['accounting_cash'] == '4200'
    assert view['unsettled_sale_proceeds'] == '0'
    assert view['reserved_sale_fees'] == view['reserved_cash'] == '30'
    assert view['available_cash'] == '4170'
    assert ledger.intent_view(intent)['state'] == 'SELL_SETTLEMENT_PENDING'
    # The native fee is NOT assumed to include every tax or booked early.
    assert ledger.view('etf_probe')['available_cash'] == '500000'
    sender.submit('policy', StrategyOrder('rebuy-same', '600036.SH', 1000, 23, '4', '5'))
    assert len(broker.calls) == 2


def test_working_or_unknown_sale_cannot_recycle_its_fill(make_coordinator):
    ledger, _, _, _ = sale(make_coordinator, status=55, filled=40)
    view = ledger.view('policy')
    assert view['unsettled_sale_proceeds'] == '1640'
    assert view['reserved_sale_fees'] == '0'
    assert view['available_cash'] == '100'


def test_terminal_partial_cancel_retains_fee_and_releases_shares_only_once(make_coordinator):
    ledger, _, sender, intent = sale(make_coordinator, status=53, filled=40)
    for _ in range(3):
        sender.refresh('policy', intent)
        view = ledger.view('policy')
        assert view['available_cash'] == '1710'
        assert view['positions'][0]['sellable'] == 960
        assert view['reserved_sale_fees'] == '30'
    restored = SharedAccountLedger(ledger.path, ledger.broker_account)
    assert restored.view('policy') == ledger.view('policy')


def test_buy_admission_and_two_concurrent_buys_respect_fee_budget(make_coordinator):
    ledger, _, _, _ = sale(make_coordinator)
    for code in ('601888.SH', '002415.SZ'):
        ledger.register_security(code, 'STOCK', 'policy')
    with pytest.raises(AccountBlocked, match='cash insufficient'):
        ledger.reserve('policy', 'overspend', '601888.SH', 'BUY', 100, 4170, 1,
                       intent_id='overspend', trade_day='20261012')
    def reserve(code):
        try:
            return ledger.reserve('policy', code, code, 'BUY', 100, 3000, 0,
                                  intent_id=code, trade_day='20261012')
        except AccountBlocked:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(r is not None for r in pool.map(reserve, ('601888.SH', '002415.SZ'))) == 1
    assert ledger.view('policy')['available_cash'] == '1170'


def test_verified_full_fee_finalization_deducts_once_and_releases_only_budget(make_coordinator):
    ledger, _, _, intent = sale(make_coordinator)
    assert ledger.settle(intent, 800)  # explicit full-fee evidence at the ledger seam
    assert not ledger.settle(intent, 800)
    view = ledger.view('policy')
    assert view['accounting_cash'] == view['available_cash'] == '4192'
    assert view['reserved_sale_fees'] == '0'
    assert view['unsettled_sale_proceeds'] == '0'


@pytest.mark.parametrize('cap', [0, 400])
def test_missing_or_exceeded_fee_budget_keeps_all_principal_unspendable(make_coordinator, cap):
    ledger, _, _, intent = sale(make_coordinator)
    with closing(sqlite3.connect(ledger.path)) as db:
        db.execute('UPDATE intents SET fee_cap_cents=? WHERE intent_id=?', (cap, intent))
        db.commit()
    assert ledger.view('policy')['available_cash'] == '100'
    assert ledger.view('policy')['reserved_sale_fees'] == '4100'


def test_fee_only_pending_can_refresh_global_cash_but_external_working_order_cannot(make_coordinator):
    ledger, broker, sender, _ = sale(make_coordinator)
    assert ledger.has_pending_intents() and not ledger.has_pending_execution()
    with closing(sqlite3.connect(ledger.path)) as db:
        db.execute('UPDATE control SET headroom=100')
        db.commit()
    sender._observe_broker_cash()
    with closing(sqlite3.connect(ledger.path)) as db:
        assert db.execute('SELECT headroom FROM control').fetchone()[0] > 100
        db.execute('UPDATE control SET headroom=100')
        db.commit()
    broker.orders.append({'order_status': 50})
    sender._observe_broker_cash()                 # an outside working order: observed, never rebased
    with closing(sqlite3.connect(ledger.path)) as db:
        assert db.execute('SELECT headroom FROM control').fetchone()[0] == 100
    assert Decimal(ledger.view('policy')['available_cash']) == Decimal('4170')


def test_late_fee_above_budget_blocks_already_prepared_buy_dispatch(make_coordinator):
    ledger, broker, sender, intent = sale(make_coordinator, fee=0)
    ledger.register_security('601888.SH', 'STOCK', 'policy')
    buy = ledger.reserve('policy', 'prepared-buy', '601888.SH', 'BUY', 100, 4000, 0,
                         intent_id='prepared-buy', trade_day='20261012')
    broker.trades[0]['commission'] = 31
    with pytest.raises(AccountBlocked, match='fees exceed'):
        sender.refresh('policy', intent)
    assert ledger.view('policy')['blocked'] is True
    with pytest.raises(AccountBlocked):
        ledger.claim_dispatch(buy)


@pytest.mark.parametrize('status,filled,allowed', [(56,100,True),(53,40,True),(55,40,False)])
def test_closed_buy_fee_delay_cannot_block_risk_sell_but_working_buy_still_does(make_coordinator, status, filled, allowed):
    ledger, broker, sender = make_coordinator()
    original_positions = broker.get_positions
    def positions():
        rows = original_positions()
        for row in rows:
            if row['stock_code'] == '600036.SH':
                row['can_use_volume'] = 1000  # Today's bought shares remain T+1 locked.
        return rows
    broker.get_positions = positions
    buy = sender.submit('policy', StrategyOrder('buy-fee-pending','600036.SH',100,23,'4','5'))['intent_id']
    _broker_order(broker, side='BUY',security='600036.SH',status=status,filled=filled)
    _broker_trade(broker,side='BUY',security='600036.SH',quantity=filled,price=4,fee=0)
    sender.refresh('policy',buy)
    fee_budget = ledger.view('policy')['reserved_cash']
    def send(request):
        broker.calls.append(request)
        return 714
    broker.submit_order = send
    request = StrategyOrder('risk-sell','600036.SH',100,24,'41','30')
    if allowed:
        assert sender.submit('policy',request)['status'] == 'UNKNOWN'
        assert len(broker.calls) == 2
        assert ledger.view('policy')['reserved_cash'] == fee_budget
        assert ledger.intent_view(buy)['state'] != 'DONE'
    else:
        with pytest.raises(AccountBlocked, match='unsettled'):
            sender.submit('policy',request)
        assert len(broker.calls) == 1


def test_closed_buy_sellability_uses_confirmed_native_position_not_a_lagging_snapshot(make_coordinator):
    ledger, broker, sender = make_coordinator()
    buy = sender.submit('policy',StrategyOrder('lagging-buy','600036.SH',100,23,'4','5'))['intent_id']
    _broker_order(broker,side='BUY',security='600036.SH',status=56,filled=100)
    _broker_trade(broker,side='BUY',security='600036.SH',quantity=100,price=4,fee=0)
    sender.refresh('policy',buy)
    broker.get_positions = lambda: [{'account_id':'broker-mock','stock_code':'600036.SH',
                                    'volume':1000,'can_use_volume':1000,'market_value':4000}]
    with pytest.raises(AccountBlocked,match='not ready for sell'):
        sender.submit('policy',StrategyOrder('risk-sell','600036.SH',100,24,'41','30'))
    assert len(broker.calls) == 1
    assert not ledger.view('policy')['blocked']
