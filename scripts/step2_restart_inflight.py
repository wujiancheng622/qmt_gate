"""QMT restart with working orders: do the ledger and the counter still agree afterwards?

python step2_restart_inflight.py place    # sim_grid and sim_rot each leave one far BUY working (never fills)
   ... the operator fully restarts QMT (exit, log in, run the core strategy) ...
python step2_restart_inflight.py check    # remarks survive, both orders still ACTIVE, cancel is clean, reserve back to 0

Nothing is resent: `place` refuses to run twice, `check` only reads, refreshes and cancels.
"""
import json, os, sys, time, urllib.error, urllib.request, uuid, datetime
from decimal import Decimal, ROUND_FLOOR
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("LOG_TO_FILE", "False")
from qmt_bridge.app.core.config import settings

B = "http://127.0.0.1:8001"
DAY = datetime.datetime.now().strftime("%Y%m%d")
STATE = ROOT / "data" / "step2_20261020" / f"restart-inflight-{DAY}.json"
WHO = {"sim_grid": ("601288.SH", "POLICY:BUY:{code}|tid={rid}", "5"),
       "sim_rot": ("510050.SH", "ETFS:" + DAY + ":BUY:{code}|tid={rid}", "20")}
TOK = {k: settings.SHARED_ACCOUNT_TOKENS[k] for k in WHO}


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


def counter_orders():
    s, rows = http("GET", "/api/v1/orders")
    return rows if isinstance(rows, list) else rows.get("orders", [])


def place():
    if STATE.exists():
        sys.exit(f"already placed ({STATE}); never resend")
    out = {}
    for who, (code, remark, fee) in WHO.items():
        s, tick = http("GET", f"/api/v1/tick?stock_code={code}")
        s2, inst = http("GET", f"/api/v1/instrument?stock_code={code}")
        last, low = Decimal(str(tick["lastPrice"])), Decimal(str(inst["DownStopPrice"]))
        price = str(max(low, (last * Decimal("0.95")).quantize(Decimal("0.01"), ROUND_FLOOR)))
        rid = f"rst-{who}-{uuid.uuid4().hex[:8]}"
        body = {"request_id": rid, "stock_code": code, "volume": 100, "direction": 23, "limit_price": price, "send_price": price,
                "fee_ceiling": fee, "order_remark": remark.format(code=code, rid=rid)}
        s, r = http("POST", f"/api/v1/strategy-accounts/{who}/orders", who, body)
        if s != 202:
            sys.exit(f"{who} submit refused: {s} {str(r)[:200]}")
        out[who] = {"intent_id": r["intent_id"], "remark": body["order_remark"], "code": code, "price": price}
    for who, o in out.items():
        for _ in range(30):
            time.sleep(2)
            s, v = http("POST", f"/api/v1/strategy-accounts/{who}/orders/{o['intent_id']}/refresh", who)
            if isinstance(v, dict) and v.get("state") == "ACTIVE":
                break
        o["state_before"] = v.get("state") if isinstance(v, dict) else str(v)
    mine = {o["remark"] for o in out.values()}
    seen = {r.get("order_remark"): (r.get("order_id"), r.get("order_status")) for r in counter_orders() if r.get("order_remark") in mine}
    for o in out.values():
        o["counter_before"] = seen.get(o["remark"])
    STATE.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    print("READY: now restart QMT fully, then run: step2_restart_inflight.py check")


def check():
    out = json.loads(STATE.read_text(encoding="utf-8"))
    problems = []
    counter = {r.get("order_id"): r for r in counter_orders()}
    for who, o in out.items():
        before = o.get("counter_before")
        row = counter.get(before[0]) if before else None
        remark_now = (row or {}).get("order_remark")
        status_now = (row or {}).get("order_status")
        print(who, "counter after restart:", "order", before[0] if before else None, "status", status_now, "remark", repr(remark_now)[:60])
        if row is None:
            problems.append(f"{who}: counter order not found after restart")
        elif remark_now != o["remark"]:
            problems.append(f"{who}: remark after restart {remark_now!r} != {o['remark']!r}")
        s, v = http("POST", f"/api/v1/strategy-accounts/{who}/orders/{o['intent_id']}/refresh", who)
        state = v.get("state") if isinstance(v, dict) else str(v)
        print(who, "ledger intent after refresh:", state, (v or {}).get("reason") if isinstance(v, dict) else "")
        if state != "ACTIVE":
            problems.append(f"{who}: intent {state} after restart, expected ACTIVE")
    for who, o in out.items():
        s, c = http("POST", f"/api/v1/strategy-accounts/{who}/orders/{o['intent_id']}/cancel", who)
        print(who, "cancel", s, str(c)[:120])
    for who, o in out.items():
        for _ in range(40):
            time.sleep(2)
            s, v = http("POST", f"/api/v1/strategy-accounts/{who}/orders/{o['intent_id']}/refresh", who)
            if isinstance(v, dict) and v.get("state") == "DONE":
                break
        if not (isinstance(v, dict) and v.get("state") == "DONE" and v.get("filled") == 0):
            problems.append(f"{who}: not cleanly cancelled: {str(v)[:150]}")
        s, a = http("GET", f"/api/v1/strategy-accounts/{who}", who)
        if isinstance(a, dict) and a.get("reserved_cash") != "0":
            problems.append(f"{who}: reserve {a.get('reserved_cash')} after cancel")
    print("PROBLEMS:", problems or "none")


{"place": place, "check": check}[sys.argv[1]]()
