"""Offline repros for docs/analysis/multi-strategy-gateway-review-20261105.md (temp ledgers + fake counter, no QMT).

    python docs/analysis/multi_strategy_review_20261105/repro_scenarios.py

Each scenario prints what the gateway did and whether that matches the behaviour described in the review
("REPRODUCED" = the problem shows up exactly as described). Exit code 0 when every scenario reproduces.
On the baseline 4ed6bc7 all 12 reproduce. After the 2026-11-05 fixes A, C, I, J1, J2 and K no longer do; B is the
control, and D, E, F, G, H are unchanged on purpose (see the review's section 10).
"""
import logging
import os
import sys
from datetime import timedelta
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # also works under python -I
from fake_counter import make_gateway, ten_am  # noqa: E402

from qmt_bridge.app.services.shared_account import AccountBlocked
from qmt_bridge.app.services.shared_execution import StrategyOrder
from qmt_bridge.core_broker import CoreRpcClient

logging.disable(logging.WARNING)   # the fake counter has no calendar; the corporate-action scan warns and skips
results = []


def check(name, reproduced, detail):
    results.append(reproduced)
    print(f"[{'REPRODUCED' if reproduced else 'NOT REPRODUCED'}] {name}\n    {detail}")


def submit(gw, strategy, rid, code, volume, direction, price):
    try:
        return gw.submit(strategy, StrategyOrder(rid, code, volume, direction, price, "30")), None
    except AccountBlocked as exc:
        return None, str(exc)


# A fully invested account: the counter has 11,000 free; policy owns 10,000 cash, etf_r5 1,000 cash plus
# 10,000 shares of 510300. etf_r5 rebalances: sells 40,000 of 510300, then buys 36,000 of 510500.
REBALANCE = dict(allocations={"policy": 1_000_000, "etf_r5": 100_000},
                 holdings=[("510300.SH", "etf_r5", 10_000, 10_000, "ETF"),
                           ("600036.SH", "policy", 1_000, 1_000, "STOCK")],
                 counter_positions={"510300.SH": 10_000, "600036.SH": 1_000}, counter_cash_cents=1_100_000)


def rebalance(policy_has_working_order):
    ledger, counter, gw = make_gateway(**REBALANCE)
    if policy_has_working_order:
        p, _ = submit(gw, "policy", "grid-buy", "600036.SH", 100, 23, "3.80")
        gw.refresh("policy", p["intent_id"])                     # binds the child; the order keeps working
    s, _ = submit(gw, "etf_r5", "r5-sell", "510300.SH", 10_000, 24, "4.00")
    counter.fill(counter.orders[-1]["order_id"])
    gw.refresh("etf_r5", s["intent_id"])
    available, free = ledger.view("etf_r5")["available_cash"], counter.cash / 100
    buy, refused = submit(gw, "etf_r5", "r5-buy", "510500.SH", 9_000, 23, "4.00")
    return available, free, buy, refused


avail, free, buy, refused = rebalance(True)
check("P1-1 A: another strategy's resting order blocks reuse of sale proceeds",
      buy is None and refused == "strategy or global broker cash insufficient",
      f"etf_r5 available {avail}, counter free cash {free}; etf_r5 buy 36,000 -> {refused or buy['status']}")
avail, free, buy, refused = rebalance(False)
check("P1-1 B: control - nothing else in flight, the same buy is sent",
      buy is not None, f"etf_r5 available {avail}, counter free cash {free}; buy -> {buy and buy['status']}")

# C/D/E share one setup: policy sold 601398 out earlier (owned, 0 shares).
COUPLING = dict(allocations={"policy": 1_000_000, "etf_r5": 100_000},
                holdings=[("510300.SH", "etf_r5", 10_000, 10_000, "ETF"),
                          ("600036.SH", "policy", 1_000, 1_000, "STOCK"),
                          ("601398.SH", "policy", 0, 0, "STOCK")],
                counter_positions={"510300.SH": 10_000, "600036.SH": 1_000}, counter_cash_cents=1_100_000)

ledger, counter, gw = make_gateway(**COUPLING)
counter.orders.append({"order_id": "9001", "stock_code": "513300.SH", "order_remark": "", "side": "BUY",
                       "order_type": 23, "order_volume": 100, "traded_volume": 0, "order_status": 50,
                       "order_time": int(ten_am().timestamp()), "price": 1.0})
