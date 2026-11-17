"""A terminal sale's fee belongs to its intent, not a surviving position row."""
from decimal import Decimal as D
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import time

import pytest

from qmt_bridge.app.services.shared_account import OpeningHolding, SharedAccountLedger
from qmt_bridge.app.services.shared_execution import SharedOrderCoordinator, StrategyOrder
from test_shared_review_fixes import Counter, ACCOUNT


def pending_old_sale(tmp_path, keep_old_code):
    old_code,new_code="510300.SH","510500.SH"
    book=SharedAccountLedger(tmp_path/"ledger.sqlite3",ACCOUNT)
    book.initialize({"a":1000000},3000000,
                    (OpeningHolding(old_code,"a",100,100,"ETF"),),
                    observed_at=time.time()-1,trading_enabled=True)
    broker=Counter(3000000,{old_code:100})
    sender=SharedOrderCoordinator(book,broker=broker,require_market_session=False,fee_rule=False)
    sold=sender.submit("a",StrategyOrder("old-sale",old_code,100,24,"3.00","5"))["intent_id"]
    broker.fill(0)
    result=sender.refresh("a",sold)
    assert result["state"]=="SELL_SETTLEMENT_PENDING"
    assert D(book.view("a")["reserved_sale_fees"])==5
    codes=[new_code,old_code] if keep_old_code else [new_code]
    book.enable_shared_strategy("a",codes,{},broker.get_positions(),"enable after closed sale")
    if not keep_old_code:
        assert old_code not in {p["security"] for p in book.view("a")["positions"]}
        book.register_shared_security(old_code,0,"another shared strategy uses the empty ETF")
    book.add_strategy("b","ETF",1000000,"new shared member",position_mode="shared")
    bought=sender.submit("b",StrategyOrder("new-buy",old_code,100,23,"4.00","5"))["intent_id"]
    broker.fill(500)
    sender.refresh("b",bought)
    before_b=book.view("b")
    with book.read_only() as db:
        available=db.execute("SELECT sellable FROM instruments WHERE security=?",(old_code,)).fetchone()[0]
    return book,broker,sender,sold,before_b,available


@pytest.mark.parametrize("keep_old_code", [False, True])
@pytest.mark.parametrize("rule_final", [False, True])
def test_old_sale_fee_after_enable_and_another_shared_holder(tmp_path, keep_old_code, rule_final):
    book,broker,sender,sold,before_b,available=pending_old_sale(tmp_path,keep_old_code)
    old_code="510300.SH"
    broker.trades[0]["commission"]=5
    broker.cash-=500
    sender._fee_rule=rule_final
    result=sender.refresh("a",sold)
    assert result["state"]=="DONE" and result["fees_confirmed"] is rule_final
    assert D(book.view("a")["accounting_cash"])==10295
    assert D(book.view("a")["reserved_sale_fees"])==0
    assert book.view("b")["accounting_cash"]==before_b["accounting_cash"]
    assert book.view("b")["positions"]==before_b["positions"]
    sender.refresh("a",sold)
    book.settle(sold,500)
    assert D(book.view("a")["accounting_cash"])==10295
    with book.read_only() as db:
        assert db.execute("SELECT sellable FROM instruments WHERE security=?",(old_code,)).fetchone()[0]==available


@pytest.mark.parametrize("rule_final", [False, True])
def test_concurrent_late_fee_charges_once_and_keeps_remaining_budget(tmp_path, monkeypatch, rule_final):
    book,broker,sender,sold,before_b,available=pending_old_sale(tmp_path,False)
    broker.trades[0]["commission"]=2
    broker.cash-=500 if rule_final else 200
    sender._fee_rule=rule_final
    with book.read_only() as db:
        headroom=db.execute("SELECT headroom FROM control").fetchone()[0]
    original=book.close_native_execution
    # Both refresh calls observe a fee-pending sale before either books its fee.
    barrier=Barrier(2,timeout=10)
    def close_together(*args,**kwargs):
        barrier.wait()
        return original(*args,**kwargs)
    monkeypatch.setattr(book,"close_native_execution",close_together)
    with ThreadPoolExecutor(max_workers=2) as pool:
        answers=list(pool.map(lambda _:sender.refresh("a",sold),range(2)))
    assert all(a["state"]=="DONE" for a in answers)
    view=book.view("a")
    assert D(view["accounting_cash"]) == (D(10295) if rule_final else D(10298))
    assert D(view["reserved_sale_fees"]) == (D(0) if rule_final else D(3))
    assert book.intent_view(sold)["fees_confirmed"] is rule_final
    assert book.view("b")["accounting_cash"]==before_b["accounting_cash"]
    assert book.view("b")["positions"]==before_b["positions"]
    with book.read_only() as db:
        assert db.execute("SELECT sellable FROM instruments WHERE security='510300.SH'").fetchone()[0]==available
        assert db.execute("SELECT headroom FROM control").fetchone()[0]==headroom
