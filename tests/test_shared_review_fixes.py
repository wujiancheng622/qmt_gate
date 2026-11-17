"""Fixes from the 2026-11-05 review and cross review (docs/analysis/multi-strategy-gateway-review-20261105.md).

Temp ledgers and a small fake counter that keeps cash and positions like the A-share counter: a working BUY
freezes its principal, a SELL fill frees the proceeds at once.
"""
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import sqlite3
import tempfile
import time
from zoneinfo import ZoneInfo

import pytest

from qmt_bridge.app.services.fees import fee_cents
from qmt_bridge.app.services.shared_account import AccountBlocked, OpeningHolding, SharedAccountLedger
from qmt_bridge.app.services.shared_execution import SharedOrderCoordinator, StrategyOrder

SH = ZoneInfo("Asia/Shanghai")
TODAY = datetime.now(SH).strftime("%Y%m%d")
YESTERDAY = (datetime.now(SH) - timedelta(days=1)).strftime("%Y%m%d")
EVIDENCE = "QMT get_divid_factors sample for an offline test"
ACCOUNT = "broker-mock"


class Counter:
    account_id = ACCOUNT

    def __init__(self, cash_cents, positions):
        self.cash, self.pos = cash_cents, dict(positions)
        self.orders, self.trades, self.calls = [], [], []

    def get_assets(self):
        return SimpleNamespace(cash=self.cash / 100)

    def get_positions(self):
        return [{"account_id": ACCOUNT, "stock_code": c, "volume": q, "can_use_volume": q, "market_value": q * 4}
                for c, q in self.pos.items()]

    def get_instrument_detail(self, code):
        return {"IsTrading": True, "InstrumentStatus": 0, "VolumeMultiple": 1, "UpStopPrice": 4.4, "DownStopPrice": 3.6}

    def get_tick_data(self, code):
        return {"time": int(time.time() * 1000), "lastPrice": 4.0, "openInt": 13, "stockStatus": 3}

    def get_trading_calendar(self, market, start, end):
        days, d = [], datetime.strptime(start, "%Y%m%d")
        while d.strftime("%Y%m%d") <= end:
            days.append(d.strftime("%Y%m%d"))
            d += timedelta(days=1)
        return days

    def get_divid_factors(self, code):
        return {"columns": [], "index": [], "rows": [], "count": 0}

    def query_orders(self, cancelable_only=False):
        return [dict(o) for o in self.orders]

    def query_trades(self):
        return [dict(t) for t in self.trades]

    def submit_order(self, req):
        self.calls.append(req)
        oid = str(700 + len(self.calls))
        side = "BUY" if req.direction.value == 23 else "SELL"
        self.orders.append({"order_id": oid, "stock_code": req.stock_code, "order_remark": req.order_remark,
                            "side": side, "order_type": req.direction.value, "order_volume": req.volume,
                            "traded_volume": 0, "order_status": 50, "order_time": int(time.time()), "price": req.price})
        if side == "BUY":
            self.cash -= int(round(req.price * 100)) * req.volume
        return int(oid)

    def fill(self, commission_cents=500):
        o = self.orders[-1]
        qty, gross = o["order_volume"], int(round(o["price"] * 100)) * o["order_volume"]
        o.update(traded_volume=qty, order_status=56)
        self.trades.append({"order_id": o["order_id"], "stock_code": o["stock_code"], "side": o["side"],
                            "order_type": o["order_type"], "order_remark": o["order_remark"], "traded_volume": qty,
                            "traded_price": o["price"], "traded_amount": gross / 100, "traded_id": "t" + o["order_id"],
                            "commission": commission_cents / 100, "traded_time": int(time.time())})
        sign = 1 if o["side"] == "BUY" else -1
        self.pos[o["stock_code"]] = self.pos.get(o["stock_code"], 0) + sign * qty
        if not self.pos[o["stock_code"]]:
            del self.pos[o["stock_code"]]
        self.cash += (0 if sign == 1 else gross) - commission_cents