_, refused = submit(gw, "etf_r5", "c-sell", "510300.SH", 1_000, 24, "4.00")
check("P1-2 C: one hand-placed working order, ledger idle -> every strategy's new order (even a sell) is refused",
      refused == "broker has unknown/working external order; cash cannot be rebased", f"etf_r5 sell -> {refused}")

ledger, counter, gw = make_gateway(**COUPLING)
counter.pos["601398.SH"] = 100                                  # bought by hand
_, refused = submit(gw, "etf_r5", "d-sell", "510300.SH", 1_000, 24, "4.00")
check("P1-3 D: a hand buy of a security policy sold out earlier locks the whole ledger",
      refused == "broker/strategy owned shares differ; manual reconciliation needed" and ledger.view("etf_r5")["blocked"],
      f"etf_r5 sell of its own ETF -> {refused}; ledger blocked = {ledger.view('etf_r5')['blocked']}")
views = []
for strategy in ("policy", "etf_r5"):
    try:
        gw.account_snapshot(strategy)
        views.append(f"{strategy}: ok")
    except AccountBlocked as exc:
        views.append(f"{strategy}: refused ({exc})")
check("P1-3 E: while locked, no strategy can even read its own account view",
      all("refused" in v for v in views), "; ".join(views))

# F: a capped strategy (3,000) adopts the user's UNASSIGNED holding with its own token, sells it into its cash.
ledger, counter, gw = make_gateway({"policy": 300_000},
                                   [("513300.SH", "UNASSIGNED", 100_000, 100_000, "ETF"),
                                    ("600036.SH", "policy", 100, 100, "STOCK")],
                                   {"513300.SH": 100_000, "600036.SH": 100}, 300_000)
before = ledger.view("policy")["accounting_cash"]
adopted = gw.adopt_holding("policy", "513300.SH", 100_000)
s, _ = submit(gw, "policy", "sell-adopted", "513300.SH", 100_000, 24, "1.80")
counter.fill(counter.orders[-1]["order_id"], commission_cents=900)
gw.refresh("policy", s["intent_id"])
after = ledger.view("policy")["accounting_cash"]
check("P1-4 F: adoption + sale lifts a capped strategy's cash far above its cap",
      adopted and int(after) > 10 * int(before), f"policy cash {before} -> adopted {adopted} -> after sale {after}")

# G: an uncertain cancel leaves CANCEL_PENDING; the order is still working, yet no second cancel is allowed.
ledger, counter, gw = make_gateway(**REBALANCE)
p, _ = submit(gw, "policy", "g-buy", "600036.SH", 100, 23, "3.80")
gw.refresh("policy", p["intent_id"])
counter.cancel_raises = TimeoutError("cancel outcome remains unconfirmed; reconcile without retry")
first = gw.cancel("policy", p["intent_id"])["status"]
counter.cancel_raises = None
reason = gw.refresh("policy", p["intent_id"])["reason"]
try:
    second = gw.cancel("policy", p["intent_id"])["status"]
except AccountBlocked as exc:
    second = f"refused ({exc})"
check("P2-1 G: after an uncertain cancel the still-working order can never be cancelled again that day",
      first == "CANCEL_PENDING" and reason == "BROKER_ORDER_STILL_WORKING" and second.startswith("refused"),
      f"first cancel -> {first}; refresh -> {reason}; second cancel -> {second}")


# H: a deliberate second cancel of the same contract carries the same core request id as the first.
class Control:
    account_id = "88800000"

    def __init__(self):
        self.request_ids = []

    def call(self, method, params, request_id=None):
        self.request_ids.append(request_id)
        return {"success": False, "message": "native cancel explicitly refused"}


control = Control()
client = CoreRpcClient(control, "88800000", ten_am().strftime("%Y%m%d"))
for _ in range(2):
    client.call("cancel_order_stock_sysid", {"market": "", "order_sysid": "3819"})
check("P2-1 H: a retried cancel reuses the first cancel's request id (the core dedups ORDER_METHODS by it for 600 s)",
      len(set(control.request_ids)) == 1, f"request ids: {control.request_ids[0][:21]}... x{len(control.request_ids)}")

# I-K: the three findings first reported by the second reviewer (docs/analysis/shared_account_code_review_20261105.md
# F2, F3, F5), re-derived here independently.
TODAY = ten_am().strftime("%Y%m%d")
YESTERDAY = (ten_am() - timedelta(days=1)).strftime("%Y%m%d")
EVIDENCE = "QMT get_divid_factors review repro (temp ledger, no real data)"

