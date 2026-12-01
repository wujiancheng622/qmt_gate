"""Shared holdings use only synthetic counters and temporary SQLite files."""
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from qmt_bridge.app.services.shared_account import SharedAccountLedger, AccountBlocked, AdmissionRejected
from qmt_bridge.app.services.shared_execution import SharedOrderCoordinator, StrategyOrder
from test_shared_execution_offline import FakeBroker

CODE = "510300.SH"
DAY = time.strftime("%Y%m%d")


@pytest.fixture
def ledger(tmp_path):
    book = SharedAccountLedger(tmp_path / "shared.sqlite3", "broker-mock")
    book.initialize({"a": 1000000, "b": 1000000}, 3000000, (),
                    observed_at=time.time(), trading_enabled=True)
    book.enable_shared_strategy("a", [CODE], {}, [], "test empty activation")
    book.enable_shared_strategy("b", [CODE], {}, [], "test empty activation")
    return book


def reserve(book, sid, identity, side="BUY", qty=100, cap=400, *, day=DAY):
    return book.reserve(sid, identity, CODE, side, qty, cap, 500,
                        intent_id=identity, trade_day=day)


def finish(book, identity, qty, gross, *, requested=None, fee=500, day=DAY):
    requested = requested or qty
    assert book.claim_dispatch(identity)
    book.bind_child(identity, day, "SH", identity, requested)
    if qty:
        assert book.fill(day, "SH", identity, "trade-"+identity, qty, gross)
    book.observe_child(day, "SH", identity, 56 if qty == requested else 53, qty)
    book.mark_send_complete(identity, full_child_set_verified=True)
    book.settle(identity, fee if qty else 0)


def reconcile(book, qty, available=None):
    book.reconcile_positions([{"stock_code":CODE,"volume":qty,
                               "can_use_volume":qty if available is None else available}])


def position(book, sid):
    return book.view(sid)["positions"][0]


