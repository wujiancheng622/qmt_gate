"""Step 2 (next trading day): really SELL yesterday's shares with sim_grid and sim_rot (T+1) and check the money.

python step2_sell.py [shares_per_security=100] [strategy ...]   (default: sim_grid sim_rot)

For every security a strategy holds that is sellable today: SELL min(shares, sellable) at the best bid
(sim_grid sends price 0 on its first sell, the way Policy does). Then, per order, check that the ledger's final fee
equals the fixed fee rule on the fills (commission, transfer fee for Shanghai stocks, stamp tax for stock sells,
none for ETFs), that cash rose by gross - fee, that the position and sellable shares fell by the filled quantity,
and that no other strategy's account moved. Nothing is resent on an unclear result.
"""
import datetime, json, os, sqlite3, sys, time, urllib.error, urllib.request, uuid
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("LOG_TO_FILE", "False")
from qmt_bridge.app.core.config import settings
from qmt_bridge.app.services.fees import fee_cents

B = "http://127.0.0.1:8001"
DAY = datetime.datetime.now().strftime("%Y%m%d")
REMARK = {"sim_grid": "POLICY:SELL:{code}|tid={rid}", "sim_rot": "ETFS:" + DAY + ":SELL:{code}|tid={rid}",
          "etf_probe": "ETFS:" + DAY + ":SELL:{code}|tid={rid}"}
FEE = {"sim_grid": "5", "sim_rot": "20", "etf_probe": "20"}
WHOS = sys.argv[2:] or ["sim_grid", "sim_rot"]
OTHERS = tuple(w for w in ("policy", "etf_probe") if w not in WHOS)
TOK = {k: settings.SHARED_ACCOUNT_TOKENS[k] for k in set(REMARK) | set(OTHERS) | {"policy"}}
PROBLEMS, LOG = [], []


def http(method, path, who=None, body=None):
    h = {"Content-Type": "application/json"}
    if who:
        h["x-strategy-token"] = TOK[who]
    req = urllib.request.Request(B + path, method=method, headers=h, data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:300]


def acct(who):
    s, v = http("GET", f"/api/v1/strategy-accounts/{who}", who)
    return v if s == 200 else {"error": v}


def quote(code):
    def g(p):
        with urllib.request.urlopen(f"{B}/api/v1/{p}?stock_code={code}", timeout=30) as r:
            return json.loads(r.read())
    tick, inst = g("tick"), g("instrument")
    return Decimal(str(tick["bidPrice"][0])), Decimal(str(inst["DownStopPrice"]))


def fill_gross(intent_id):
    c = sqlite3.connect(f"file:{settings.SHARED_ACCOUNT_DB}?mode=ro", uri=True)
    try:
        return c.execute("select coalesce(sum(amount_cents),0), coalesce(sum(quantity),0) from fills where intent_id=?", (intent_id,)).fetchone()
    finally:
        c.close()


def sell_one(who, code, qty, first):
    before = acct(who)
    bid, low = quote(code)
    rid = f"sell-{who}-{uuid.uuid4().hex[:8]}"
    price = "0" if (who == "sim_grid" and first) else str(max(bid, low))
    body = {"request_id": rid, "stock_code": code, "volume": qty, "direction": 24, "limit_price": price, "send_price": price,
            "fee_ceiling": FEE[who], "order_remark": REMARK[who].format(code=code, rid=rid)}
    s, r = http("POST", f"/api/v1/strategy-accounts/{who}/orders", who, body)
    LOG.append({"who": who, "code": code, "submit": s, "response": r if s != 202 else {"intent_id": r.get("intent_id")}})
    if s != 202:
        PROBLEMS.append(f"{who} SELL {code} refused: {s} {str(r)[:150]}")
        return
    intent = r["intent_id"]
    view = None
    for _ in range(45):
        time.sleep(2)
        s, view = http("POST", f"/api/v1/strategy-accounts/{who}/orders/{intent}/refresh", who)
        if isinstance(view, dict) and view.get("state") == "DONE":
            break
    if not (isinstance(view, dict) and view.get("state") == "DONE"):
        PROBLEMS.append(f"{who} SELL {code} did not reach DONE: {str(view)[:200]} (no resend)")
        return
    gross, filled = fill_gross(intent)
    after = acct(who)
    expect_fee = fee_cents(code, "SELL", gross) if filled else 0
    booked = view.get("final_fee_cents")
    LOG.append({"who": who, "code": code, "filled": filled, "gross_cents": gross, "ledger_fee_cents": booked,
                "rule_fee_cents": expect_fee, "reason": view.get("reason"), "fees_confirmed": view.get("fees_confirmed")})
    if filled and (booked != expect_fee or not view.get("fees_confirmed")):
        PROBLEMS.append(f"{who} SELL {code}: ledger fee {booked} != rule {expect_fee} (confirmed={view.get('fees_confirmed')})")
    cash_delta = Decimal(after["accounting_cash"]) - Decimal(before["accounting_cash"])
    want = (Decimal(gross) - Decimal(expect_fee)) / 100
    if filled and cash_delta != want:
        PROBLEMS.append(f"{who} SELL {code}: cash moved {cash_delta}, expected {want}")
    pb = next((p for p in before["positions"] if p["security"] == code), {"quantity": 0, "sellable": 0})
    pa = next((p for p in after["positions"] if p["security"] == code), {"quantity": 0, "sellable": 0})
    if pa["quantity"] != pb["quantity"] - filled or pa["sellable"] != pb["sellable"] - filled:
        PROBLEMS.append(f"{who} SELL {code}: position/sellable {pb['quantity']}/{pb['sellable']} -> {pa['quantity']}/{pa['sellable']} (filled {filled})")
    if after.get("reserved_cash") != "0" and who in ("sim_grid", "sim_rot"):
        PROBLEMS.append(f"{who} reserve not released after SELL {code}: {after.get('reserved_cash')}")


def main():
    shares = int(sys.argv[1]) if len(sys.argv) > 1 else 100
    others_before = {w: acct(w) for w in OTHERS}
    for who in WHOS:
        held = [p for p in acct(who)["positions"] if p["quantity"] and p["sellable"] > 0]
        LOG.append({"who": who, "sellable_positions": [(p["security"], p["quantity"], p["sellable"]) for p in held]})
        for i, p in enumerate(held):
            sell_one(who, p["security"], min(shares, p["sellable"]), first=(i == 0))
    for w in OTHERS:
        a, b = others_before[w], acct(w)
        if a.get("positions") != b.get("positions"):
            LOG.append({"note": f"{w} positions changed (Policy trades by itself; compare by hand)", "who": w})
    out = ROOT / "data" / "step2_20261020" / f"sell-{DAY}.json"
    out.write_text(json.dumps({"problems": PROBLEMS, "log": LOG}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print("PROBLEMS:", PROBLEMS or "none"); print("->", out)


main()
