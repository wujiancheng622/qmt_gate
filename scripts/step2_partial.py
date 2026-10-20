"""Step 2: partial fill, then cancel the rest (broker status 53) -- needs a thin stock.

python step2_partial.py [code=000055.SZ] [shares=3000]

sim_grid BUYs more than the best ask shows, limit = best ask, so only part can fill at once and the rest rests.
The moment the ledger shows a partial fill while the order is still working, it is cancelled. Then check: filled stays,
the unfilled reserve is released, the final fee is the rule's fee on the filled amount, the position equals the fill.
If the rest fills before the cancel lands, the script says so and nothing is sent again.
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
TOKEN = settings.SHARED_ACCOUNT_TOKENS[WHO]


def http(method, path, body=None):
    req = urllib.request.Request(B + path, method=method, headers={"x-strategy-token": TOKEN, "Content-Type": "application/json"},
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:300]


def get(path):
    with urllib.request.urlopen(B + path, timeout=30) as r:
        return json.loads(r.read())


def main():
    code = sys.argv[1] if len(sys.argv) > 1 else "000055.SZ"
    shares = int(sys.argv[2]) if len(sys.argv) > 2 else 3000
    tick = get(f"/api/v1/tick?stock_code={code}")
    ask = Decimal(str(tick["askPrice"][0])).quantize(Decimal("0.01"))
    print("ask1", ask, "volume(lots)", tick["askVol"][0], "-> buying", shares, "shares at", ask)
    before = http("GET", f"/api/v1/strategy-accounts/{WHO}")[1]
    rid = f"part-{uuid.uuid4().hex[:8]}"
    body = {"request_id": rid, "stock_code": code, "volume": shares, "direction": 23, "limit_price": str(ask), "send_price": str(ask),
            "fee_ceiling": "5", "order_remark": f"POLICY:BUY:{code}|tid={rid}"}
    s, r = http("POST", f"/api/v1/strategy-accounts/{WHO}/orders", body)
    print("submit", s, str(r)[:200])
    if s != 202:
        sys.exit("not accepted; nothing sent")
    intent, canceled, log = r["intent_id"], False, []
    for _ in range(120):
        time.sleep(0.5)
        s, v = http("POST", f"/api/v1/strategy-accounts/{WHO}/orders/{intent}/refresh")
        if not isinstance(v, dict):
            continue
        log.append((v.get("state"), v.get("filled")))
        if v.get("state") == "DONE":
            break
        if v.get("filled") and 0 < v["filled"] < shares and not canceled:
            cs, cv = http("POST", f"/api/v1/strategy-accounts/{WHO}/orders/{intent}/cancel")
            print("partial seen", v["filled"], "-> cancel", cs, str(cv)[:160])
            canceled = cs in (200, 202)
    final = v if isinstance(v, dict) else {}
    c = sqlite3.connect(f"file:{settings.SHARED_ACCOUNT_DB}?mode=ro", uri=True)
    gross, filled = c.execute("select coalesce(sum(amount_cents),0), coalesce(sum(quantity),0) from fills where intent_id=?", (intent,)).fetchone()
    kids = c.execute("select * from children where intent_id=?", (intent,)).fetchall() if c.execute(
        "select name from sqlite_master where name='children'").fetchone() else []
    after = http("GET", f"/api/v1/strategy-accounts/{WHO}")[1]
    problems = []
    if final.get("state") != "DONE":
        problems.append(f"not DONE: {final.get('state')}")
    if not (0 < filled < shares):
        problems.append(f"not a partial fill (filled {filled} of {shares}) -- the cancel race could not be made")
    if filled and final.get("final_fee_cents") != fee_cents(code, "BUY", gross):
        problems.append(f"fee {final.get('final_fee_cents')} != rule {fee_cents(code, 'BUY', gross)}")
    if after.get("reserved_cash") != before.get("reserved_cash"):
        problems.append(f"reserve {before.get('reserved_cash')} -> {after.get('reserved_cash')}")
    pos = next((p["quantity"] for p in after["positions"] if p["security"] == code), 0)
    if pos != filled:
        problems.append(f"position {pos} != filled {filled}")
    out = {"code": code, "shares": shares, "filled": filled, "gross_cents": gross, "canceled": canceled, "final": final,
           "children": [list(k) for k in kids], "log": log[-12:], "problems": problems}
    path = ROOT / "data" / "step2_20261020" / f"partial-{datetime.datetime.now():%H%M%S}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print("filled", filled, "of", shares, "| state", final.get("state"), "| problems:", problems or "none", "->", path)


main()