@pytest.mark.parametrize("problem", [None, "frozen", "order", "trade", "changed-ledger", "same-day"])
def test_expire_shared_sale_after_simulation_rollover(ledger, problem):
    old_day, today = "20261123", "20261124"
    reserve(ledger, "a", "a-buy", qty=400, day=old_day)
    finish(ledger, "a-buy", 400, 120000, day=old_day)
    reconcile(ledger, 400)
    reserve(ledger, "b", "b-buy", qty=600, day=old_day)
    finish(ledger, "b-buy", 600, 180000, day=old_day)
    reconcile(ledger, 1000)
    reserve(ledger, "a", "stale", "SELL", 100, day=old_day)
    assert ledger.claim_dispatch("stale")
    ledger.bind_child("stale", old_day, "SH", "2698", 100)
    ledger.observe_child(old_day, "SH", "2698", 50, 0, event={
        "order_id": "2698", "stock_code": CODE, "side": "SELL",
        "order_remark": ledger.intent_view("stale")["order_remark"],
        "order_type": 24, "order_volume": 100,
        "order_status": 50, "traded_volume": 0,
        "order_time": int(datetime(2026, 11, 23, 10, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp()),
    })
    ledger.mark_send_complete("stale", full_child_set_verified=True)
    ledger.cancel_requested("a", "stale")
    token = ledger.observation_token()
    if problem == "changed-ledger":
        ledger.set_trading(False)
    args = ("stale", "Simulation counter rollover audited in offline test",
            [{"stock_code": CODE, "account_id": "broker-mock", "volume": 1000,
              "can_use_volume": 900 if problem == "frozen" else 1000}],
            old_day if problem == "same-day" else today)
    kwargs = dict(expected_token=token,
                  broker_orders=[{"stock_code": CODE}] if problem == "order" else [],
                  broker_trades=[{"stock_code": CODE}] if problem == "trade" else [])
    cash_before = [ledger.view(sid)["accounting_cash"] for sid in ("a", "b")]
    if problem:
        with pytest.raises(AccountBlocked):
            ledger.expire_past_day_order(*args, **kwargs)
        assert ledger.intent_view("stale")["state"] == "CANCEL_PENDING"
    else:
        ledger.expire_past_day_order(*args, **kwargs)
        assert ledger.intent_view("stale")["state"] == "DONE"
        assert ledger.intent_view("stale")["filled"] == 0
        assert position(ledger, "a")["account_sellable"] == 1000
        archived = ledger.accepted_events("a", old_day)
        assert len(archived["orders"]) == 1
        assert archived["orders"][0]["order_status"] == 50
        assert archived["orders"][0]["locally_expired"] is True
        assert not archived["trades"]
        with ledger.read_only() as db:
            assert db.execute("SELECT COUNT(*) FROM transfers WHERE transfer_id='expire:stale'").fetchone()[0] == 1
    assert [position(ledger, sid)["quantity"] for sid in ("a", "b")] == [400, 600]
    assert [ledger.view(sid)["accounting_cash"] for sid in ("a", "b")] == cash_before


def test_independent_cost_cash_and_partial_sale(ledger):
    reserve(ledger,"a","a1",qty=1000)
    finish(ledger,"a1",1000,300000)
    reconcile(ledger,1000)
    reserve(ledger,"b","b1",qty=2000)
    finish(ledger,"b1",2000,640000)
    reconcile(ledger,3000)
    reserve(ledger,"a","a2","SELL",400)
    finish(ledger,"a2",400,132000)
    reconcile(ledger,2600)
    assert Decimal(position(ledger,"a")["cost_amount"]) == Decimal("1800.00")
    assert Decimal(position(ledger,"b")["cost_amount"]) == Decimal("6400.00")
    assert Decimal(ledger.view("a")["accounting_cash"]) == Decimal("8310.00")
    assert Decimal(ledger.view("b")["accounting_cash"]) == Decimal("3595.00")
    with ledger.read_only() as db:
        assert db.execute("SELECT cost_removed_cents FROM fills WHERE intent_id='a2'").fetchone()[0] == 120000
    assert not ledger.fill(DAY,"SH","a2","trade-a2",400,132000)
    assert position(ledger,"a")["quantity"] == 600


def test_shared_allowance_can_be_used_by_todays_buyer(ledger):
    for sid in ("a","b"):
        reserve(ledger,sid,sid,qty=1000)
        finish(ledger,sid,1000,300000)
        reconcile(ledger,1000 if sid=="a" else 2000,1000)
    assert position(ledger,"a")["sellable"] == position(ledger,"b")["sellable"] == 1000
    reserve(ledger,"b","sale","SELL",1000)
    finish(ledger,"sale",1000,310000)
    reconcile(ledger,1000,0)
    assert position(ledger,"a")["quantity"] == 1000
    assert Decimal(position(ledger,"a")["cost_amount"]) == Decimal("3000.00")
    assert position(ledger,"a")["sellable"] == 0
    with pytest.raises(AccountBlocked,match="SHARED_SELLABLE_INSUFFICIENT"):
        reserve(ledger,"a","cannot-sell","SELL",100)


def test_same_symbol_concurrency_has_one_reservation(ledger):
    def attempt(sid):
        try:
            reserve(ledger,sid,"race-"+sid)
            return True
        except AccountBlocked as exc:
            assert "SHARED_SYMBOL_BUSY" in str(exc)
            return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(attempt,("a","b"))) == 1
    assert position(ledger,"b")["symbol_busy"]
    assert SharedAccountLedger(ledger.path,ledger.broker_account).view("a")["positions"][0]["symbol_busy"]


def test_cannot_sell_other_strategys_quantity(ledger):
    reserve(ledger,"b","b",qty=1000);finish(ledger,"b",1000,300000);reconcile(ledger,1000)
    with pytest.raises(AccountBlocked,match="owned shares"):
        reserve(ledger,"a","oversell","SELL",100)


