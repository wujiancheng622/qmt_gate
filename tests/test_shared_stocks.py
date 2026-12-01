from datetime import datetime, timedelta
from decimal import Decimal
import importlib
import json
from pathlib import Path
import time
from zoneinfo import ZoneInfo

import pytest

from qmt_bridge.app.services.shared_account import AccountBlocked, SharedAccountLedger
from qmt_bridge.app.services.ops_view import strategy_positions
from test_shared_positions import finish


CODE = "601288.SH"
NOW = datetime.now(ZoneInfo("Asia/Shanghai"))
RECORD = NOW.strftime("%Y%m%d")
EX = (NOW + timedelta(days=1)).strftime("%Y%m%d")
LATER = (NOW + timedelta(days=2)).strftime("%Y%m%d")
EVIDENCE = "Synthetic counter entitlement and actual receipt for offline check"


@pytest.fixture
def book(tmp_path):
    ledger = SharedAccountLedger(tmp_path / "stocks.sqlite3", "mock")
    ledger.initialize({"seed": 0}, 10000000, (), observed_at=time.time(), trading_enabled=True)
    ledger.add_strategy("a", "STOCK", 1000000, "test", position_mode="shared")
    ledger.add_strategy("b", "STOCK", 1000000, "test", position_mode="exclusive")
    ledger.add_strategy("policy", "STOCK", 1000000, "test", position_mode="exclusive")
    ledger.add_strategy("etf", "ETF", 1000000, "test", position_mode="exclusive")
    assert ledger.register_shared_security(CODE, 0, "test")
    assert ledger.enable_shared_strategy("b", [CODE], {}, [], "test")["changed"]
    return ledger


def reserve(book, sid, ident, side, qty, day=RECORD):
    return book.reserve(sid, ident, CODE, side, qty, 400, 500,
                        intent_id=ident, trade_day=day)


def fill(book, sid, ident, side, qty, day=RECORD):
    reserve(book, sid, ident, side, qty, day)
    finish(book, ident, qty, 300 * qty, day=day)


def reconcile(book, qty, available):
    book.reconcile_positions([{"stock_code":CODE, "volume":qty, "can_use_volume":available}])


def distribution(book, cash="0.10", bonus="0", gift="0", *, ex_date=EX, record_date=RECORD, **kwargs):
    return book.record_corporate_action(
        CODE, ex_date, record_date, Decimal(cash), Decimal(bonus), Decimal(gift),
        evidence=EVIDENCE, source="QMT_FACTOR", cash_mode="credit", **kwargs)


def test_shared_stock_preserves_public_sellable_and_exclusive_conflict(book):
    with pytest.raises(AccountBlocked, match="POSITION_MODE_CONFLICT"):
        reserve(book, "policy", "claim", "BUY", 100)
    with pytest.raises(AccountBlocked, match="asset class"):
        book.enable_shared_strategy("etf", [CODE], {}, [], "test")
    with pytest.raises(AccountBlocked, match="POSITION_MODE_CONFLICT"):
        reserve(book, "etf", "etf-buy", "BUY", 100)
    fill(book, "a", "a-buy", "BUY", 100)
    reconcile(book, 100, 100)
    fill(book, "b", "b-buy", "BUY", 100, EX)
    reconcile(book, 200, 100)
    fill(book, "b", "b-sell", "SELL", 100, EX)
    reconcile(book, 100, 0)
    assert book.view("a")["positions"][0]["quantity"] == 100
    with pytest.raises(AccountBlocked, match="SHARED_SELLABLE_INSUFFICIENT"):
        reserve(book, "a", "a-sell", "SELL", 100, EX)


def test_cash_and_shares_go_to_record_date_holdings_and_only_once(book):
    fill(book, "a", "a-buy", "BUY", 100)
    fill(book, "b", "b-buy", "BUY", 200)
    reconcile(book, 300, 300)
    fill(book, "a", "a-sell", "SELL", 100, EX)
    reconcile(book, 200, 200)
    event = distribution(book, bonus="0.005")
    result = book.confirm_dividend_paid(event["event_id"], EVIDENCE, actual_cash_cents=3000)
    assert result["state"] == "OPEN"
    assert result["cash_state"] == "CREDITED"
    with book.read_only() as db:
        assert dict(db.execute("SELECT strategy_id,cash_cents FROM corporate_action_allocations")) == {"a":1000,"b":2000}
    with pytest.raises(AccountBlocked, match="corporate action"):
        reserve(book, "b", "too-soon", "SELL", 100, EX)
    reconcile(book, 203, 201)
    reconcile(book, 202, 201)
    reconcile(book, 202, 201)
    assert book.view("a")["positions"][0]["quantity"] == 1
    b = book.view("b")["positions"][0]
    assert b["quantity"] == 201
    assert Decimal(b["cost_amount"]) == 600
    with book.read_only() as db:
        assert tuple(db.execute("SELECT shares_booked,state FROM corporate_actions").fetchone()) == (2,"DONE")


