"""E11 boundary check: a normal cancel at 14:56:30 (before the 14:57 cutoff) must still succeed.
python step3_e11_boundary.py sim|real   -- places one far down-stop BUY at ~14:50:40, cancels it at 14:56:30, polls to DONE."""
import datetime, json, os, sys, time, urllib.error, urllib.request, uuid
from decimal import Decimal
from pathlib import Path
ROOT = Path("D:/src/qmt_gate"); sys.path.insert(0, str(ROOT / "src")); os.environ.setdefault("LOG_TO_FILE", "False")
mode = sys.argv[1]
if mode == "sim":
    from qmt_bridge.app.core.config import settings
    B, WHO, TOK, CODE = "http://127.0.0.1:8001/api/v1", "sim_grid", settings.SHARED_ACCOUNT_TOKENS["sim_grid"], "300101.SZ"
else:
    B, WHO, TOK, CODE = "http://127.0.0.1:8003/api/v1", "policy", (ROOT / "data/real_rw/policy-token.txt").read_text().strip(), "002014.SZ"
def http(m, p, body=None):
    req = urllib.request.Request(B + p, method=m, headers={"x-strategy-token": TOK, "Content-Type": "application/json"}, data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=60) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, e.read().decode("utf-8", "replace")[:300]
def at(h, m, s=0):
    t = datetime.datetime.now().replace(hour=h, minute=m, second=s, microsecond=0)
    while datetime.datetime.now() < t: time.sleep(1)
P = lambda *a: print(datetime.datetime.now().strftime("%H:%M:%S"), mode, *a, flush=True)
at(14, 50, 40)
low = Decimal(str(json.load(urllib.request.urlopen(f"{B}/instrument?stock_code={CODE}"))["DownStopPrice"])); assert low * 100 <= 3000
rid = "e11b-" + uuid.uuid4().hex[:8]
s, r = http("POST", f"/strategy-accounts/{WHO}/orders", {"request_id": rid, "stock_code": CODE, "volume": 100, "direction": 23, "limit_price": str(low), "send_price": str(low), "fee_ceiling": "5", "order_remark": f"POLICY:BUY:{CODE}|tid={rid}"})
P("placed", CODE, low, s); assert s == 202; iid = r["intent_id"]
for _ in range(15):
    time.sleep(2); s, v = http("POST", f"/strategy-accounts/{WHO}/orders/{iid}/refresh")
    if isinstance(v, dict) and v.get("state") == "ACTIVE": break
P("state", v.get("state"))
at(14, 56, 30)
t0 = time.time(); s, c = http("POST", f"/strategy-accounts/{WHO}/orders/{iid}/cancel"); P("cancel at 14:56:30 ->", s, round(time.time() - t0, 1), "s", str(c)[:140])
for _ in range(40):
    time.sleep(2); s, v = http("POST", f"/strategy-accounts/{WHO}/orders/{iid}/refresh")
    if isinstance(v, dict) and v.get("state") == "DONE": break
a = http("GET", f"/strategy-accounts/{WHO}")[1]
P("final", {k: v.get(k) for k in ("state", "filled", "remaining_reserve")}, "reserved", a["reserved_cash"], "blocked", a["blocked"])
h = json.load(urllib.request.urlopen(B.replace("/api/v1", "") + "/health")); P("write_ready", h["write_ready"])