def test_sell_cancel_release_happens_once(ledger):
    reserve(ledger,"a","buy",qty=1000);finish(ledger,"buy",1000,300000);reconcile(ledger,1000)
    reserve(ledger,"a","sell","SELL",1000)
    ledger.claim_dispatch("sell");ledger.bind_child("sell",DAY,"SH","sell",1000)
    ledger.fill(DAY,"SH","sell","part",400,132000)
    ledger.observe_child(DAY,"SH","sell",53,400)
    ledger.mark_send_complete("sell",full_child_set_verified=True)
    reconcile(ledger,600,600)  # terminal facts alone must not overwrite reservation yet
    assert position(ledger,"a")["account_sellable"] == 0
    assert ledger.close_sell_execution("sell")
    assert not ledger.close_sell_execution("sell")
    assert position(ledger,"a")["account_sellable"] == 600
    ledger.settle("sell",500);ledger.settle("sell",500)
    assert position(ledger,"a")["account_sellable"] == 600


class Counter(FakeBroker):
    def submit_order(self,request):
        self.calls.append(request)
        oid=str(len(self.calls))
        self.orders.append(dict(order_id=oid,stock_code=request.stock_code,
                                order_remark=request.order_remark,side="BUY" if request.direction.value==23 else "SELL",
                                order_type=request.direction.value,order_volume=request.volume,
                                traded_volume=0,order_status=50,order_time=int(time.time())))
        return oid

    def complete(self,price=3,fee=0):
        row=self.orders[-1]
        row.update(traded_volume=row["order_volume"],order_status=56)
        self.trades.append(dict(order_id=row["order_id"],stock_code=row["stock_code"],
                                side=row["side"],order_type=row["order_type"],order_remark=row["order_remark"],
                                traded_volume=row["order_volume"],traded_price=price,
                                traded_amount=row["order_volume"]*price,commission=fee,
                                traded_id="t"+row["order_id"],traded_time=int(time.time())))


def test_coordinator_unknown_fee_frees_symbol_not_fee_budget(ledger):
    broker=Counter()
    sender=SharedOrderCoordinator(ledger,broker=broker,require_market_session=False,fee_rule=False)
    first=sender.submit("a",StrategyOrder("a",CODE,100,23,"4","5"))
    broker.complete(fee=0)
    result=sender.refresh("a",first["intent_id"])
    assert result["state"] == "DONE" and not result["fees_confirmed"]
    assert Decimal(ledger.view("a")["reserved_buy_fees"]) > 0
    second=sender.submit("b",StrategyOrder("b",CODE,100,23,"4","5"))
    broker.complete(price=3.2,fee=5)
    sender.refresh("b",second["intent_id"])
    ledger.settle(first["intent_id"],500)
    assert Decimal(ledger.view("a")["accounting_cash"]) == Decimal("9695.00")
    assert Decimal(position(ledger,"b")["cost_amount"]) == Decimal("320.00")
    view=sender.account_snapshot("a")
    assert view["positions"][0]["broker_quantity"] == 200
    assert view["positions"][0]["quantity"] == 100
    assert view["market_value"] == "400.00"


def test_shared_zero_row_is_not_released_as_manual_holding(ledger):
    reserve(ledger,"b","b",qty=100);finish(ledger,"b",100,30000);reconcile(ledger,100)
    assert not ledger.view("a")["blocked"]
    assert position(ledger,"a")["quantity"] == 0
    with ledger.read_only() as db:
        assert db.execute("SELECT position_mode,owner FROM instruments WHERE security=?",(CODE,)).fetchone()[:] == ("shared",None)


def test_register_mode_conflict_and_unowned_adoption(ledger):
    ledger.add_strategy("stock","STOCK",10000,"test stock",position_mode="exclusive")
    with pytest.raises(AccountBlocked,match="POSITION_MODE_CONFLICT"):
        ledger.reserve("stock","wrong",CODE,"BUY",100,400,500,intent_id="wrong",trade_day=DAY)
    with pytest.raises(AccountBlocked):
        ledger.adopt_holding(CODE,"a",100,100,100,"no hand holdings")


