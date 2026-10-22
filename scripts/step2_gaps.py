"""Step 2 gaps on the 0.3.71 core, with the simulated strategies only (sim_grid STOCK, sim_rot ETF).

python step2_gaps.py

1. Cross-owner: sim_grid BUY Policy's 600036, sim_rot BUY 510300 (now etf_r5's) -> durable 409, nothing sent.
2. Duplicate: sim_grid far BUY 000048 (stays working), second BUY 000048 -> 409; cancel the first -> DONE, 0 filled.
3. T+1: sim_grid marketable BUY 100 601288 -> filled; SELL it right away -> refused, sellable stays 0.
4. Cancel race: sim_grid marketable BUY 100 000037 and cancel at once -> whatever the outcome, the ledger's filled
   equals the counter's traded volume and the fills, reserve back to 0, fee by the fixed rule.
Nothing is resent on an unclear result. Evidence -> data/step2_20261020/gaps-<day>.json
"""
import datetime, json, os, sqlite3, sys, time, urllib.error, urllib.request, uuid
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("LOG_TO_FILE", "False")
from qmt_bridge.app.core.config import settings
from qmt_bridge.app.services.fees import fee_cents

B = "http://127.0.0.1:8001"
DAY = datetime.datetime.now().strftime("%Y%m%d")
TOK = {k: settings.SHARED_ACCOUNT_TOKENS[k] for k in ("sim_grid", "sim_rot")}
REMARK = {"sim_grid": "POLICY:{side}:{code}|tid={rid}", "sim_rot": "ETFS:" + DAY + ":{side}:{code}|tid={rid}"}
LOG, PROBLEMS = [], []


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


def market(code):
    def g(p):
        with urllib.request.urlopen(f"{B}/api/v1/{p}?stock_code={code}", timeout=30) as r:
            return json.loads(r.read())
    t, i = g("tick"), g("instrument")
    return (Decimal(str(t["lastPrice"])), Decimal(str(t["askPrice"][0] or t["lastPrice"])),
            Decimal(str(i["UpStopPrice"])), Decimal(str(i["DownStopPrice"])))


def order(who, code, side, qty, price, fee="5"):
    rid = f"gap-{who}-{uuid.uuid4().hex[:8]}"
    body = {"request_id": rid, "stock_code": code, "volume": qty, "direction": 23 if side == "BUY" else 24,
            "limit_price": str(price), "send_price": str(price), "fee_ceiling": fee,
            "order_remark": REMARK[who].format(side=side, code=code, rid=rid)}
    return http("POST", f"/api/v1/strategy-accounts/{who}/orders", who, body)


def wait(who, intent, until=("DONE",), tries=45):
    view = None
    for _ in range(tries):
        time.sleep(2)
        s, view = http("POST", f"/api/v1/strategy-accounts/{who}/orders/{intent}/refresh", who)
        if isinstance(view, dict) and view.get("state") in until:
            break
    return view


def ledger(intent):
    c = sqlite3.connect(f"file:{settings.SHARED_ACCOUNT_DB}?mode=ro", uri=True)
    try:
        fills = c.execute("select coalesce(sum(quantity),0), coalesce(sum(amount_cents),0) from fills where intent_id=?", (intent,)).fetchone()
        kids = c.execute("select broker_order_id, status, reported_filled from children where intent_id=?", (intent,)).fetchall()
        return fills, kids
    finally:
        c.close()


def sellable(who, code):
    s, a = http("GET", f"/api/v1/strategy-accounts/{who}", who)
    p = next((p for p in a["positions"] if p["security"] == code), {"quantity": 0, "sellable": 0})
    return p["quantity"], p["sellable"], a["reserved_cash"]


def refused(tag, s, r, needle=None):
    ok = s == 409 and (needle is None or needle in str(r))
    LOG.append({"test": tag, "status": s, "response": str(r)[:200], "ok": ok})
    if not ok:
        PROBLEMS.append(f"{tag}: expected a durable 409{' with ' + needle if needle else ''}, got {s} {str(r)[:150]}")


def cross_owner():
    last, ask, up, low = market("600036.SH")
    refused("cross-owner stock", *order("sim_grid", "600036.SH", "BUY", 100, low))
    last, ask, up, low = market("510300.SH")
    refused("cross-owner ETF (etf_r5)", *order("sim_rot", "510300.SH", "BUY", 100, low, fee="20"))


