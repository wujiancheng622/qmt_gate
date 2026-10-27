"""Orders outside the verified trading session must be refused as NOT_SUBMITTED (run after 15:05, before 09:25, or 11:31-12:59).
python step3_offhours.py     # one far BUY refusal check each on the simulated (8001) and real (8003) gateways; cancels anything accepted"""
import json, os, sys, urllib.error, urllib.request, uuid
from decimal import Decimal
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT / "src")); os.environ.setdefault("LOG_TO_FILE", "False")
from qmt_bridge.app.core.config import settings
T = [("sim", "http://127.0.0.1:8001/api/v1", "sim_grid", settings.SHARED_ACCOUNT_TOKENS["sim_grid"]),
     ("real", "http://127.0.0.1:8003/api/v1", "policy", (ROOT / "data/real_rw/policy-token.txt").read_text().strip())]
import datetime
n = datetime.datetime.now(); hm = n.hour * 100 + n.minute
if n.weekday() < 5 and (930 <= hm < 1130 or 1300 <= hm < 1500):
    sys.exit("inside the trading session: this check only runs outside it")
CODE = "601288.SH"; bad = []
for name, B, who, tok in T:
    def http(m, p, body=None):
        req = urllib.request.Request(B + p, method=m, headers={"x-strategy-token": tok, "Content-Type": "application/json"}, data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(req, timeout=60) as r: return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e: return e.code, json.loads(e.read().decode("utf-8", "replace") or "{}")
    low = str(Decimal(str(json.load(urllib.request.urlopen(f"{B}/instrument?stock_code={CODE}"))["DownStopPrice"])))
    rid = "off-" + uuid.uuid4().hex[:8]
    s, r = http("POST", f"/strategy-accounts/{who}/orders", {"request_id": rid, "stock_code": CODE, "volume": 100, "direction": 23, "limit_price": low, "send_price": low, "fee_ceiling": "5", "order_remark": f"POLICY:BUY:{CODE}|tid={rid}"})
    d = r.get("detail", r) if isinstance(r, dict) else r
    print(name, s, d.get("submission_outcome") if isinstance(d, dict) else "", str(d.get("reason") if isinstance(d, dict) else d)[:100])
    if s == 202:
        bad.append(name); http("POST", f"/strategy-accounts/{who}/orders/{r['intent_id']}/cancel"); print("  !! accepted off-hours; cancel sent")
print("PROBLEMS:", bad or "none")