def test_legacy_ownership_tools_cannot_attach_exclusive_shares_to_new_shared_strategy(ledger):
    ledger.add_strategy("legacy", "ETF", 10000, "exclusive fixture", position_mode="exclusive")
    ledger.add_strategy("new_etf", "ETF", 10000, "shared default")
    assert ledger.view("new_etf")["position_mode"] == "shared"
    empty, unowned = "510900.SH", "511010.SH"
    ledger.register_security(empty, "ETF", "legacy")
    with pytest.raises(AccountBlocked, match="POSITION_MODE_CONFLICT"):
        ledger.register_security("510500.SH", "ETF", "new_etf")
    with pytest.raises(AccountBlocked, match="POSITION_MODE_CONFLICT"):
        ledger.adopt_holding(unowned, "new_etf", 100, 100, 100, "old manual entry point")
    with pytest.raises(AccountBlocked, match="POSITION_MODE_CONFLICT"):
        ledger.reassign_security(empty, "new_etf", "old ownership entry point")
    assert not ledger.view("new_etf")["positions"]
    with ledger.read_only() as db:
        assert [tuple(r) for r in db.execute("SELECT security,owner FROM instruments WHERE security IN (?,?,?)",
                                             (empty, unowned, "510500.SH"))] == [(empty, "legacy")]
        assert not db.execute("SELECT 1 FROM transfers WHERE destination='new_etf' AND source!='UNALLOCATED'").fetchone()


def test_activation_cleans_off_list_zero_row_preserves_cash(tmp_path):
    book=SharedAccountLedger(tmp_path/"activate.sqlite3","broker-mock")
    book.initialize({"v12":1000000},2000000,(),observed_at=time.time())
    book.register_security(CODE,"ETF","v12")
    book.register_security("510500.SH","ETF","v12")
    result=book.enable_shared_strategy("v12",[CODE],{},[],"activate selected pool")
    assert result["changed"]
    assert [p["security"] for p in book.view("v12")["positions"]] == [CODE]
    assert Decimal(book.view("v12")["accounting_cash"]) == Decimal("10000.00")
    with book.read_only() as db:
        assert db.execute("SELECT owner,position_mode FROM instruments WHERE security='510500.SH'").fetchone()[:] == ("UNASSIGNED","exclusive")
    assert not book.enable_shared_strategy("v12",[CODE],{},[],"repeat")["changed"]


@pytest.mark.parametrize("native_qty,available,shortage", [(1000,400,True),(1000,None,False),(900,400,False)])
def test_counter_precheck_classifies_shared_shortage_only(ledger,native_qty,available,shortage):
    reserve(ledger,"a","seed",qty=1000)
    finish(ledger,"seed",1000,300000)
    reconcile(ledger,1000)
    class Limited(FakeBroker):
        def get_positions(self):
            return [dict(account_id="broker-mock",stock_code=CODE,volume=native_qty,
                         can_use_volume=available,market_value=native_qty*4)]
    broker=Limited()
    sender=SharedOrderCoordinator(ledger,broker=broker,require_market_session=False)
    with pytest.raises(AdmissionRejected) as refused:
        sender.submit("a",StrategyOrder("limited",CODE,600,24,"4","5"))
    assert ("SHARED_SELLABLE_INSUFFICIENT" in str(refused.value)) == shortage
    assert broker.calls == []
    if shortage:
        assert not ledger.view("a")["blocked"]


def test_retiring_empty_shared_member_keeps_other_holding_and_registration(ledger):
    reserve(ledger,"b","held",qty=100)
    finish(ledger,"held",100,30000)
    reconcile(ledger,100)
    assert ledger.retire_strategy("a","retire empty member") == 1000000
    assert position(ledger,"b")["quantity"] == 100
    assert position(ledger,"b")["cost_amount"] == "300"
    with ledger.read_only() as db:
        assert db.execute("SELECT position_mode,owner FROM instruments WHERE security=?",(CODE,)).fetchone()[:] == ("shared",None)
    with pytest.raises(AccountBlocked,match="retired"):
        reserve(ledger,"a","no-resume")
