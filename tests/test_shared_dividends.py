from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest

from qmt_bridge.app.services.shared_account import AccountBlocked
from qmt_bridge.app.services import ops_view
from test_shared_positions import ledger, reserve, finish, reconcile, CODE, DAY

LATER = (datetime.strptime(DAY,"%Y%m%d")+timedelta(days=1)).strftime("%Y%m%d")
EX = (datetime.strptime(DAY,"%Y%m%d")+timedelta(days=2)).strftime("%Y%m%d")
EVIDENCE = "offline synthetic dividend entitlement and actual cash receipt"


def dividend(book, cash="0.10", **kwargs):
    return book.record_corporate_action(
        CODE,EX,DAY,D(cash),D(0),D(0),source="QMT_FACTOR",
        evidence=EVIDENCE,cash_mode="receivable",**kwargs)


def seed(book, a=600, b=400):
    reserve(book,"a","a-buy",qty=a);finish(book,"a-buy",a,a*300)
    reconcile(book,a)
    reserve(book,"b","b-buy",qty=b);finish(book,"b-buy",b,b*300)
    reconcile(book,a+b)


def test_shared_and_legacy_receivable_lists_totals_and_counts(ledger):
    seed(ledger)
    event=dividend(ledger)
    with ledger._transaction() as db:
        db.execute(
            "INSERT INTO corporate_actions SELECT "
            "'legacy',security,'20200101','20191231','a',150,cash_per_share,bonus_per_share,"
            "gift_per_share,1500,cash_state,shares_expected,shares_booked,state,note,source,evidence,created_at,updated_at "
            "FROM corporate_actions WHERE event_id=?", (event["event_id"],))
    assert D(ledger.view("a")["dividend_receivable"]) == 75
    assert D(ledger.view("b")["dividend_receivable"]) == 40
    with ledger.read_only() as db:
        rows={r["strategy_id"]:r for r in ops_view.strategies(db,DAY)}
        assert D(rows["a"]["dividend_receivable"]) == 75
        assert rows["a"]["corporate_actions_open"] == 2
        assert rows["b"]["corporate_actions_open"] == 1
        assert len(ops_view.corporate_actions(db)) == 2
        assert sum(D(e["cash"]) for e in ops_view.corporate_actions(db,"a")) == 75
    before={sid:D(ledger.view(sid)["accounting_cash"]) for sid in ("a","b")}
    ledger.confirm_dividend_paid(event["event_id"],EVIDENCE,actual_cash_cents=10000)
    assert D(ledger.view("a")["accounting_cash"]) == before["a"]+60
    assert D(ledger.view("b")["accounting_cash"]) == before["b"]+40
    assert D(ledger.view("a")["dividend_receivable"]) == 15
    assert D(ledger.view("b")["dividend_receivable"]) == 0
    ledger.confirm_dividend_paid("legacy",EVIDENCE)
    assert D(ledger.view("a")["dividend_receivable"]) == 0
    with pytest.raises(AccountBlocked):
        ledger.confirm_dividend_paid(event["event_id"],EVIDENCE,actual_cash_cents=10000)
    with ledger.read_only() as db:
        assert all(s["corporate_actions_open"]==0 for s in ops_view.strategies(db,DAY))


def test_after_record_date_sale_and_new_buyer_do_not_move_entitlement(ledger):
    reserve(ledger,"a","buy",qty=1000);finish(ledger,"buy",1000,300000);reconcile(ledger,1000)
    reserve(ledger,"a","sale","SELL",1000,day=LATER)
    finish(ledger,"sale",1000,310000,day=LATER);reconcile(ledger,0)
    reserve(ledger,"b","late-buy",qty=1000,day=LATER)
    finish(ledger,"late-buy",1000,320000,day=LATER);reconcile(ledger,1000)
    event=dividend(ledger)
    assert ledger.corporate_action_list(owner="a")[0]["entitled_qty"] == 1000
    assert not ledger.corporate_action_list(owner="b")
    ledger.confirm_dividend_paid(event["event_id"],EVIDENCE,actual_cash_cents=10000)
    assert ledger.view("a")["positions"][0]["quantity"] == 0


def test_unknown_on_record_date_does_not_fix_wrong_ratio(ledger):
    seed(ledger,1000,1000)
    reserve(ledger,"a","unknown",qty=100)
    ledger.claim_dispatch("unknown");ledger.mark_unknown("unknown")
    event=dividend(ledger)
    assert event["state"] == "MANUAL"
    with ledger.read_only() as db:
        assert not db.execute("SELECT * FROM corporate_action_allocations").fetchall()
    with pytest.raises(AccountBlocked):
        ledger.confirm_dividend_paid(event["event_id"],EVIDENCE,actual_cash_cents=21000)


def test_fee_only_and_next_day_order_do_not_block_record_date(ledger):
    seed(ledger)
    with ledger._transaction() as db:
        db.execute("UPDATE fee_accounting SET final_cents=NULL WHERE intent_id='a-buy'")
    reserve(ledger,"b","later",day=LATER)
    ledger.claim_dispatch("later");ledger.mark_unknown("later")
    assert dividend(ledger)["state"] == "OPEN"