@pytest.fixture()
def gateway():
    with tempfile.TemporaryDirectory() as folder:
        def make(allocations, holdings, positions, counter_cash, *, adopters=None):
            ledger = SharedAccountLedger(Path(folder) / f"l{len(list(Path(folder).iterdir()))}.sqlite", ACCOUNT)
            ledger.initialize(allocations, counter_cash, tuple(OpeningHolding(*h) for h in holdings),
                              observed_at=time.time() - 1)
            ledger.set_trading(True)
            counter = Counter(counter_cash, positions)
            gw = SharedOrderCoordinator(ledger, broker=counter, require_market_session=False, fee_rule=True,
                                        ca_cash_mode="credit", adopters=adopters)
            return ledger, counter, gw
        yield make


def order(rid, code, volume, direction, price):
    return StrategyOrder(rid, code, volume, direction, price, "30")


def record(ledger, security="600036.SH", cash="0", bonus="0", mode="credit"):
    return ledger.record_corporate_action(security, TODAY, YESTERDAY, Decimal(cash), Decimal(bonus), Decimal(0),
                                          source="QMT_FACTOR", evidence=EVIDENCE, cash_mode=mode)


def sql(ledger, statement, args=()):
    db = sqlite3.connect(ledger.path)
    try:
        rows = db.execute(statement, args).fetchall()
        db.commit()
        return rows
    finally:
        db.close()


# --- cross review N1 and review P1-1: a closing sale frees its proceeds, its dividend tax and the headroom at once

def test_an_order_slipping_in_right_after_a_sale_closes_cannot_spend_its_dividend_tax(gateway):
    ledger, counter, gw = gateway({"policy": 100_000, "etf_probe": 100_000},
                                  [("600036.SH", "policy", 1000, 1000)], {"600036.SH": 1000}, 50_000_000)
    record(ledger, cash="1")                                        # +1,000 yuan credited; tax due on sale 200
    sold = gw.submit("policy", order("sell-all", "600036.SH", 1000, 24, "4.00"))["intent_id"]
    counter.fill(704)
    slipped_in = {}
    original = SharedAccountLedger.close_sell_execution

    def close_then_submit(self, intent_id):
        changed = original(self, intent_id)                         # committed: proceeds are spendable now
        if changed:
            try:
                gw.submit("policy", order("buy-in-between", "510500.SH", 1400, 23, "4.25"))
                slipped_in["result"] = "sent"
            except AccountBlocked as exc:
                slipped_in["result"] = str(exc)
        return changed

    with patch.object(SharedAccountLedger, "close_sell_execution", close_then_submit):
        gw.refresh("policy", sold)
    assert "cash insufficient" in slipped_in["result"]             # 5,961.90 > 6,000 - 200 tax - 30 fee budget
    assert Decimal(ledger.view("policy")["accounting_cash"]) == Decimal("5792.96")
    assert len(counter.calls) == 1


def test_sale_proceeds_refill_headroom_while_another_strategy_has_a_resting_order(gateway):
    # Fully invested: 11,000 free; etf_r5 sells 40,000 of 510300 and buys 36,000 of 510500.
    ledger, counter, gw = gateway({"policy": 1_000_000, "etf_r5": 100_000},
                                  [("510300.SH", "etf_r5", 10_000, 10_000, "ETF"), ("600036.SH", "policy", 1000, 1000)],
                                  {"510300.SH": 10_000, "600036.SH": 1000}, 1_100_000)
    resting = gw.submit("policy", order("grid-buy", "600036.SH", 100, 23, "3.80"))["intent_id"]
    gw.refresh("policy", resting)                                   # still working at the counter
    sold = gw.submit("etf_r5", order("r5-sell", "510300.SH", 10_000, 24, "4.00"))["intent_id"]
    counter.fill(500)
    gw.refresh("etf_r5", sold)
    assert gw.submit("etf_r5", order("r5-buy", "510500.SH", 9_000, 23, "4.00"))["status"] == "UNKNOWN"
    assert sql(ledger, "SELECT headroom<=broker_available FROM control") == [(1,)]
    gw.refresh("etf_r5", sold)                                      # a repeated close adds nothing
    assert sql(ledger, "SELECT COUNT(*) FROM intents WHERE state!='DONE'") == [(2,)]


# --- review P1-6 / first review F3: a cash-only account

def test_cash_only_account_reads_and_places_its_first_order(gateway):
    ledger, counter, gw = gateway({"policy": 1_000_000}, [], {}, 1_000_000)
    assert gw.account_snapshot("policy")["market_value"] == "0"
    assert gw.submit("policy", order("first", "600036.SH", 100, 23, "4.00"))["status"] == "UNKNOWN"


