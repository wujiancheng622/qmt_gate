"""Step 2: per-strategy event streams are isolated (live, simulated account).

python step2_events.py

Connects /strategy-accounts/{id}/ws for sim_grid, sim_rot and etf_probe (etf_probe places nothing),
then sim_grid and sim_rot each place a far BUY, cancel it, and buy 100 shares at the counter side.
Checks: every stream gets events for its own orders (positive), none gets another strategy's order
(remarks / securities), a wrong token is refused, and the account-wide /ws/events behaviour is reported.
"""
import asyncio, datetime, json, os, sys, time, urllib.error, urllib.request, uuid
from decimal import Decimal, ROUND_FLOOR
from pathlib import Path

import aiohttp

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("LOG_TO_FILE", "False")
from qmt_bridge.app.core.config import settings

B, WS = "http://127.0.0.1:8001", "ws://127.0.0.1:8001"
DAY = datetime.datetime.now().strftime("%Y%m%d")
OWN = {"sim_grid": ("601288.SH", "POLICY:BUY:{code}|tid={rid}", "5", True),
       "sim_rot": ("159915.SZ", "ETFS:" + DAY + ":BUY:{code}|tid={rid}", "20", False)}
WATCH = list(OWN) + ["etf_probe"]
TOK = {k: settings.SHARED_ACCOUNT_TOKENS[k] for k in WATCH}
GOT = {w: [] for w in WATCH}
PROBLEMS = []


def http(method, path, who, body=None):
    req = urllib.request.Request(B + path, method=method, headers={"x-strategy-token": TOK[who], "Content-Type": "application/json"},
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:300]


async def listen(who, stop):
    async with aiohttp.ClientSession() as s:
        async with s.ws_connect(f"{WS}/api/v1/strategy-accounts/{who}/ws", headers={"x-strategy-token": TOK[who]}) as ws:
            while not stop.is_set():
                try:
                    msg = await ws.receive(timeout=0.5)
                except asyncio.TimeoutError:
                    continue
                if msg.type == aiohttp.WSMsgType.TEXT:
                    GOT[who].append(json.loads(msg.data))
                elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                    PROBLEMS.append(f"{who} stream closed early")
                    return


def market(code):
    import urllib.parse
    def g(p):
        with urllib.request.urlopen(f"{B}/api/v1/{p}?stock_code={code}", timeout=30) as r:
            return json.loads(r.read())
    tick, inst = g("tick"), g("instrument")
    return Decimal(str(tick["lastPrice"])), Decimal(str(tick["askPrice"][0])), Decimal(str(inst["DownStopPrice"])), Decimal(str(inst["UpStopPrice"]))


def place(who, kind):
    code, remark, fee, market_style = OWN[who]
    last, ask, low, high = market(code)
    rid = f"ev-{who}-{kind}-{uuid.uuid4().hex[:8]}"
    if kind == "far":
        limit = send = str(max(low, (last * Decimal("0.95")).quantize(Decimal("0.01"), ROUND_FLOOR)))
    elif market_style:
        limit = send = "0"
    else:
        limit = send = str(min(high, ask + Decimal("0.003" if code.startswith("5") else "0.03")))
    body = {"request_id": rid, "stock_code": code, "volume": 100, "direction": 23, "limit_price": limit, "send_price": send,
            "fee_ceiling": fee, "order_remark": remark.format(code=code, rid=rid)}
    s, r = http("POST", f"/api/v1/strategy-accounts/{who}/orders", who, body)
    if s != 202:
        PROBLEMS.append(f"{who} {kind} submit: {s} {str(r)[:120]}")
        return None, body["order_remark"]
    return r["intent_id"], body["order_remark"]


def settle(who, intent, secs=90):
    end = time.time() + secs
    while time.time() < end:
        time.sleep(2)
        s, v = http("POST", f"/api/v1/strategy-accounts/{who}/orders/{intent}/refresh", who)
        if isinstance(v, dict) and v.get("state") == "DONE":
            return v
    return None


async def main():
    stop = asyncio.Event()
    tasks = [asyncio.create_task(listen(w, stop)) for w in WATCH]
    await asyncio.sleep(2)
    # wrong token and unknown strategy are refused at the handshake
    for who, token in (("sim_grid", "wrong-token"), ("nobody", TOK["sim_grid"])):
        try:
            async with aiohttp.ClientSession() as s:
                async with s.ws_connect(f"{WS}/api/v1/strategy-accounts/{who}/ws", headers={"x-strategy-token": token}) as ws:
                    msg = await ws.receive(timeout=3)
                    if msg.type == aiohttp.WSMsgType.TEXT:
                        PROBLEMS.append(f"{who}/{token[:4]} stream accepted")
        except Exception:
            pass                                        # refused: expected

    own_remarks = {w: [] for w in OWN}

    def work():
        for who in OWN:
            intent, remark = place(who, "far")
            own_remarks[who].append(remark)
            if intent:
                time.sleep(3)
                http("POST", f"/api/v1/strategy-accounts/{who}/orders/{intent}/cancel", who)
                settle(who, intent)
        for who in OWN:
            intent, remark = place(who, "fill")
            own_remarks[who].append(remark)
            if intent and not settle(who, intent):
                PROBLEMS.append(f"{who} fill order did not settle")

    await asyncio.to_thread(work)
    await asyncio.sleep(5)
    stop.set()
    await asyncio.gather(*tasks, return_exceptions=True)

    summary = {}
    for who in WATCH:
        remarks = {(e.get("data") or {}).get("order_remark") for e in GOT[who]}
        kinds = sorted({e.get("type") for e in GOT[who]})
        summary[who] = {"events": len(GOT[who]), "types": kinds, "remarks": len(remarks)}
        foreign = [r for r in remarks if r and r not in own_remarks.get(who, [])]
        if foreign:
            PROBLEMS.append(f"{who} stream carried other orders: {foreign[:3]}")
        if who in OWN and not GOT[who]:
            PROBLEMS.append(f"{who} stream received nothing for its own orders")
        if who not in OWN and GOT[who]:
            PROBLEMS.append(f"{who} (idle) stream received {len(GOT[who])} events")
    # account-wide stream: report only
    async with aiohttp.ClientSession() as s:
        try:
            async with s.ws_connect(f"{WS}/api/v1/ws/events") as ws:
                try:
                    msg = await ws.receive(timeout=2)
                    summary["global_ws"] = "open" if msg.type == aiohttp.WSMsgType.TEXT else f"closed ({msg.type.name})"
                except asyncio.TimeoutError:
                    summary["global_ws"] = "open"
        except Exception as exc:
            summary["global_ws"] = f"refused ({type(exc).__name__})"
    out = ROOT / "data" / "step2_20261020" / f"events-{datetime.datetime.now():%H%M%S}.json"
    out.write_text(json.dumps({"summary": summary, "problems": PROBLEMS, "own_remarks": own_remarks}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False), "\nPROBLEMS:", PROBLEMS or "none", "\n->", out)


asyncio.run(main())