def test_actual_cash_rounding_updates_parent_and_each_strategy_once(ledger):
    seed(ledger,100,200)
    event=dividend(ledger,"0.015")
    before={sid:D(ledger.view(sid)["accounting_cash"]) for sid in ("a","b")}
    result=ledger.confirm_dividend_paid(event["event_id"],EVIDENCE,actual_cash_cents=451)
    assert result["cash_cents"] == 451
    with ledger.read_only() as db:
        parts=dict(db.execute("SELECT strategy_id,cash_cents FROM corporate_action_allocations"))
    assert parts == {"a":150,"b":301}
    assert sum(D(ledger.view(sid)["accounting_cash"])-before[sid] for sid in before) == D("4.51")


def test_shared_valuation_uses_own_cost_and_aggregate_reconciliation(ledger):
    seed(ledger)
    native={CODE:dict(stock_code=CODE,volume=1000,can_use_volume=1000,
                     market_value=3100,open_price=99)}
    with ledger.read_only() as db:
        positions=ops_view.strategy_positions(db,"a")
        rows,value,_=ops_view.value_positions(positions,native)
        assert D(value)==1860
        assert D(rows[0]["unrealized"])==60
        assert D(rows[0]["cost_price"])==3
        assert not rows[0]["mismatch"]
        result=ops_view.reconcile(ops_view.instruments(db),list(native.values()))
        assert result[0]["verdict"]=="一致" and len(result[0]["owners"])==2


@pytest.mark.parametrize("retired", [False, True])
def test_late_entitlement_after_sale_distinguishes_retirement(ledger, retired):
    seed(ledger,1000,1000)
    reserve(ledger,"a","exit","SELL",1000,day=LATER)
    finish(ledger,"exit",1000,310000,day=LATER)
    reconcile(ledger,1000)
    if retired:
        assert ledger.retire_strategy("a","retire before delayed factor") == 1009000
    before={sid:D(ledger.view(sid)["accounting_cash"]) for sid in ("a","b")}
    event=dividend(ledger)
    if retired:
        assert event["state"] == "MANUAL"
        assert "清退" in event["note"]
        with ledger.read_only() as db:
            assert not db.execute("SELECT * FROM corporate_action_allocations WHERE event_id=?",
                                  (event["event_id"],)).fetchall()
        with pytest.raises(AccountBlocked):
            ledger.confirm_dividend_paid(event["event_id"],EVIDENCE,actual_cash_cents=20000)
        assert {sid:D(ledger.view(sid)["accounting_cash"]) for sid in before} == before
    else:
        assert event["state"] == "OPEN"
        with pytest.raises(AccountBlocked,match="dividend"):
            ledger.retire_strategy("a","known dividend must settle first")
        ledger.confirm_dividend_paid(event["event_id"],EVIDENCE,actual_cash_cents=20000)
        assert D(ledger.view("a")["accounting_cash"]) == before["a"]+100
        assert D(ledger.view("b")["accounting_cash"]) == before["b"]+100


def test_known_manual_event_still_prevents_retiring_zero_holder(ledger):
    seed(ledger,1000,1000)
    reserve(ledger,"a","exit","SELL",1000,day=LATER)
    finish(ledger,"exit",1000,310000,day=LATER)
    reconcile(ledger,1000)
    assert dividend(ledger,gugai=D(1))["state"]=="MANUAL"
    with pytest.raises(AccountBlocked,match="dividend"):
        ledger.retire_strategy("a","manual entitlement remains unresolved")


def test_retired_holder_does_not_block_future_entitlement_of_survivor(ledger):
    seed(ledger,1000,1000)
    reserve(ledger,"a","exit","SELL",1000,day=LATER)
    finish(ledger,"exit",1000,310000,day=LATER)
    reconcile(ledger,1000)
    ledger.retire_strategy("a","retire before factor arrives")
    assert dividend(ledger)["state"]=="MANUAL"
    before=D(ledger.view("b")["accounting_cash"])
    record=(datetime.strptime(DAY,"%Y%m%d")+timedelta(days=30)).strftime("%Y%m%d")
    ex=(datetime.strptime(DAY,"%Y%m%d")+timedelta(days=31)).strftime("%Y%m%d")
    event=ledger.record_corporate_action(CODE,ex,record,D(".1"),D(0),D(0),
        source="QMT_FACTOR",evidence=EVIDENCE,cash_mode="receivable")
    assert event["state"]=="OPEN"
    with ledger.read_only() as db:
        assert [r["strategy_id"] for r in db.execute(
            "SELECT strategy_id FROM corporate_action_allocations WHERE event_id=?",(event["event_id"],))]==["b"]
    ledger.confirm_dividend_paid(event["event_id"],EVIDENCE,actual_cash_cents=10000)
    assert D(ledger.view("a")["accounting_cash"])==0
    assert D(ledger.view("b")["accounting_cash"])==before+100


def test_dividend_preview_rounds_the_same_way_as_the_ledger(ledger, monkeypatch, capsys):
    import importlib
    from pathlib import Path
    import sys
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    tool=importlib.import_module("ca_tool")
    reserve(ledger,"a","small",qty=500);finish(ledger,"small",500,150000);reconcile(ledger,500)
    event=dividend(ledger,"0.00005")
    assert event["cash_cents"]==3
    monkeypatch.setattr(sys,"argv",["ca_tool.py","check",event["event_id"],"--ledger",str(ledger.path)])
    tool.main()
    assert "= 0.03 元" in capsys.readouterr().out
