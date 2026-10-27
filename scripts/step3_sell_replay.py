"""Step 3 (trading day, simulated account): SH market SELL (type 14), same-request replay, zero-fill SELL cancel, lookup.

python step3_sell_replay.py

sim_grid holds 601288.SH. (A) SELL 100 at price 0 (SH peer price, type 14) -> must fill. (B) SELL 100 at a far-above limit
-> rests; sellable falls by 100; the SAME request is posted twice more -> same intent, one broker order; the intent is found
again from the list by request_id (a caller that lost the HTTP response); cancel -> zero fill, sellable restored.
Nothing is resent with a new request_id.
"""
import json, os, sys, time, urllib.error, urllib.request, uuid, datetime
from decimal import Decimal, ROUND_CEILING
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("LOG_TO_FILE", "False")
from qmt_bridge.app.core.config import settings

B, WHO, CODE = "http://127.0.0.1:8001/api/v1", "sim_grid", "601288.SH"
TOK = settings.SHARED_ACCOUNT_TOKENS[WHO]
PROBLEMS, LOG = [], []


def http(method, path, body=None, token=TOK):
    req = urllib.request.Request(B + path, method=method, headers={"x-strategy-token": token, "Content-Type": "application/json"},
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:300]


def view():
    return http("GET", f"/strategy-accounts/{WHO}")[1]


def sellable():
    return next(p["sellable"] for p in view()["positions"] if p["security"] == CODE)


def settle(intent, secs=90):
    end = time.time() + secs
    while time.time() < end:
        time.sleep(2)
        s, v = http("POST", f"/strategy-accounts/{WHO}/orders/{intent}/refresh")
        if isinstance(v, dict) and v.get("state") == "DONE":
            return v
    return None


def body(rid, limit, send):
    return {"request_id": rid, "stock_code": CODE, "volume": 100, "direction": 24, "limit_price": limit, "send_price": send,
            "fee_ceiling": "5", "order_remark": f"POLICY:SELL:{CODE}|tid={rid}"}


def check(name, ok, detail=""):
    LOG.append((name, ok, detail))
    if not ok:
        PROBLEMS.append(f"{name} {detail}")
    print(("PASS " if ok else "FAIL ") + name, detail, flush=True)


# A: SH market sell (type 14)
before = view()
s0 = sellable()
rid = f"s3-mkt-{uuid.uuid4().hex[:8]}"
s, r = http("POST", f"/strategy-accounts/{WHO}/orders", body(rid, "0", "0"))
check("E01c submit accepted", s == 202, f"{s} {str(r)[:100]}")
if s == 202:
    done = settle(r["intent_id"])
    check("E01c SH market sell filled 100", bool(done) and done.get("filled") == 100, json.dumps(done, ensure_ascii=False)[:300] if done else "no settle")
    check("E01c sellable fell by 100", sellable() == s0 - 100, f"{s0}->{sellable()}")

# B: far sell, replay, lookup, cancel
g = lambda p: json.load(urllib.request.urlopen(f"http://127.0.0.1:8001/api/v1/{p}?stock_code={CODE}", timeout=30))
tick, inst = g("tick"), g("instrument")
ask = Decimal(str(tick["askPrice"][0]))
far = min(Decimal(str(inst["UpStopPrice"])), (ask * Decimal("1.08")).quantize(Decimal("0.01"), ROUND_CEILING))
s1 = sellable()
rid = f"s3-far-{uuid.uuid4().hex[:8]}"
req = body(rid, str(far), str(far))
s, r = http("POST", f"/strategy-accounts/{WHO}/orders", req)
check("E06 far sell accepted", s == 202, f"{s} {str(r)[:100]}")
if s == 202:
    intent = r["intent_id"]
    time.sleep(3)
    check("E06 sellable reserved (-100)", sellable() == s1 - 100, f"{s1}->{sellable()}")
    again = [http("POST", f"/strategy-accounts/{WHO}/orders", req) for _ in range(2)]
    check("E07 replay returns same intent", all(x[1].get("intent_id") == intent for x in again if isinstance(x[1], dict)) and all(x[0] in (200, 202) for x in again),
          str([(x[0], (x[1].get("intent_id") if isinstance(x[1], dict) else x[1])) for x in again]))
    mine = [x for x in http("GET", f"/strategy-accounts/{WHO}/intents")[1]["intents"] if x.get("request_id") == rid]
    check("R01 lookup by request_id finds exactly one intent", len(mine) == 1 and mine[0]["intent_id"] == intent, f"{len(mine)}")
    orders = json.load(urllib.request.urlopen(B + "/orders", timeout=30))
    rows = [o for o in (orders.get("orders") if isinstance(orders, dict) else orders) if rid in str(o.get("order_remark", ""))]
    check("E07 exactly one broker order for the request", len(rows) == 1, f"{len(rows)}")
    http("POST", f"/strategy-accounts/{WHO}/orders/{intent}/cancel")
    done = settle(intent)
    check("E06 cancel -> DONE, filled 0", bool(done) and done.get("filled") == 0, json.dumps(done, ensure_ascii=False)[:300] if done else "no settle")
    check("E06 sellable restored", sellable() == s1, f"{s1}->{sellable()}")
after = view()
check("account not blocked", after["blocked"] is False and after["reserved_cash"] == "0", f"reserved={after['reserved_cash']}")
print("PROBLEMS:", PROBLEMS or "none")
out = ROOT / "data" / "step3_20261027"
out.mkdir(parents=True, exist_ok=True)
(out / f"sell_replay-{datetime.datetime.now():%H%M%S}.json").write_text(json.dumps({"log": LOG, "problems": PROBLEMS}, ensure_ascii=False, indent=1), encoding="utf-8")
