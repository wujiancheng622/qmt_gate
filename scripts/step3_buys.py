"""Step 3: real BUYs by sim_grid across boards (SH main, SZ main, ChiNext, STAR), then check fee/cash/position.

python step3_buys.py

601288.SH and 000055.SZ at price 0 (peer price; SH type 14, SZ type 44), 300101.SZ (ChiNext) and 688009.SH (STAR,
registered to sim_grid first when still unregistered) at a limit just above the ask. Each: filled, ledger fee == fee rule,
cash fell by gross + fee, position and sellable rose (sellable stays 0 today: T+1). Nothing is resent.
"""
import datetime, json, os, sqlite3, sys, time, urllib.error, urllib.request, uuid
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("LOG_TO_FILE", "False")
from qmt_bridge.app.core.config import settings
from qmt_bridge.app.services.fees import fee_cents

B, WHO = "http://127.0.0.1:8001", "sim_grid"
TOK = settings.SHARED_ACCOUNT_TOKENS[WHO]
CASES = [("601288.SH", 100, "market"), ("000055.SZ", 100, "market"), ("300101.SZ", 100, "limit"), ("688009.SH", 200, "limit")]
PROBLEMS, LOG = [], []


def http(method, path, body=None):
    req = urllib.request.Request(B + path, method=method, headers={"x-strategy-token": TOK, "Content-Type": "application/json"},
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:300]


def acct():
    return http("GET", f"/api/v1/strategy-accounts/{WHO}")[1]


def pos(view, code):
    return next((p for p in view["positions"] if p["security"] == code), {"quantity": 0, "sellable": 0})


def quote(code):
    def g(p):
        with urllib.request.urlopen(f"{B}/api/v1/{p}?stock_code={code}", timeout=30) as r:
            return json.loads(r.read())
    tick, inst = g("tick"), g("instrument")
    return Decimal(str(tick["askPrice"][0])), Decimal(str(inst["UpStopPrice"]))


def fills(intent):
    c = sqlite3.connect(f"file:{settings.SHARED_ACCOUNT_DB}?mode=ro", uri=True)
    try:
        return c.execute("select coalesce(sum(amount_cents),0), coalesce(sum(quantity),0) from fills where intent_id=?", (intent,)).fetchone()
    finally:
        c.close()


def ensure_registered(code):
    if any(p["security"] == code for p in acct()["positions"]):
        return
    from qmt_bridge.app.services.shared_account import SharedAccountLedger
    c = sqlite3.connect(f"file:{settings.SHARED_ACCOUNT_DB}?mode=ro", uri=True)
    account_id = c.execute("select account_id from control").fetchone()[0]
    c.close()
    SharedAccountLedger(settings.SHARED_ACCOUNT_DB, account_id).register_security(code, "STOCK", WHO)
    LOG.append({"registered": code})


for code, qty, mode in CASES:
    ensure_registered(code)
    before = acct()
    ask, high = quote(code)
    price = "0" if mode == "market" else str(min(high, ask + (Decimal("0.02") if code.startswith("688") else Decimal("0.03"))))
    rid = f"s3-buy-{uuid.uuid4().hex[:8]}"
    body = {"request_id": rid, "stock_code": code, "volume": qty, "direction": 23, "limit_price": price, "send_price": price,
            "fee_ceiling": "5", "order_remark": f"POLICY:BUY:{code}|tid={rid}"}
    s, r = http("POST", f"/api/v1/strategy-accounts/{WHO}/orders", body)
    if s != 202:
        PROBLEMS.append(f"{code} BUY refused: {s} {str(r)[:150]}")
        print("FAIL", code, s, str(r)[:150]); continue
    intent, view = r["intent_id"], None
    for _ in range(45):
        time.sleep(2)
        s, view = http("POST", f"/api/v1/strategy-accounts/{WHO}/orders/{intent}/refresh")
        if isinstance(view, dict) and view.get("state") == "DONE":
            break
    if not (isinstance(view, dict) and view.get("state") == "DONE"):
        PROBLEMS.append(f"{code} BUY not DONE: {str(view)[:200]} (no resend)")
        print("FAIL", code, "not DONE"); continue
    gross, filled = fills(intent)
    after = acct()
    fee = fee_cents(code, "BUY", gross) if filled else 0
    booked = view.get("final_fee_cents")
    delta = Decimal(after["accounting_cash"]) - Decimal(before["accounting_cash"])
    pb, pa = pos(before, code), pos(after, code)
    bad = []
    if filled != qty: bad.append(f"filled {filled}/{qty}")
    if filled and (booked != fee or not view.get("fees_confirmed")): bad.append(f"fee ledger {booked} != rule {fee} confirmed={view.get('fees_confirmed')}")
    if filled and delta != -(Decimal(gross) + Decimal(fee)) / 100: bad.append(f"cash moved {delta}")
    if pa["quantity"] != pb["quantity"] + filled or pa["sellable"] != pb["sellable"]: bad.append(f"position {pb}->{pa}")
    if after.get("reserved_cash") != "0": bad.append(f"reserve {after.get('reserved_cash')}")
    LOG.append({"code": code, "mode": mode, "price": price, "filled": filled, "gross_cents": gross, "fee": booked, "rule_fee": fee, "bad": bad})
    print("PASS" if not bad else "FAIL", code, mode, price, "filled", filled, "gross", gross, "fee", booked, "rule", fee, bad)
    PROBLEMS += [f"{code} {b}" for b in bad]
print("PROBLEMS:", PROBLEMS or "none")
out = ROOT / "data" / "step3_20261027"
(out / f"buys-{datetime.datetime.now():%H%M%S}.json").write_text(json.dumps({"log": LOG, "problems": PROBLEMS}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