def duplicate():
    last, ask, up, low = market("000048.SZ")
    far = max(low, (last * Decimal("0.95")).quantize(Decimal("0.01"), ROUND_FLOOR))
    s, r = order("sim_grid", "000048.SZ", "BUY", 100, far)
    LOG.append({"test": "duplicate: first", "status": s, "response": str(r)[:200]})
    if s != 202:
        PROBLEMS.append(f"duplicate: first BUY refused {s} {str(r)[:150]}")
        return
    first = r["intent_id"]
    wait("sim_grid", first, until=("ACTIVE", "DONE"), tries=15)
    refused("duplicate: second on same security", *order("sim_grid", "000048.SZ", "BUY", 100, far), "another unsettled intent")
    s, c = http("POST", f"/api/v1/strategy-accounts/sim_grid/orders/{first}/cancel", "sim_grid")
    view = wait("sim_grid", first)
    (filled, _), kids = ledger(first)
    LOG.append({"test": "duplicate: cancel first", "cancel": s, "state": (view or {}).get("state"), "filled": filled, "children": kids})
    if not (isinstance(view, dict) and view.get("state") == "DONE" and filled == 0):
        PROBLEMS.append(f"duplicate: first not cleanly cancelled: {str(view)[:150]}")


def t_plus_one():
    last, ask, up, low = market("601288.SH")
    px = min(up, (ask * Decimal("1.01")).quantize(Decimal("0.01"), ROUND_CEILING))
    s, r = order("sim_grid", "601288.SH", "BUY", 100, px)
    if s != 202:
        PROBLEMS.append(f"T+1: BUY refused {s} {str(r)[:150]}")
        return
    view = wait("sim_grid", r["intent_id"])
    qty, sell_ok, _ = sellable("sim_grid", "601288.SH")
    LOG.append({"test": "T+1: buy", "state": (view or {}).get("state"), "filled": (view or {}).get("filled"), "qty": qty, "sellable": sell_ok})
    if not (isinstance(view, dict) and view.get("filled") == 100) or sell_ok != 0:
        PROBLEMS.append(f"T+1: buy not filled or shares sellable today: {str(view)[:120]} sellable={sell_ok}")
        return
    refused("T+1: sell bought-today shares", *order("sim_grid", "601288.SH", "SELL", 100, low))
    if sellable("sim_grid", "601288.SH")[1] != 0:
        PROBLEMS.append("T+1: sellable changed after the refused sell")


def cancel_race():
    last, ask, up, low = market("000037.SZ")
    px = min(up, (ask * Decimal("1.01")).quantize(Decimal("0.01"), ROUND_CEILING))
    s, r = order("sim_grid", "000037.SZ", "BUY", 100, px)
    if s != 202:
        PROBLEMS.append(f"race: BUY refused {s} {str(r)[:150]}")
        return
    intent = r["intent_id"]
    cs, cr = http("POST", f"/api/v1/strategy-accounts/sim_grid/orders/{intent}/cancel", "sim_grid")
    view = wait("sim_grid", intent)
    (filled, gross), kids = ledger(intent)
    with urllib.request.urlopen(f"{B}/api/v1/orders", timeout=60) as resp:
        rows = json.loads(resp.read())
    rows = rows if isinstance(rows, list) else rows.get("orders", [])
    counter = {str(x.get("order_id")): x for x in rows}
    traded = sum(int(counter.get(str(k[0]), {}).get("traded_volume") or 0) for k in kids)
    _, _, reserved = sellable("sim_grid", "000037.SZ")
    want_fee = fee_cents("000037.SZ", "BUY", gross) if filled else 0
    LOG.append({"test": "race", "cancel": cs, "cancel_resp": str(cr)[:120], "state": (view or {}).get("state"),
                "ledger_filled": filled, "counter_traded": traded, "children": kids, "reserved": reserved,
                "fee": (view or {}).get("final_fee_cents"), "rule_fee": want_fee})
    if not (isinstance(view, dict) and view.get("state") == "DONE"):
        PROBLEMS.append(f"race: not DONE: {str(view)[:150]} (no resend)")
    elif filled != traded or (view.get("filled") != filled) or reserved != "0" or view.get("final_fee_cents") != want_fee:
        PROBLEMS.append(f"race: ledger {filled}/{view.get('filled')} vs counter {traded}, reserve {reserved}, fee {view.get('final_fee_cents')} vs {want_fee}")


if __name__ == "__main__":
    for step in (cross_owner, duplicate, t_plus_one, cancel_race):
        try:
            step()
        except Exception as exc:                                   # report, never retry an order
            PROBLEMS.append(f"{step.__name__}: {exc!r}")
    out = ROOT / "data" / "step2_20261020" / f"gaps-{DAY}.json"
    out.write_text(json.dumps({"problems": PROBLEMS, "log": LOG}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(LOG, ensure_ascii=False, indent=1, default=str)[:4000])
    print("PROBLEMS:", PROBLEMS or "none")
