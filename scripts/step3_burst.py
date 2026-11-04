"""Batch burst: a strategy account sends N far BUYs on N different ETFs at once, then cancels them all at once (the shape of a batch rebalance).
python step3_burst.py [workers=10] [n_codes=10] [strategy_id=etf_r5]   (the account must exist, hold cash and be allowed these ETFs)
Checks every order reaches the counter, every cancel finishes, reserve returns to 0 and the write path stays armed. Simulated only."""
import concurrent.futures as cf, datetime, json, os, sys, time, urllib.error, urllib.request, uuid
from decimal import Decimal
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT / "src")); os.environ.setdefault("LOG_TO_FILE", "False")
from qmt_bridge.app.core.config import settings
B, WHO = "http://127.0.0.1:8001", (sys.argv[3] if len(sys.argv) > 3 else "etf_r5"); TOK = settings.SHARED_ACCOUNT_TOKENS[WHO]
ALL = ["510300.SH", "510500.SH", "510050.SH", "512880.SH", "588000.SH", "159819.SZ", "159859.SZ", "159883.SZ", "159928.SZ", "159992.SZ",
       "512010.SH", "512100.SH", "512200.SH", "512400.SH", "512480.SH", "512660.SH", "512690.SH", "512800.SH", "512980.SH", "515030.SH",
       "515180.SH", "515210.SH", "515220.SH", "515650.SH", "515790.SH", "516160.SH", "516520.SH", "588200.SH", "159995.SZ", "159998.SZ"]
CODES = ALL[:int(sys.argv[2])] if len(sys.argv) > 2 else ALL[:10]
DAY = datetime.datetime.now().strftime("%Y%m%d")
BUSY = []
def http(m, p, body=None):
    req = urllib.request.Request(B + p, method=m, headers={"x-strategy-token": TOK, "Content-Type": "application/json"}, data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=90) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, (lambda t: (json.loads(t) if t.startswith("{") else t[:300]))(e.read().decode("utf-8", "replace"))
def send(code):
    inst = json.load(urllib.request.urlopen(f"{B}/api/v1/instrument?stock_code={code}")); low = str(Decimal(str(inst["DownStopPrice"])))
    rid = "burst-" + uuid.uuid4().hex[:8]
    body = {"request_id": rid, "stock_code": code, "volume": 100, "direction": 23, "limit_price": low, "send_price": low, "fee_ceiling": "20", "order_remark": f"ETFS:{DAY}:BUY:{code}|tid={rid}"}
    t0 = time.time(); busy = 0
    while True:   # 409 NOT_SUBMITTED "gateway busy": provably not sent, so retry under a NEW request_id
        s, r = http("POST", f"/api/v1/strategy-accounts/{WHO}/orders", body)
        reason = r.get("detail", {}).get("reason", "") if isinstance(r, dict) and isinstance(r.get("detail"), dict) else ""
        if not (s == 409 and "gateway busy" in reason) or busy >= 60: break
        busy += 1; time.sleep(0.5)
        rid = f"{rid.split('~')[0]}~{busy}"; body = dict(body, request_id=rid, order_remark=f"ETFS:{DAY}:BUY:{code}|tid={rid}")
    BUSY.append(busy)
    return code, s, (r.get("intent_id") if isinstance(r, dict) else None), round(time.time() - t0, 2), (r.get("detail",{}).get("reason") if isinstance(r,dict) and isinstance(r.get("detail"),dict) else str(r)[:200]) if s != 202 else ""
def settle(intent, want="ACTIVE", secs=90):
    t0 = time.time()
    while time.time() - t0 < secs:
        time.sleep(1.5); s, v = http("POST", f"/api/v1/strategy-accounts/{WHO}/orders/{intent}/refresh")
        if isinstance(v, dict) and v.get("state") == want: return want, round(time.time() - t0, 1)
    return "TIMEOUT", secs
def cancel(intent):
    t0 = time.time(); s, c = http("POST", f"/api/v1/strategy-accounts/{WHO}/orders/{intent}/cancel"); return s, round(time.time() - t0, 2)
import threading
READS, STOP = [], threading.Event()
def poller():   # what a strategy does meanwhile: read its account and a quote
    while not STOP.is_set():
        t = time.time(); http("GET", f"/api/v1/strategy-accounts/{WHO}"); urllib.request.urlopen(B + "/api/v1/tick?stock_code=510300.SH", timeout=60).read()
        READS.append(round(time.time() - t, 2)); time.sleep(0.5)
pollers = [threading.Thread(target=poller, daemon=True) for _ in range(2)]
for t in pollers: t.start()
with cf.ThreadPoolExecutor(int(sys.argv[1]) if len(sys.argv) > 1 else 10) as ex: sent = list(ex.map(send, CODES))
STOP.set()
print("reads during the send phase:", len(READS), "max s", max(READS) if READS else None, "median s", sorted(READS)[len(READS)//2] if READS else None)
for x in sent: print("send", x)
ok = [x for x in sent if x[1] == 202]
with cf.ThreadPoolExecutor(10) as ex: active = list(ex.map(lambda x: settle(x[2], "ACTIVE"), ok))
print("active:", active)
with cf.ThreadPoolExecutor(10) as ex: cancels = list(ex.map(lambda x: cancel(x[2]), ok))
print("cancel replies:", cancels)
with cf.ThreadPoolExecutor(10) as ex: done = list(ex.map(lambda x: settle(x[2], "DONE"), ok))
print("done:", done)
a = http("GET", f"/api/v1/strategy-accounts/{WHO}")[1]; h = json.load(urllib.request.urlopen(B + "/health"))
print("busy retries per order:", BUSY, "total send phase s:", round(max(x[3] for x in sent), 1))
print("reserved", a["reserved_cash"], "blocked", a["blocked"], "write_ready", h["write_ready"], h["write_block_reason"])
bad = [x for x in sent if x[1] != 202] + [d for d in done if d[0] != "DONE"]
print("PROBLEMS:", bad or ("none" if a["reserved_cash"] == "0" and h["write_ready"] else "reserve/write state wrong"))