def test_fifo_tax_follows_selling_strategy_and_is_booked_once(book):
    fill(book, "a", "owner-of-old-lot", "BUY", 100)
    reconcile(book, 100, 100)
    event = distribution(book, cash="1")
    book.confirm_dividend_paid(event["event_id"], EVIDENCE, actual_cash_cents=10000)
    fill(book, "b", "later-buy", "BUY", 100, EX)
    reconcile(book, 200, 100)
    fill(book, "b", "sell", "SELL", 100, LATER)
    assert not book.settle("sell", 500)
    with book.read_only() as db:
        assert list(map(tuple,db.execute("SELECT source,destination,amount_cents FROM transfers WHERE transfer_id LIKE 'shared-tax:%'"))) == [
            ("b","DIVIDEND_TAX",2000)]


def test_shared_seed_keeps_acquisition_age_and_does_not_acquire_prior_entitlement(book):
    acquired = (NOW - timedelta(days=400)).strftime("%Y%m%d")
    previous_record = (NOW - timedelta(days=1)).strftime("%Y%m%d")
    request = {"quantity": 100, "source": "statement", "trade_day": acquired,
               "cost_cents": 30000, "statement_ref": "fixture"}
    receipt = {"receipt_id": "fixture", "stock_code": CODE, **request}
    book.shared_build_seed("a", CODE, request, receipt=receipt, expected_token=book.observation_token(),
                           broker_positions=[{"stock_code": CODE, "account_id": "mock", "volume": 100,
                                              "can_use_volume": 100}])
    assert distribution(book, cash="1", ex_date=RECORD, record_date=previous_record) is None
    current = distribution(book, cash="1")
    assert current["entitled_qty"] == 100
    book.confirm_dividend_paid(current["event_id"], EVIDENCE, actual_cash_cents=10000)
    fill(book, "a", "sell-seed", "SELL", 100, LATER)
    with book.read_only() as db:
        assert db.execute("SELECT COUNT(*) FROM transfers WHERE source='DIVIDEND' AND destination='a'").fetchone()[0] == 1
        assert not db.execute("SELECT 1 FROM transfers WHERE transfer_id GLOB 'shared-tax:*'").fetchone()


def test_special_rights_stay_pending_without_guessing_share_ownership(book):
    fill(book, "a", "buy", "BUY", 100)
    reconcile(book, 100, 100)
    event = distribution(book, allot=Decimal("0.1"))
    assert event["state"] == "MANUAL"
    with pytest.raises(AccountBlocked, match="corporate action"):
        reserve(book, "a", "sell", "SELL", 100, EX)
    with pytest.raises(AccountBlocked, match="corporate action"):
        book.shared_build_state("a", CODE, [{"stock_code": CODE, "account_id": "mock",
                                            "volume": 100, "can_use_volume": 100}],
                                book.observation_token())
    assert book.view("a")["positions"][0]["sellable"] == 0
    with book.read_only() as db:
        row, = strategy_positions(db, "a")
        assert row["blocked"] and row["sellable"] == 0 and row["account_sellable"] == 100


@pytest.mark.parametrize("rights,broker_qty,blocked", [("0.1", 110, False), ("0.1", 90, True), ("0", 110, True)])
def test_only_a_share_surplus_with_known_unresolved_rights_is_isolated(book, rights, broker_qty, blocked):
    fill(book, "a", "buy", "BUY", 100)
    reconcile(book, 100, 100)
    # Create a manual event even in the cash-only case. Its expected economic
    # effect cannot account for any change to the number of shares.
    with book._transaction() as db:
        db.execute("UPDATE strategies SET shared_since_day=? WHERE strategy_id='a'", (EX,))
    assert distribution(book, allot=Decimal(rights))["state"] == "MANUAL"
    if blocked:
        with pytest.raises(AccountBlocked, match="owned shares differ"):
            reconcile(book, broker_qty, broker_qty)
    else:
        reconcile(book, broker_qty, broker_qty)
        other = "600036.SH"
        assert book.register_shared_security(other, 0, "unrelated stock")
        assert book.reserve("b", "other", other, "BUY", 100, 400, 500, intent_id="other", trade_day=EX)
    view = book.view("a")
    assert view["blocked"] is blocked
    assert view["positions"][0]["blocked"] and view["positions"][0]["quantity"] == 100
    assert view["positions"][0]["sellable"] == 0