def test_selling_the_last_position_still_settles(gateway):
    ledger, counter, gw = gateway({"policy": 1_000_000}, [("600036.SH", "policy", 100, 100)], {"600036.SH": 100},
                                  1_000_000)
    sold = gw.submit("policy", order("last", "600036.SH", 100, 24, "4.00"))["intent_id"]
    counter.fill()
    assert counter.get_positions() == []
    view = gw.refresh("policy", sold)
    assert (view["state"], view["filled"]) == ("DONE", 100)


def test_an_empty_answer_while_the_ledger_holds_shares_is_refused_without_locking(gateway):
    ledger, counter, gw = gateway({"policy": 1_000_000}, [("600036.SH", "policy", 100, 100)], {}, 1_000_000)
    with pytest.raises(AccountBlocked, match="no positions"):
        gw.account_snapshot("policy")
    assert ledger.view("policy")["blocked"] is False


def test_an_empty_answer_for_another_account_is_still_refused(gateway):
    ledger, counter, gw = gateway({"policy": 1_000_000}, [], {}, 1_000_000)
    counter.account_id = "someone-else"
    with pytest.raises(AccountBlocked, match="identity"):
        gw.account_snapshot("policy")


# --- review P1-4 / first review F1: who may take over hand-bought holdings

def test_only_listed_strategies_may_adopt_hand_bought_holdings(gateway):
    ledger, counter, gw = gateway({"policy": 1_000_000, "etf_probe": 100_000}, [], {"510300.SH": 100}, 1_100_000,
                                  adopters=frozenset({"policy"}))
    with pytest.raises(AccountBlocked, match="may not take over"):
        gw.adopt_holding("etf_probe", "510300.SH", 100)
    assert gw.adopt_holding("policy", "510300.SH", 100) is True


# --- review P0-1 / first review F2 and cross review N2: working back the record-date holding

def test_shares_adopted_after_the_record_date_send_the_dividend_to_a_human(gateway):
    ledger, counter, gw = gateway({"policy": 1_000_000}, [("600000.SH", "policy", 100, 100)],
                                  {"600000.SH": 100, "600036.SH": 1000}, 1_000_000)
    gw.adopt_holding("policy", "600036.SH", 1000)                   # bought by hand on the ex-date
    before = ledger.view("policy")["accounting_cash"]
    event = record(ledger, cash="1")
    assert event["state"] == "MANUAL" and "领养" in event["note"]
    assert ledger.view("policy")["accounting_cash"] == before


def test_shares_adopted_on_the_record_date_itself_also_go_to_a_human(gateway):
    ledger, counter, gw = gateway({"policy": 1_000_000}, [("600000.SH", "policy", 100, 100)],
                                  {"600000.SH": 100, "600036.SH": 1000}, 1_000_000)
    gw.adopt_holding("policy", "600036.SH", 1000)                   # handed over on the record date, maybe after the close
    tomorrow = (datetime.now(SH) + timedelta(days=1)).strftime("%Y%m%d")
    event = ledger.record_corporate_action("600036.SH", tomorrow, TODAY, Decimal("1"), Decimal(0), Decimal(0),
                                           source="QMT_FACTOR", evidence=EVIDENCE, cash_mode="credit")
    assert event["state"] == "MANUAL" and "领养" in event["note"]


def test_shares_adopted_before_the_record_date_keep_the_automatic_dividend(gateway):
    ledger, counter, gw = gateway({"policy": 1_000_000}, [("600000.SH", "policy", 100, 100)],
                                  {"600000.SH": 100, "600036.SH": 1000}, 1_000_000)
    gw.adopt_holding("policy", "600036.SH", 1000)
    sql(ledger, "UPDATE transfers SET created_at=? WHERE transfer_id LIKE 'adopt:%'", (time.time() - 5 * 86400,))
    event = record(ledger, cash="1")
    assert (event["state"], event["cash_state"], event["entitled_qty"]) == ("DONE", "CREDITED", 1000)