# I: shares bought by hand ON the ex-date (no entitlement) and adopted are counted as held on the record date.
ledger, counter, gw = make_gateway({"policy": 1_000_000}, [("600000.SH", "policy", 100, 100, "STOCK")],
                                   {"600000.SH": 100}, 1_000_000)
counter.pos["600036.SH"] = 1_000                               # bought by hand on the ex-date
gw.adopt_holding("policy", "600036.SH", 1_000)
before = ledger.view("policy")["accounting_cash"]
event = ledger.record_corporate_action("600036.SH", TODAY, YESTERDAY, Decimal("1"), Decimal(0), Decimal(0),
                                       source="QMT_FACTOR", evidence=EVIDENCE, cash_mode="credit")
after = ledger.view("policy")["accounting_cash"]
check("P0-1 I: an adopted ex-date purchase is credited a dividend it never earned (credit mode)",
      event["entitled_qty"] == 1_000 and event["cash_state"] == "CREDITED" and int(after) - int(before) == 1_000,
      f"record-date shares really 0; ledger inferred {event['entitled_qty']}; cash {before} -> {after} "
      f"({event['cash_state']})")

# J1: a broker account with no positions at all cannot read or open; J2: selling the last position strands the fill.
ledger, counter, gw = make_gateway({"policy": 1_000_000}, [], {}, 1_000_000)
try:
    gw.account_snapshot("policy")
    read = "ok"
except AccountBlocked as exc:
    read = str(exc)
buy, refused = submit(gw, "policy", "first-buy", "600036.SH", 100, 23, "4.00")
check("P1-6 J1: an all-cash account can neither read nor place its first order",
      read == refused == "broker account identity unavailable from positions" and not counter.calls,
      f"account view -> {read}; first buy -> {refused}; orders sent {len(counter.calls)}")
ledger, counter, gw = make_gateway({"policy": 1_000_000}, [("600036.SH", "policy", 100, 100, "STOCK")],
                                   {"600036.SH": 100}, 1_000_000)
s, _ = submit(gw, "policy", "last-sell", "600036.SH", 100, 24, "4.00")
counter.fill(counter.orders[-1]["order_id"])
try:
    gw.refresh("policy", s["intent_id"])
    refreshed = "ok"
except AccountBlocked as exc:
    refreshed = str(exc)
intent = ledger.intent_view(s["intent_id"])
check("P1-6 J2: after the last position is sold, refresh fails and the real fill is never booked",
      refreshed == "broker account identity unavailable from positions" and intent["filled"] == 0
      and intent["state"] == "UNKNOWN", f"counter filled 100; refresh -> {refreshed}; "
      f"ledger filled {intent['filled']}, state {intent['state']}")

# K: reassign_security skips the pending-bonus check that the first-buy claim has.
ledger, counter, gw = make_gateway({"policy": 1_000_000}, [("600036.SH", "policy", 100, 100, "STOCK"),
                                                            ("513300.SH", "UNASSIGNED", 1_000, 1_000, "ETF")],
                                   {"600036.SH": 100, "513300.SH": 1_000}, 1_100_000)
ledger.add_strategy("stock_b", "STOCK", 100_000, "review repro: second stock strategy")
event = ledger.record_corporate_action("600036.SH", TODAY, YESTERDAY, Decimal(0), Decimal("1"), Decimal(0),
                                       source="QMT_FACTOR", evidence=EVIDENCE, cash_mode="receivable")
s, _ = submit(gw, "policy", "sell-before-bonus", "600036.SH", 100, 24, "4.00")
counter.fill(counter.orders[-1]["order_id"])
gw.refresh("policy", s["intent_id"])
try:
    moved = ledger.reassign_security("600036.SH", "stock_b", "review repro: hand an emptied security to stock_b")
except AccountBlocked as exc:                                  # the fixed code refuses here
    moved = f"refused ({exc})"
counter.pos["600036.SH"] = 100                                 # policy's bonus shares arrive
gw.account_snapshot("policy")
b_shares = next((p["quantity"] for p in ledger.view("stock_b")["positions"] if p["security"] == "600036.SH"), 0)
owner = next(e["owner"] for e in ledger.corporate_action_list() if e["event_id"] == event["event_id"])
check("P1-7 K: after a reassign, policy's bonus shares are booked to stock_b",
      moved is True and b_shares == 100 and owner == "policy",
      f"bonus entitlement owner {owner}; reassign allowed {moved}; stock_b now holds {b_shares} of 600036")

print(f"\n{sum(results)}/{len(results)} scenarios reproduced as described")
sys.exit(0 if all(results) else 1)