def test_confirm_zero_share_rounding_without_closing_cash_receivable(book):
    fill(book, "a", "buy", "BUY", 100)
    reconcile(book, 100, 100)
    event = distribution(book, gift="0.001")
    positions = [{"account_id":"mock","stock_code":CODE,"volume":100,"can_use_volume":100}]
    result = book.book_corporate_shares(event["event_id"],0,EVIDENCE,positions)
    assert (result["shares_booked"],result["state"],result["cash_state"]) == (0,"OPEN","RECEIVABLE")
    result = book.confirm_dividend_paid(event["event_id"],EVIDENCE,actual_cash_cents=1000)
    assert result["state"] == "DONE"



def net_tax(book, strategy):
    with book.read_only() as db:
        return db.execute(
            "SELECT COALESCE(SUM(CASE WHEN source=? THEN amount_cents WHEN destination=? THEN -amount_cents END),0) "
            "FROM transfers WHERE transfer_id LIKE 'shared-tax:%'", (strategy,strategy)).fetchone()[0]


@pytest.mark.parametrize("buy_first", [False, True])
def test_shared_dividend_tax_tracks_day_net_and_releases_an_intraday_estimate(book, buy_first):
    fill(book, "a", "a-held", "BUY", 100)
    reconcile(book, 100, 100)
    distribution(book, cash="1")

    if buy_first:
        fill(book, "b", "b-replacement", "BUY", 100, EX)
        reconcile(book, 200, 100)
    fill(book, "a", "a-sell", "SELL", 100, EX)
    if not buy_first:
        assert net_tax(book, "a") == 2000
        reconcile(book, 0, 0)
        fill(book, "b", "b-replacement", "BUY", 100, EX)
    assert net_tax(book, "a") == net_tax(book, "b") == 0
    # The account still holds the original FIFO lot for tax purposes.
    reconcile(book, 100, 100)
    fill(book, "b", "b-sell", "SELL", 100, LATER)
    assert net_tax(book, "a") == 0
    assert net_tax(book, "b") == 2000


def test_shared_dividend_tax_allocates_actual_receipt_once_to_sellers_only(book,tmp_path,monkeypatch):
    acquired, record, settled = [(NOW-timedelta(days=i)).strftime("%Y%m%d") for i in (3,2,1)]
    with book._transaction() as db:
        db.execute("UPDATE strategies SET shared_since_day=? WHERE position_mode='shared'", (acquired,))
        db.execute("UPDATE ca_meta SET value=? WHERE key='start_day'", (acquired,))
    fill(book, "a", "a-old", "BUY", 100, acquired)
    fill(book, "b", "b-old", "BUY", 200, acquired)
    reconcile(book, 300, 300)
    distribution(book, cash="1", ex_date=settled, record_date=record)
    fill(book, "a", "a-sell", "SELL", 100, settled)
    fill(book, "b", "b-sell", "SELL", 200, settled)
    fill(book, "b", "b-buy", "BUY", 100, settled)
    assert [net_tax(book,sid) for sid in ("a","b")] == [1333,2667]
    receipt = {"source_id":"statement-42","account_id":"mock","security":CODE,"trade_day":settled,
               "net_sold_shares":200,"tax_cents":3901}
    with pytest.raises(AccountBlocked,match="does not match"):
        book.confirm_shared_stock_tax({**receipt,"net_sold_shares":300},EVIDENCE)
    event_id = f"{CODE}:{settled}"
    book.confirm_dividend_paid(event_id,EVIDENCE,actual_cash_cents=30000)
    with pytest.raises(AccountBlocked,match="unconfirmed shared dividend tax"):
        book.retire_strategy("a","cannot clear an unsettled liability")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    ca_cli = importlib.import_module("ca_tool")
    receipt_file = tmp_path/"verified-receipt.json"
    receipt_file.write_text(json.dumps(receipt),encoding="utf-8")
    monkeypatch.setattr("sys.argv",["ca_tool.py","tax","--receipt",str(receipt_file),"--ledger",
                                   str(book.path),"--evidence",EVIDENCE])
    ca_cli.main()
    assert [net_tax(book,sid) for sid in ("a","b")] == [1333,2667]
    assert book.confirm_shared_stock_tax(receipt,EVIDENCE)
    assert not book.confirm_shared_stock_tax(receipt,EVIDENCE)
    assert [net_tax(book,sid) for sid in ("a","b")] == [1300,2601]
    assert book.retire_strategy("a","remove the settled empty strategy") > 0
    with pytest.raises(AccountBlocked,match="conflicts"):
        book.confirm_shared_stock_tax({**receipt,"tax_cents":4000},EVIDENCE)
    assert [net_tax(book,sid) for sid in ("a","b")] == [1300,2601]