def test_a_voided_sale_does_not_count_when_working_back_the_record_date_holding(gateway):
    ledger, counter, gw = gateway({"policy": 1_000_000}, [("600036.SH", "policy", 1000, 1000)], {"600036.SH": 1000},
                                  1_000_000)
    sold = gw.submit("policy", order("sell-lost", "600036.SH", 100, 24, "4.00"))["intent_id"]
    counter.fill()
    gw.refresh("policy", sold)
    ledger.void_lost_orders([sold], EVIDENCE, [{"stock_code": "600036.SH", "volume": 1000}])  # the counter lost it
    assert record(ledger, cash="1", mode="receivable")["entitled_qty"] == 1000


# --- review P1-7 / first review F5: bonus shares stay with the record-date owner

def test_reassign_waits_for_bonus_shares_due_to_the_current_owner(gateway):
    ledger, counter, gw = gateway({"policy": 1_000_000}, [("600036.SH", "policy", 100, 100),
                                                          ("513300.SH", "UNASSIGNED", 100, 100, "ETF")],
                                  {"600036.SH": 100, "513300.SH": 100}, 1_100_000)
    ledger.add_strategy("stock_b", "STOCK", 100_000, "second stock strategy")
    record(ledger, bonus="1", mode="receivable")
    sold = gw.submit("policy", order("sell-before-bonus", "600036.SH", 100, 24, "4.00"))["intent_id"]
    counter.fill()
    gw.refresh("policy", sold)
    with pytest.raises(AccountBlocked, match="bonus shares are still due"):
        ledger.reassign_security("600036.SH", "stock_b", "hand an emptied security over")


def test_bonus_shares_are_not_booked_to_an_owner_who_was_not_entitled(gateway):
    ledger, counter, gw = gateway({"policy": 1_000_000}, [("600036.SH", "policy", 100, 100),
                                                          ("513300.SH", "UNASSIGNED", 100, 100, "ETF")],
                                  {"600036.SH": 100, "513300.SH": 100}, 1_100_000)
    ledger.add_strategy("stock_b", "STOCK", 100_000, "second stock strategy")
    record(ledger, bonus="1", mode="receivable")
    sold = gw.submit("policy", order("sell-before-bonus", "600036.SH", 100, 24, "4.00"))["intent_id"]
    counter.fill()
    gw.refresh("policy", sold)
    sql(ledger, "UPDATE instruments SET owner='stock_b' WHERE security='600036.SH'")   # an owner change from before
    counter.pos["600036.SH"] = 100                                                     # policy's bonus arrives
    gw.account_snapshot("policy")
    assert sql(ledger, "SELECT (SELECT SUM(quantity) FROM strategy_positions WHERE security=i.security),blocked FROM instruments i WHERE security='600036.SH'") == [(0, 1)]
    assert ledger.view("policy")["blocked"] is False                                   # locked alone


# --- second review of these fixes: dividend tax only on what a strategy got

def sell_next_day(ledger, counter, gw, monkeypatch, quantity):
    """Sell 600036.SH at 4 yuan on the next day (T+1); returns the dividend tax booked on the sale, in cents."""
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 86400)
    gw.market_clock = lambda: datetime.fromtimestamp(time.time(), SH)
    sold = gw.submit("policy", order("sell-next-day", "600036.SH", quantity, 24, "4"))["intent_id"]
    counter.fill(fee_cents("600036.SH", "SELL", quantity * 400))
    assert gw.refresh("policy", sold)["state"] == "DONE"
    return sql(ledger, "SELECT COALESCE(SUM(amount_cents),0) FROM transfers WHERE transfer_id=?",
               ("div-tax:" + sold,))[0][0]


def test_shares_bought_by_hand_on_the_ex_date_owe_no_dividend_tax(gateway, monkeypatch):
    ledger, counter, gw = gateway({"policy": 1_000_000}, [], {"600036.SH": 1000}, 1_000_000,
                                  adopters=frozenset({"policy"}))
    gw.adopt_holding("policy", "600036.SH", 1000)
    assert record(ledger, cash="1")["state"] == "MANUAL"            # sold before anyone looked at it
    assert sell_next_day(ledger, counter, gw, monkeypatch, 1000) == 0


def test_a_dividend_closed_as_the_users_owes_no_tax(gateway, monkeypatch):
    ledger, counter, gw = gateway({"policy": 1_000_000}, [], {"600036.SH": 1000}, 1_000_000,
                                  adopters=frozenset({"policy"}))
    gw.adopt_holding("policy", "600036.SH", 1000)
    event = record(ledger, cash="1")
    ledger.close_corporate_action(event["event_id"], "领养的股份登记日不属于策略，红利归用户，不入策略账",
                                  cash_not_paid=True)
    assert sell_next_day(ledger, counter, gw, monkeypatch, 1000) == 0


