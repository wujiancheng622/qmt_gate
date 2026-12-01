"""Corporate actions on the shared ledger: dividends, bonus shares, dividend tax (no QMT, synthetic broker)."""

from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
import sqlite3
import tempfile
import time
from zoneinfo import ZoneInfo

import pytest

from qmt_bridge.app.services import corporate_actions as ca
from qmt_bridge.app.services.shared_account import AccountBlocked, OpeningHolding, SharedAccountLedger
from qmt_bridge.app.services.shared_execution import SharedOrderCoordinator, StrategyOrder

from test_shared_execution_offline import FakeBroker, _broker_order, _broker_trade

TODAY = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
YESTERDAY = (datetime.now(ZoneInfo("Asia/Shanghai")) - timedelta(days=1)).strftime("%Y%m%d")
EVIDENCE = "QMT get_divid_factors sample for an offline test"
D = Decimal


class CABroker(FakeBroker):
    """FakeBroker plus QMT ex-rights factors, a trading calendar and shares the counter added by itself."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.factors = {}
        self.extra = {}

    def get_positions(self):
        rows = super().get_positions()
        for row in rows:
            row["volume"] += self.extra.get(row["stock_code"], 0)
            row["can_use_volume"] = row["volume"]
            row["market_value"] = row["volume"] * 4
        return rows

    def get_divid_factors(self, code):
        rows = self.factors.get(code, [])
        return {"columns": ["time", "interest", "stockBonus", "stockGift", "allotNum", "allotPrice", "gugai", "dr"],
                "index": [r[0] for r in rows], "rows": [[0, *r[1:], 0, 0, 1.0] for r in rows], "count": len(rows)}

    def get_trading_calendar(self, market, start, end):
        days, d = [], datetime.strptime(start, "%Y%m%d")
        while d.strftime("%Y%m%d") <= end:
            days.append(d.strftime("%Y%m%d"))
            d += timedelta(days=1)
        return days


@contextmanager
def _db(ledger):
    """Direct test access to the temporary ledger; always closed so Windows can delete the folder."""
    db = sqlite3.connect(ledger.path)
    try:
        yield db
        db.commit()
    finally:
        db.close()


@pytest.fixture()
def setup():
    with tempfile.TemporaryDirectory() as folder:
        ledger = SharedAccountLedger(Path(folder) / "shared.sqlite", "broker-mock")
        ledger.initialize({"policy": 50_000_000, "etf_probe": 50_000_000}, 912_609_820,
                          (OpeningHolding("600036.SH", "policy", 1000, 1000),
                           OpeningHolding("513300.SH", "UNASSIGNED", 500, 500, "ETF")),
                          observed_at=time.time())
        ledger.register_security("510300.SH", "ETF", "etf_probe")
        ledger.set_trading(True)
        with _db(ledger) as db:     # the historical dates used below count as handled
            db.execute("UPDATE ca_meta SET value='20000101' WHERE key='start_day'")

        def make(mode="credit"):
            broker = CABroker()
            return ledger, broker, SharedOrderCoordinator(ledger, broker=broker, require_market_session=False,
                                                          ca_cash_mode=mode)
        yield make


def record(ledger, security="600036.SH", cash="0", bonus="0", gift="0", mode="credit", **kw):
    return ledger.record_corporate_action(security, TODAY, YESTERDAY, D(cash), D(bonus), D(gift),
                                          source=kw.pop("source", "QMT_FACTOR"), evidence=EVIDENCE,
                                          cash_mode=mode, **kw)


def cash(ledger, strategy="policy"):
    return D(ledger.view(strategy)["accounting_cash"])


def sell_today(ledger, broker, coordinator, qty=100):
    intent = coordinator.submit("policy", StrategyOrder("sell-" + str(qty), "600036.SH", qty, 24, "41.00", "30"))["intent_id"]
    _broker_order(broker, side="SELL", security="600036.SH", status=56, filled=qty, volume=qty)
    _broker_trade(broker, price=41, side="SELL", security="600036.SH", quantity=qty, fee=5)
    coordinator.refresh("policy", intent)
    return intent


def test_per_share_rounding_removes_binary_float_tails():
    assert ca.per_share(1.012999) == D("1.013")
    assert ca.per_share(0.1511) == D("0.1511")
    assert ca.cash_cents(1200, D("0.1511")) == 18132
    assert ca.share_range(D("30.4")) == (30, 31) and ca.share_range(D("300")) == (300, 300)


def test_stock_dividend_credited_on_record_date_holding_once(setup):
    ledger, broker, coordinator = setup()
    sell_today(ledger, broker, coordinator, 100)          # sold after the record date: still entitled
    before = cash(ledger)
    event = record(ledger, cash="1.013")
    assert event["entitled_qty"] == 1000 and event["cash_cents"] == 101300 and event["cash_state"] == "CREDITED"
    assert event["state"] == "DONE"
    assert cash(ledger) == before + D("1013")
    assert record(ledger, cash="1.013") is None           # a rescan never credits twice
    assert cash(ledger) == before + D("1013")
    with _db(ledger) as db:
        assert db.execute("SELECT source,amount_cents FROM transfers WHERE transfer_id=?",
                      ("ca-cash:600036.SH:" + TODAY,)).fetchone() == ("DIVIDEND", 101300)


def test_receivable_mode_waits_for_confirmation(setup):
    ledger, broker, coordinator = setup("receivable")
    before = cash(ledger)
    event = record(ledger, cash="0.5", mode="receivable")
    assert event["cash_state"] == "RECEIVABLE" and event["state"] == "OPEN"
    view = ledger.view("policy")
    assert D(view["accounting_cash"]) == before and view["dividend_receivable"] == "500"
    assert view["corporate_actions"][0]["event_id"] == event["event_id"]
    done = ledger.confirm_dividend_paid(event["event_id"], "broker cash rose by 500.00 on the ex-date, owner agreed")
    assert done["cash_state"] == "CREDITED" and done["state"] == "DONE"
    assert cash(ledger) == before + 500
    with pytest.raises(AccountBlocked):
        ledger.confirm_dividend_paid(event["event_id"], "broker cash rose by 500.00 on the ex-date, owner agreed")


def test_etf_dividend_is_always_receivable_and_unassigned_is_only_recorded(setup):
    ledger, broker, coordinator = setup()
    with _db(ledger) as db:
        db.execute("UPDATE strategy_positions SET quantity=1000 WHERE security='510300.SH'")
    etf = record(ledger, "510300.SH", cash="0.123")
    assert etf["cash_state"] == "RECEIVABLE" and etf["cash_cents"] == 12300
    unassigned = record(ledger, "513300.SH", cash="0.1")
    assert unassigned["cash_state"] == "NOT_OWNED" and unassigned["state"] == "DONE"
    assert record(ledger, "000001.SZ", cash="0.1") is None       # not a registered security


def test_events_before_the_start_day_or_without_holding_are_not_recorded(setup):
    ledger, broker, coordinator = setup()
    with _db(ledger) as db:
        db.execute("UPDATE ca_meta SET value=? WHERE key='start_day'", (TODAY,))
    old = (datetime.strptime(TODAY, "%Y%m%d") - timedelta(days=3)).strftime("%Y%m%d")
    prior = (datetime.strptime(TODAY, "%Y%m%d") - timedelta(days=4)).strftime("%Y%m%d")
    assert ledger.record_corporate_action("600036.SH", old, prior, D("1"), D(0), D(0), source="QMT_FACTOR",
                                          evidence=EVIDENCE, cash_mode="credit") is None
    assert cash(ledger) == D("500000")
    manual = ledger.record_corporate_action("600036.SH", old, prior, D("1"), D(0), D(0), source="MANUAL",
                                            evidence="paid during the ledger's lifetime, broker statement", cash_mode="credit")
    assert manual["cash_state"] == "CREDITED"
    ledger.register_security("601888.SH", "STOCK", "policy")
    assert record(ledger, "601888.SH", cash="1") is None


def test_bonus_shares_booked_when_broker_surplus_fits(setup):
    ledger, broker, coordinator = setup()
    event = record(ledger, bonus="0.2", gift="0.1")
    assert event["shares_expected"] == "300.0" and event["state"] == "OPEN"
    coordinator.account_snapshot("policy")                 # before the shares arrive: nothing to do, no lock
    assert ledger.view("policy")["positions"][0]["quantity"] == 1000
    broker.extra["600036.SH"] = 300
    snap = coordinator.account_snapshot("policy")
    assert {k: snap["positions"][0][k] for k in ("security", "quantity", "sellable", "blocked")} == {"security": "600036.SH", "quantity": 1300, "sellable": 1300, "blocked": False}
    assert snap["blocked"] is False
    assert ledger.corporate_action_list()[0]["shares_booked"] == 300


def test_odd_lot_rounding_accepts_one_share_either_side(setup):
    ledger, broker, coordinator = setup()
    record(ledger, bonus="0.0305")                          # 30.5 expected
    broker.extra["600036.SH"] = 31
    coordinator.account_snapshot("policy")
    assert ledger.view("policy")["positions"][0]["quantity"] == 1031


def test_bonus_shares_that_do_not_fit_lock_only_that_security(setup):
    ledger, broker, coordinator = setup()
    record(ledger, bonus="0.2")
    broker.extra["600036.SH"] = 500
    snap = coordinator.account_snapshot("policy")
    assert snap["blocked"] is False                        # the ledger as a whole keeps trading
    assert snap["positions"][0]["blocked"] is True and snap["positions"][0]["quantity"] == 1000
    assert snap["market_value"] == "4000.00"               # ledger shares at the broker's per-share mark
    assert "对不上" in ledger.corporate_action_list()[0]["note"]
    assert ledger.view("etf_probe")["blocked"] is False
    with pytest.raises(AccountBlocked):
        ledger.book_corporate_shares("600036.SH:" + TODAY, 200, "announcement says 2 per 10, broker shows 500", broker.get_positions())
    booked = ledger.book_corporate_shares("600036.SH:" + TODAY, 500, "broker statement shows 500 bonus shares credited",
                                          broker.get_positions())
    assert booked["shares_booked"] == 500 and booked["state"] == "DONE"
    assert {k: ledger.view("policy")["positions"][0][k] for k in ("security", "quantity", "sellable", "blocked")} == {"security": "600036.SH", "quantity": 1500, "sellable": 1000, "blocked": False}


def test_unexplained_surplus_still_blocks_the_whole_ledger(setup):
    ledger, broker, coordinator = setup()
    broker.extra["600036.SH"] = 300
    with pytest.raises(AccountBlocked):
        coordinator.account_snapshot("policy")
    assert ledger.view("etf_probe")["blocked"] is True


def test_scan_records_factor_events_and_books_late_arriving_shares(setup):
    ledger, broker, coordinator = setup()
    coordinator.account_snapshot("policy")                 # today's scan: no factors yet
    assert ledger.corporate_action_list() == []
    broker.factors["600036.SH"] = [(TODAY, 0.5, 0.2, 0.0, 0.0)]
    broker.extra["600036.SH"] = 200                        # shares arrive before any daily rescan
    snap = coordinator.account_snapshot("policy")          # mismatch forces a scan of this security
    assert snap["positions"][0]["quantity"] == 1200 and snap["blocked"] is False
    event = ledger.corporate_action_list()[0]
    assert event["source"] == "QMT_FACTOR" and event["cash_cents"] == 50000 and event["record_date"] == YESTERDAY
    assert "除权日" in event["evidence"]


def test_cases_automation_must_not_settle_become_manual(setup):
    ledger, broker, coordinator = setup()
    rights = record(ledger, cash="0.1", allot=D("0.3"))
    assert rights["state"] == "MANUAL" and "配股" in rights["note"]
    assert cash(ledger) == D("500000")                     # nothing credited
    fixed = ledger.record_corporate_action("600036.SH", TODAY, YESTERDAY, D("0.1"), D(0), D(0), source="MANUAL",
                                           evidence="rights issue not taken up; dividend per announcement",
                                           cash_mode="credit", entitled_qty=1000)
    assert fixed["state"] == "DONE" and fixed["cash_state"] == "CREDITED" and cash(ledger) == D("500100")
    # Unsettled order from the record date: the record-date holding is not known.
    ledger.register_security("601888.SH", "STOCK", "policy")
    coordinator.submit("policy", StrategyOrder("b1", "601888.SH", 100, 23, "40.00", "10"))
    pending = ledger.record_corporate_action("601888.SH", (datetime.now() + timedelta(days=1)).strftime("%Y%m%d"),
                                             TODAY, D("1"), D(0), D(0), source="QMT_FACTOR", evidence=EVIDENCE,
                                             cash_mode="credit")
    assert pending["state"] == "MANUAL" and "没结清" in pending["note"]


def test_close_and_reverse(setup):
    ledger, broker, coordinator = setup()
    event = record(ledger, cash="0.2")
    reversed_ = ledger.reverse_corporate_action(event["event_id"], "wrong factor, announcement says 0.02",
                                                broker.get_positions())
    assert reversed_["state"] == "REVERSED" and cash(ledger) == D("500000")
    ledger.register_security("601888.SH", "STOCK", "policy")
    with _db(ledger) as db:
        db.execute("UPDATE strategy_positions SET quantity=100 WHERE security='601888.SH'")
        db.execute("UPDATE instruments SET sellable=100 WHERE security='601888.SH'")
    owed = ledger.record_corporate_action("601888.SH", TODAY, YESTERDAY, D("1"), D(0), D(0), source="QMT_FACTOR",
                                          evidence=EVIDENCE, cash_mode="receivable")
    with pytest.raises(AccountBlocked):
        ledger.close_corporate_action(owed["event_id"], "counter never paid this dividend at all")
    closed = ledger.close_corporate_action(owed["event_id"], "counter never paid this dividend at all", cash_not_paid=True)
    assert closed["cash_state"] == "NOT_PAID" and closed["state"] == "DONE"


@pytest.mark.parametrize("bought,sold,rate", [
    ("20261001", "20261020", "0.20"), ("20260115", "20260215", "0.20"), ("20260115", "20260216", "0.10"),
    ("20260101", "20260801", "0.10"), ("20250101", "20261020", "0"), ("20250101", "20260101", "0.10"), ("20250101", "20260102", "0"),
    ("20260131", "20260228", "0.20"), ("20260131", "20260301", "0.10"),
    ("20240229", "20250228", "0.10"), ("20240229", "20250301", "0"),
])
def test_tax_rate_by_holding_period(bought, sold, rate):
    assert ca.tax_rate(bought, sold) == D(rate)


def _fill(db, intent_id, side, day, qty, security="600036.SH", strategy="policy"):
    db.execute("INSERT INTO intents(intent_id,strategy_id,request_id,request_body,security,side,quantity,"
               "price_cap_cents,fee_cap_cents,remaining_reserve,filled,state,day,created_at,order_remark) "
               "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (intent_id, strategy, intent_id, "{}", security, side, qty, 4000, 500, 0, qty, "DONE", day,
                time.time(), intent_id))
    db.execute("INSERT INTO fills(trade_day,exchange,broker_order_id,broker_trade_id,intent_id,quantity,amount_cents) "
               "VALUES(?,?,?,?,?,?,?)", (day, security[-2:], intent_id, "t", intent_id, qty, qty * 4000))
    db.execute("UPDATE strategy_positions SET quantity=quantity+? WHERE security=?", (qty if side == "BUY" else -qty, security))


def _tax(ledger, intent_id):
    with _db(ledger) as db:
        db.row_factory = sqlite3.Row
        return ca.dividend_tax_cents(db, db.execute("SELECT * FROM intents WHERE intent_id=?", (intent_id,)).fetchone())


def test_fifo_dividend_tax_across_two_lots(setup):
    ledger, broker, coordinator = setup()
    with _db(ledger) as db:
        db.execute("INSERT INTO intents(intent_id,strategy_id,request_id,request_body,security,side,quantity,"
                   "price_cap_cents,fee_cap_cents,remaining_reserve,filled,state,day,created_at,order_remark) "
                   "VALUES('old','policy','old','{}','510300.SH','BUY',100,1,1,0,0,'DONE','20260101',0,'old')")
        _fill(db, "b1", "BUY", "20260601", 500)
    ledger.record_corporate_action("600036.SH", "20260616", "20260615", D("1"), D(0), D(0), source="QMT_FACTOR",
                                   evidence=EVIDENCE, cash_mode="credit")
    with _db(ledger) as db:
        _fill(db, "s1", "SELL", "20260620", 1200)
    cents, why = _tax(ledger, "s1")
    # 1000 opening shares (taken as acquired 20260101) at 10% + 200 bought 20260601 at 20%.
    assert cents == 1000 * 100 // 10 + 200 * 100 // 5 and "20260601" in why


def test_bonus_shares_taxed_at_face_value_and_keep_the_original_date(setup):
    ledger, broker, coordinator = setup()
    with _db(ledger) as db:
        db.execute("INSERT INTO intents(intent_id,strategy_id,request_id,request_body,security,side,quantity,"
                   "price_cap_cents,fee_cap_cents,remaining_reserve,filled,state,day,created_at,order_remark) "
                   "VALUES('old','policy','old','{}','510300.SH','BUY',100,1,1,0,0,'DONE','20260101',0,'old')")
    ledger.record_corporate_action("600036.SH", "20260616", "20260615", D("0.5"), D("0.2"), D(0), source="QMT_FACTOR",
                                   evidence=EVIDENCE, cash_mode="credit")
    broker.extra["600036.SH"] = 200
    coordinator.account_snapshot("policy")
    with _db(ledger) as db:
        _fill(db, "s1", "SELL", "20260620", 600)
    # 1000 shares x (0.5 cash + 0.2 face) = 700 yuan spread over 1200 shares; 600 sold at 10%.
    assert _tax(ledger, "s1")[0] == 3500


def test_sell_close_books_tax_once_and_etf_is_exempt(setup):
    ledger, broker, coordinator = setup()
    record(ledger, cash="1")
    intent = sell_today(ledger, broker, coordinator, 100)
    # Booked when the sale closes, in the transaction that makes its proceeds spendable (cross review N1).
    # Opening shares count as acquired on the ledger's first trading day (today): within a month, 20%.
    with _db(ledger) as db:
        assert db.execute("SELECT destination,amount_cents FROM transfers WHERE transfer_id=?",
                          ("div-tax:" + intent,)).fetchone() == ("DIVIDEND_TAX", 2000)   # 100 shares x 1 yuan x 20%
    before = cash(ledger)
    booked = ledger.intent_view(intent)["booked_fee_cents"]
    ledger.settle(intent, 500)
    assert cash(ledger) == before - D(500 - booked) / 100           # settlement books the fee, not the tax again
    ledger.settle(intent, 500)                                       # a repeated close books nothing more
    assert cash(ledger) == before - D(500 - booked) / 100
    with _db(ledger) as db:
        db.execute("UPDATE strategy_positions SET quantity=1000 WHERE security='510300.SH'")
    record(ledger, "510300.SH", cash="0.1")
    with _db(ledger) as db:
        db.row_factory = sqlite3.Row
        _fill(db, "etf-s", "SELL", TODAY, 100, security="510300.SH", strategy="etf_probe")
        SharedAccountLedger._book_dividend_tax(db, db.execute("SELECT * FROM intents WHERE intent_id='etf-s'").fetchone())
        assert db.execute("SELECT 1 FROM transfers WHERE transfer_id='div-tax:etf-s'").fetchone() is None
