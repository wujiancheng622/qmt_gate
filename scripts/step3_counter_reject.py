"""E09: an order the counter itself rejects (STAR board BUY of 100 shares, minimum 200). One request, never resent.
Reports how the gateway reports it and whether the ledger stays clean (reserve released, no stuck intent)."""
import json, os, sys, time, urllib.error, urllib.request, uuid
from decimal import Decimal
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT / "src")); os.environ.setdefault("LOG_TO_FILE", "False")
from qmt_bridge.app.core.config import settings
B, WHO, CODE = "http://127.0.0.1:8001/api/v1", "sim_grid", "688009.SH"
TOK = settings.SHARED_ACCOUNT_TOKENS[WHO]
def http(m, p, body=None):
    req = urllib.request.Request(B + p, method=m, headers={"x-strategy-token": TOK, "Content-Type": "application/json"}, data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=60) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, e.read().decode("utf-8", "replace")[:400]
tick = json.load(urllib.request.urlopen(f"{B}/tick?stock_code={CODE}")); ask = Decimal(str(tick["askPrice"][0]))
before = http("GET", f"/strategy-accounts/{WHO}")[1]
rid = "s3-rej-" + uuid.uuid4().hex[:8]
body = {"request_id": rid, "stock_code": CODE, "volume": 100, "direction": 23, "limit_price": str(ask), "send_price": str(ask), "fee_ceiling": "5", "order_remark": f"POLICY:BUY:{CODE}|tid={rid}"}
s, r = http("POST", f"/strategy-accounts/{WHO}/orders", body); print("submit", s, str(r)[:300])
if s == 202:
    for i in range(30):
        time.sleep(2); s2, v = http("POST", f"/strategy-accounts/{WHO}/orders/{r['intent_id']}/refresh")
        print(i, s2, {k: v.get(k) for k in ("state", "filled", "reason", "remaining_reserve")} if isinstance(v, dict) else v)
        if isinstance(v, dict) and v.get("state") == "DONE": break
after = http("GET", f"/strategy-accounts/{WHO}")[1]
print("cash", before["accounting_cash"], "->", after["accounting_cash"], "reserved", after["reserved_cash"], "blocked", after["blocked"])
print("orders with this remark:", [(o.get("order_id"), o.get("order_status")) for o in json.load(urllib.request.urlopen(B + "/orders"))["orders"] if rid in str(o.get("order_remark", ""))])