def test_a_dividend_the_user_got_before_handing_the_shares_over_owes_no_tax(gateway, monkeypatch):
    ledger, counter, gw = gateway({"policy": 1_000_000}, [("600036.SH", "UNASSIGNED", 1000, 1000)],
                                  {"600036.SH": 1000}, 1_000_000, adopters=frozenset({"policy"}))
    assert record(ledger, cash="1")["cash_state"] == "NOT_OWNED"
    gw.adopt_holding("policy", "600036.SH", 1000)
    assert sell_next_day(ledger, counter, gw, monkeypatch, 1000) == 0


def test_a_receivable_the_broker_never_paid_owes_no_tax(gateway, monkeypatch):
    ledger, counter, gw = gateway({"policy": 1_000_000}, [("600036.SH", "policy", 1000, 1000)],
                                  {"600036.SH": 1000}, 1_000_000)
    event = record(ledger, cash="1", mode="receivable")
    ledger.close_corporate_action(event["event_id"], "柜台登记日之后一直没有发放这笔红利，确认未发放",
                                  cash_not_paid=True)
    assert sell_next_day(ledger, counter, gw, monkeypatch, 1000) == 0


def test_a_manual_dividend_restated_as_the_strategys_is_still_taxed(gateway, monkeypatch):
    ledger, counter, gw = gateway({"policy": 1_000_000}, [], {"600036.SH": 1000}, 1_000_000,
                                  adopters=frozenset({"policy"}))
    gw.adopt_holding("policy", "600036.SH", 1000)
    record(ledger, cash="1")
    restated = ledger.record_corporate_action("600036.SH", TODAY, YESTERDAY, Decimal(1), Decimal(0), Decimal(0),
                                              source="MANUAL", evidence="用户确认领养的股份登记日收盘时已在手，红利归策略",
                                              cash_mode="credit", entitled_qty=1000)
    assert restated["cash_state"] == "CREDITED"
    assert sell_next_day(ledger, counter, gw, monkeypatch, 1000) == 20000    # 1,000 x 1 yuan x 20%


def test_a_dividend_sent_to_a_human_for_another_reason_is_still_taxed_if_sold_first(gateway, monkeypatch):
    ledger, counter, gw = gateway({"policy": 1_000_000}, [("600036.SH", "policy", 1000, 1000)],
                                  {"600036.SH": 1000}, 1_000_000)
    grid = gw.submit("policy", order("grid-buy", "600036.SH", 100, 23, "3.80"))["intent_id"]   # open on the record date
    tomorrow = (datetime.now(SH) + timedelta(days=1)).strftime("%Y%m%d")
    event = ledger.record_corporate_action("600036.SH", tomorrow, TODAY, Decimal(1), Decimal(0), Decimal(0),
                                           source="QMT_FACTOR", evidence=EVIDENCE, cash_mode="credit")
    assert event["state"] == "MANUAL" and "没结清" in event["note"]
    counter.orders[-1]["order_status"] = 54                         # the grid order expires unfilled
    counter.cash += 38000
    gw.refresh("policy", grid)
    assert sell_next_day(ledger, counter, gw, monkeypatch, 1000) == 20000    # held all along: the broker withholds it


# --- second review of these fixes: a buy the counter never answered keeps its cash out of the next admission

def lose_the_reply(counter, monkeypatch, code, *, reached):
    """The send to `code` times out; with `reached` the counter took the order (and froze its cash) all the same."""
    send = counter.submit_order

    def timed_out(req):
        if req.stock_code != code:
            return send(req)
        if reached:
            send(req)
        else:
            counter.calls.append(req)
        raise TimeoutError("broker call outcome unknown; may execute later")
    monkeypatch.setattr(counter, "submit_order", timed_out)


def drained_by_a_hand_order(counter, cents):
    """The user's own working order elsewhere freezes broker cash the ledger does not see."""
    counter.cash -= cents
    counter.orders.append({"order_id": "manual-1", "stock_code": "159919.SZ", "order_remark": "manual-1",
                           "side": "BUY", "order_type": 23, "order_volume": cents // 300, "traded_volume": 0,
                           "order_status": 50, "order_time": int(time.time()), "price": 3.0})


