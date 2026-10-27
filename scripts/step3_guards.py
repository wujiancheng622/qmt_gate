"""Gateway guard checks that must be REFUSED without a broker order (or leave one resting that is cancelled at once).

python step3_guards.py sim     # 8001, strategy sim_grid
python step3_guards.py real    # 8003, strategy policy (real account; every case is a refusal test, prices far from market)
Cases: legacy account-wide POST /orders and DELETE /orders/{id} are disabled; same request_id with another body; same
order_remark with another request_id; price outside the band; unknown code; volume not a lot; oversell; overspend; cancel of a
filled intent. Prints status codes and reasons; flags anything that was ACCEPTED unexpectedly and cancels it.
"""
import json, os, sys, time, urllib.error, urllib.request, uuid
from decimal import Decimal
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT / "src")); os.environ.setdefault("LOG_TO_FILE", "False")
mode = sys.argv[1]
if mode == "sim":
    from qmt_bridge.app.core.config import settings
    B, WHO, TOK, CODE = "http://127.0.0.1:8001/api/v1", "sim_grid", settings.SHARED_ACCOUNT_TOKENS["sim_grid"], "601288.SH"
else:
    B, WHO, TOK, CODE = "http://127.0.0.1:8003/api/v1", "policy", (ROOT / "data/real_rw/policy-token.txt").read_text().strip(), "601288.SH"
PROBLEMS = []
def http(m, p, body=None, tok=True):
    h = {"Content-Type": "application/json"}
    if tok: h["x-strategy-token"] = TOK
    req = urllib.request.Request(B + p, method=m, headers=h, data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=60) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        t = e.read().decode("utf-8", "replace")
        try: return e.code, json.loads(t)
        except Exception: return e.code, t[:300]
def reason(r): return (r.get("detail", r).get("reason") if isinstance(r, dict) and isinstance(r.get("detail", r), dict) else (r.get("detail") if isinstance(r, dict) else str(r)))
def expect(name, got, want_codes, r):
    ok = got in want_codes; print(("PASS " if ok else "FAIL ") + name, got, str(reason(r))[:110]); 
    if not ok: PROBLEMS.append(f"{name}: {got} {str(r)[:150]}")
g = lambda p: json.load(urllib.request.urlopen(f"{B}/{p}?stock_code={CODE}", timeout=30))
inst = g("instrument"); up, low = Decimal(str(inst["UpStopPrice"])), Decimal(str(inst["DownStopPrice"]))
def body(rid, **kw):
    b = {"request_id": rid, "stock_code": CODE, "volume": 100, "direction": 23, "limit_price": str(low), "send_price": str(low), "fee_ceiling": "5", "order_remark": f"POLICY:BUY:{CODE}|tid={rid}"}
    b.update(kw); return b
def post(b): return http("POST", f"/strategy-accounts/{WHO}/orders", b)
def unexpected(r):
    if isinstance(r, dict) and r.get("intent_id") and r.get("status") != "NOT_SUBMITTED":
        PROBLEMS.append("order was accepted: " + r["intent_id"]); http("POST", f"/strategy-accounts/{WHO}/orders/{r['intent_id']}/cancel"); print("   !! cancelled unexpected intent", r["intent_id"])
before = {o.get("order_remark") for o in http("GET", "/orders")[1]["orders"]}
# legacy account-wide paths
s, r = http("POST", "/orders", {"stock_code": CODE, "volume": 100, "price": float(low), "direction": 23, "order_remark": "legacy-guard-test"}, tok=False)
expect("legacy POST /orders disabled", s, (409,), r)
s, r = http("DELETE", "/orders/1", tok=False); expect("legacy DELETE /orders/{id} disabled", s, (409,), r)
# identity / replay conflicts: reuse the newest DONE intent of this strategy
import sqlite3
db = sqlite3.connect("file:" + str(ROOT / ("data/shared_account.sqlite3" if mode == "sim" else "data/real_rw/shared_account.sqlite3")) + "?mode=ro", uri=True)
done = db.execute("select intent_id, request_body from intents where state='DONE' and filled>0 and strategy_id=? order by created_at desc limit 1", (WHO,)).fetchall()
db.close()
if done:
    d = {"intent_id": done[0][0]}; sub = json.loads(json.loads(done[0][1])["submission"])
    rid0 = [x for x in [sub[6].split("tid=")[-1]]][0]
    rb = {"request_id": rid0, "stock_code": sub[0], "volume": sub[1], "direction": sub[2], "limit_price": sub[3], "send_price": sub[4], "fee_ceiling": sub[5], "order_remark": sub[6]}
    s, r = post(dict(rb, volume=rb["volume"] + 100)); expect("same request_id, different body refused", s, (409, 422), r); unexpected(r)
    s, r = post(body("g-" + uuid.uuid4().hex[:8], order_remark=rb["order_remark"])); expect("same order_remark, new request_id refused", s, (409,), r); unexpected(r)
    s, r = http("POST", f"/strategy-accounts/{WHO}/orders/{d['intent_id']}/cancel"); expect("cancel of a filled intent is clean (no 5xx)", s, (200, 409), r)
else: print("SKIP replay/remark/cancel-filled: no filled intent for this strategy")
s, r = post(body("g-" + uuid.uuid4().hex[:8], limit_price=str(up + Decimal("0.5")), send_price=str(up + Decimal("0.5")))); expect("price above the band refused", s, (409, 422), r); unexpected(r)
s, r = post(body("g-" + uuid.uuid4().hex[:8], stock_code="999999.SH", order_remark="x")); expect("unknown code refused", s, (404, 409, 422), r); unexpected(r)
if mode == "sim":   # on the real account an accepted odd lot would reach the exchange; the gap is shown on the simulated one
    s, r = post(body("g-" + uuid.uuid4().hex[:8], volume=150)); expect("volume not a lot (150) refused", s, (409, 422), r); unexpected(r)
s, r = post(body("g-" + uuid.uuid4().hex[:8], direction=24, volume=100000)); expect("oversell refused", s, (409,), r); unexpected(r)
s, r = post(body("g-" + uuid.uuid4().hex[:8], volume=100000)); expect("overspend refused", s, (409,), r); unexpected(r)
s, r = http("POST", f"/strategy-accounts/{WHO}/orders", body("g-" + uuid.uuid4().hex[:8]), tok=False); expect("missing token refused", s, (403, 422), r)
after = {o.get("order_remark") for o in http("GET", "/orders")[1]["orders"]}
print("new counter orders created by the refusal cases:", sorted(x for x in after - before if x))
print("PROBLEMS:", PROBLEMS or "none")
