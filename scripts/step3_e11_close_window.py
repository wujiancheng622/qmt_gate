"""E11: what happens when a cancel is sent in the last three minutes before the close (14:57-15:00). Simulated account only.

python step3_e11_close_window.py      # start at ~14:54-14:56; one far BUY, cancel at 14:57:10, observe until 15:03
Places ONE far buy (sim_grid 601288, down-stop price, never fills), sends ONE cancel at 14:57:10 and then only refreshes.
Records the cancel reply, intent state, counter order status and write_ready/health every 5 s. Never resends, never
re-cancels. If the order is still working after 15:03 it stays overnight; clean it up next morning with expire_past_day_order.
"""
import datetime, json, os, sys, time, urllib.error, urllib.request, uuid
from decimal import Decimal
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT / "src")); os.environ.setdefault("LOG_TO_FILE", "False")
from qmt_bridge.app.core.config import settings
B, WHO, CODE = "http://127.0.0.1:8001", "sim_grid", "601288.SH"
TOK = settings.SHARED_ACCOUNT_TOKENS[WHO]
def http(m, p, body=None):
    req = urllib.request.Request(B + p, method=m, headers={"x-strategy-token": TOK, "Content-Type": "application/json"}, data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=60) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, e.read().decode("utf-8", "replace")[:300]
def at(h, m, s=0):
    t = datetime.datetime.now().replace(hour=h, minute=m, second=s, microsecond=0)
    while datetime.datetime.now() < t: time.sleep(1)
now = datetime.datetime.now(); assert (now.hour, now.minute) >= (14, 50) and now.hour < 15, "start between 14:50 and 15:00"
inst = json.load(urllib.request.urlopen(f"{B}/api/v1/instrument?stock_code={CODE}")); low = Decimal(str(inst["DownStopPrice"]))
rid = "e11-" + uuid.uuid4().hex[:8]
body = {"request_id": rid, "stock_code": CODE, "volume": 100, "direction": 23, "limit_price": str(low), "send_price": str(low), "fee_ceiling": "5", "order_remark": f"POLICY:BUY:{CODE}|tid={rid}"}
s, r = http("POST", f"/api/v1/strategy-accounts/{WHO}/orders", body); print("submit", s, str(r)[:160], flush=True); assert s == 202
intent = r["intent_id"]; LOG = []
def snap(tag):
    s, v = http("POST", f"/api/v1/strategy-accounts/{WHO}/orders/{intent}/refresh")
    h = json.load(urllib.request.urlopen(B + "/health"))
    rows = [o for o in json.load(urllib.request.urlopen(B + "/api/v1/orders"))["orders"] if rid in str(o.get("order_remark", ""))]
    a = http("GET", f"/api/v1/strategy-accounts/{WHO}")[1]
    row = {"t": datetime.datetime.now().strftime("%H:%M:%S"), "tag": tag, "state": v.get("state") if isinstance(v, dict) else str(v)[:80],
           "reason": v.get("reason") if isinstance(v, dict) else None, "counter": [(o.get("order_id"), o.get("order_status")) for o in rows],
           "write_ready": h.get("write_ready"), "block": h.get("write_block_reason"), "reserved": a.get("reserved_cash")}
    LOG.append(row); print(json.dumps(row, ensure_ascii=False), flush=True)
snap("placed"); at(14, 57, 10); snap("before_cancel")
t0 = time.time(); s, c = http("POST", f"/api/v1/strategy-accounts/{WHO}/orders/{intent}/cancel")
print("cancel reply", s, round(time.time() - t0, 2), "s", str(c)[:300], flush=True); LOG.append({"cancel": [s, str(c)[:300]]})
while datetime.datetime.now() < datetime.datetime.now().replace(hour=15, minute=3, second=0, microsecond=0):
    time.sleep(5); snap("observe")
out = ROOT / "data" / "step3_20261027"; out.mkdir(parents=True, exist_ok=True)
(out / f"e11-{datetime.datetime.now():%H%M%S}.json").write_text(json.dumps({"intent": intent, "rid": rid, "log": LOG}, ensure_ascii=False, indent=1), encoding="utf-8")
print("DONE; intent", intent, "(if still ACTIVE it stays overnight: clean up tomorrow with expire_past_day_order)")