def test_a_sale_closing_after_an_unanswered_buy_does_not_free_that_buys_cash(gateway, monkeypatch):
    ledger, counter, gw = gateway({"policy": 500_000, "etf_b": 500_000},
                                  [("510300.SH", "policy", 2500, 2500, "ETF"),
                                   ("513300.SH", "UNASSIGNED", 100, 100, "ETF")],
                                  {"510300.SH": 2500, "513300.SH": 100}, 1_000_000)
    resting = gw.submit("etf_b", order("resting", "510500.SH", 1000, 23, "4"))["intent_id"]
    gw.refresh("etf_b", resting)                                    # 4,000 frozen at the counter
    sold = gw.submit("policy", order("sale", "510300.SH", 2500, 24, "4"))["intent_id"]
    counter.fill(500)                                               # 10,000 back at the counter, not refreshed yet
    drained_by_a_hand_order(counter, 1_500_000)
    assert counter.cash == 99_500                                   # 995 free
    lose_the_reply(counter, monkeypatch, "510800.SH", reached=False)
    assert gw.submit("policy", order("unanswered", "510800.SH", 200, 23, "4"))["status"] == "UNKNOWN"
    gw.refresh("policy", sold)                                      # the sale closes and refills the headroom
    with pytest.raises(AccountBlocked, match="insufficient"):       # 800 of the 995 may still go to the first buy
        gw.submit("etf_b", order("second-buy", "510900.SH", 200, 23, "4"))


def test_a_cancel_seen_after_an_unanswered_buy_does_not_free_that_buys_cash(gateway, monkeypatch):
    ledger, counter, gw = gateway({"policy": 500_000, "etf_b": 500_000}, [("513300.SH", "UNASSIGNED", 100, 100, "ETF")],
                                  {"513300.SH": 100}, 1_000_000)
    resting = gw.submit("etf_b", order("resting", "510500.SH", 1000, 23, "4"))["intent_id"]
    gw.refresh("etf_b", resting)
    counter.orders[-1]["order_status"] = 54                         # cancelled at the counter, not refreshed yet
    counter.cash += 400_000
    drained_by_a_hand_order(counter, 900_500)
    assert counter.cash == 99_500
    lose_the_reply(counter, monkeypatch, "510800.SH", reached=False)
    assert gw.submit("policy", order("unanswered", "510800.SH", 200, 23, "4"))["status"] == "UNKNOWN"
    gw.refresh("etf_b", resting)                                    # the cancel releases 4,030 into the headroom
    with pytest.raises(AccountBlocked, match="insufficient"):
        gw.submit("etf_b", order("second-buy", "510900.SH", 200, 23, "4"))


def test_answered_buys_in_a_row_are_counted_once(gateway):
    ledger, counter, gw = gateway({"policy": 1_000_000}, [], {}, 1_000_000)
    for i, code in enumerate(("600036.SH", "600000.SH", "601318.SH")):
        assert gw.submit("policy", order(f"buy-{i}", code, 700, 23, "4"))["status"] == "UNKNOWN"
    assert counter.cash == 160_000                                  # the third fitted: 8,400 frozen once


def test_a_buy_whose_answer_was_lost_counts_twice_only_until_a_refresh_finds_it(gateway, monkeypatch):
    ledger, counter, gw = gateway({"policy": 500_000, "etf_b": 500_000}, [("513300.SH", "UNASSIGNED", 100, 100, "ETF")],
                                  {"513300.SH": 100}, 1_000_000)
    lose_the_reply(counter, monkeypatch, "510800.SH", reached=True)
    first = gw.submit("policy", order("lost-answer", "510800.SH", 1000, 23, "4"))["intent_id"]
    assert counter.cash == 600_000                                  # the counter froze 4,000 all the same
    with pytest.raises(AccountBlocked, match="insufficient"):       # conservative: 6,000 - 4,030 < 4,030
        gw.submit("etf_b", order("before-refresh", "510500.SH", 1000, 23, "4"))
    assert gw.refresh("policy", first)["state"] == "ACTIVE"         # found by its remark
    assert gw.submit("etf_b", order("after-refresh", "510500.SH", 1000, 23, "4"))["status"] == "UNKNOWN"