def test_shared_registration_is_atomic_and_requires_matching_broker_evidence(book):
    codes = ["000001.SZ","600036.SH"]
    row = {"account_id":"mock","stock_code":"600036.SH","volume":100,"can_use_volume":100}
    before = book.observation_token()
    with pytest.raises(AccountBlocked, match="existing holding"):
        book.register_shared_securities(codes,[row],"batch test",expected_token=before)
    with pytest.raises(AccountBlocked, match="identity mismatch"):
        book.register_shared_securities(codes,[{**row,"account_id":"different"}],"batch test",expected_token=before)
    assert book.observation_token() == before
    assert book.register_shared_securities(codes,[],"batch test",expected_token=before) == dict.fromkeys(codes,True)
    with pytest.raises(AccountBlocked, match="retry query"):
        book.register_shared_securities(codes,[],"stale observation",expected_token=before)
    assert book.register_shared_securities(codes,[],"alias",expected_token=book.observation_token()) == dict.fromkeys(codes,False)
    with pytest.raises(AccountBlocked, match="explicitly register"):
        book.enable_shared_strategy("a",["600000.SH"],{},[],"do not silently omit registration")


def test_cannot_register_stock_with_already_executed_exclusive_trade_that_day(book):
    security = "600036.SH"
    book.register_security(security,"STOCK","policy")
    book.reserve("policy","prior-buy",security,"BUY",100,400,500,intent_id="prior",trade_day=RECORD,broker_held=0)
    finish(book,"prior",100,30000,day=RECORD)
    row = {"account_id":"mock","stock_code":security,"volume":100,"can_use_volume":0}
    baseline = {security:{"quantity":100,"cost_cents":30000,"source":"verified test fills"}}
    with pytest.raises(AccountBlocked,match="exclusive mode today"):
        book.enable_shared_strategy("policy",[security],baseline,[row],"no mixed same-day tax")
    assert book.view("policy")["position_mode"] == "exclusive"


def test_record_day_pending_order_rescans_after_verified_completion(book):
    intent = "pending-on-record-date"
    reserve(book, "a", intent, "BUY", 100)
    assert book.claim_dispatch(intent)
    event = distribution(book)
    assert event["state"] == "MANUAL"
    assert book.pending_shared_stock_entitlement(CODE)
    book.bind_child(intent, RECORD, "SH", intent, 100)
    assert book.fill(RECORD, "SH", intent, "record-day-fill", 100, 30000)
    book.observe_child(RECORD, "SH", intent, 56, 100)
    book.mark_send_complete(intent, full_child_set_verified=True)
    book.settle(intent, 500)
    reopened = distribution(book)
    assert reopened["event_id"] == event["event_id"]
    assert (reopened["state"],reopened["entitled_qty"],reopened["cash_cents"]) == ("OPEN",100,1000)
    assert not book.pending_shared_stock_entitlement(CODE)


def test_cash_non_payment_and_bad_native_evidence_do_not_clear_stock_share_entitlement(book):
    fill(book,"a","opening","BUY",100)
    reconcile(book,100,100)
    event = distribution(book,bonus="0.10")
    event_id = event["event_id"]
    closed_cash = book.close_corporate_action(event_id,EVIDENCE,cash_not_paid=True)
    assert (closed_cash["state"],closed_cash["cash_state"],closed_cash["shares_booked"]) == ("OPEN","NOT_PAID",None)
    with pytest.raises(AccountBlocked,match="verify booked or zero shares"):
        book.close_corporate_action(event_id,EVIDENCE)
    with pytest.raises(AccountBlocked,match="identity mismatch"):
        book.book_corporate_shares(event_id,10,EVIDENCE,
                                   [{"account_id":"foreign","stock_code":CODE,"volume":110,"can_use_volume":100}])
    reconcile(book,110,100)
    assert book.corporate_action_list()[0]["state"] == "DONE"
    assert book.view("a")["positions"][0]["quantity"] == 110
