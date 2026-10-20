"""Step 2: two simulated strategies (sim_grid STOCK 601288, sim_rot ETF 510050) sharing one QMT.

python step2.py <phase>      phases (each runs once; manifest step2-<phase>.json):
  working   both place far-from-market BUYs concurrently; same-security duplicate, cross-owner,
            cross-read/cancel, bad token; concurrent cancel; reserves back to 0
  fill      both buy at the counter side concurrently (sim_grid price-0 market style like Policy,
            sim_rot limit at ask+0.03 like the ETF probe); isolation vs policy/etf_probe
  sell_t1   both try to SELL today's shares: must be refused (T+1), nothing sent
  inflight  both place far BUYs, then (after the operator restarts 8001) both are refreshed and cancelled
Anything unclear stops the script: no resend.
"""
import datetime, json, sys, threading, time, urllib.parse, urllib.request, uuid
from decimal import Decimal, ROUND_FLOOR
from pathlib import Path

G = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(G / "src"))
import os
os.environ.setdefault("LOG_TO_FILE", "False")
from qmt_bridge.app.core.config import settings

B = "http://127.0.0.1:8001"
S = {"sim_grid": ("601288.SH", "POLICY:BUY:{code}|tid={rid}", "5", True),
     "sim_rot": ("510050.SH", "ETFS:{day}:BUY:{code}|tid={rid}", "20", False)}   # (code, remark, fee, market-style)
OTHERS = ("policy", "etf_probe")
TOK = {k: settings.SHARED_ACCOUNT_TOKENS[k] for k in list(S) + list(OTHERS)}
lock = threading.Lock()
TODAY = datetime.datetime.now().strftime("%Y%m%d")


def call(method, path, token=None, body=None, **q):
    url = B + path + ("?" + urllib.parse.urlencode(q) if q else "")
    h = {"Content-Type": "application/json"}
    if token:
        h["x-strategy-token"] = token
    req = urllib.request.Request(url, method=method, headers=h, data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:300]


class Log:
    def __init__(self, path):
        self.path, self.m = path, {"log": []}

    def __call__(self, who, step, **kw):
        with lock:
            self.m["log"].append({"at": datetime.datetime.now().isoformat(timespec="milliseconds"), "who": who, "step": step, **kw})
            self.path.write_text(json.dumps(self.m, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def acct(who):
    s, v = call("GET", f"/api/v1/strategy-accounts/{who}", TOK[who])
    if s != 200:
        return {"error": v}
    return {"cash": v["available_cash"], "reserved": v["reserved_cash"],
            "pos": {p["security"]: (p["quantity"], p.get("sellable")) for p in v["positions"] if p["quantity"]}}


def market(code):
    s, tick = call("GET", "/api/v1/tick", stock_code=code)
    s, inst = call("GET", "/api/v1/instrument", stock_code=code)
    return tick, inst, Decimal(str(tick["lastPrice"])), Decimal(str(tick["askPrice"][0])), Decimal(str(inst["DownStopPrice"])), Decimal(str(inst["UpStopPrice"]))


def body_for(who, phase, mode, qty=100):
    code, remark, fee, market_style = S[who]
    tick, inst, last, ask, low, high = market(code)
    rid = f"s2-{phase}-{who}-{uuid.uuid4().hex[:8]}"
    if mode == "far":
        price = max(low, (last * Decimal("0.95")).quantize(Decimal("0.01"), ROUND_FLOOR))
        send = str(price)
    elif market_style:
        price, send = Decimal("0"), "0"          # Policy style: price 0 = best opposite price
    else:
        price = min(high, ask + Decimal("0.003" if code.startswith("5") else "0.03"))
        send = str(price)
    return {"request_id": rid, "stock_code": code, "volume": qty, "direction": 23, "limit_price": str(price),
            "send_price": send, "fee_ceiling": fee,
            "order_remark": remark.format(code=code, rid=rid, day=TODAY)}


def wait(who, intent, want, log, secs=60):
    end, view = time.monotonic() + secs, None
    while time.monotonic() < end:
        time.sleep(2)
        s, view = call("POST", f"/api/v1/strategy-accounts/{who}/orders/{intent}/refresh", TOK[who])
        if isinstance(view, dict):
            log(who, "refresh", state=view.get("state"), filled=view.get("filled"), reserve=view.get("remaining_reserve"),
                children=view.get("children"), fee=view.get("fee_status"))
            if view.get("state") == want:
                return view
    return view


def both(fn):
    barrier, out = threading.Barrier(len(S)), {}
    def run(w):
        barrier.wait()
        out[w] = fn(w)
    ts = [threading.Thread(target=run, args=(w,)) for w in S]
    [t.start() for t in ts]; [t.join() for t in ts]
    return out


def submit_both(phase, mode, log):
    bodies = {w: body_for(w, phase, mode) for w in S}
    log("all", "planned", bodies=bodies)
    def go(w):
        s, r = call("POST", f"/api/v1/strategy-accounts/{w}/orders", TOK[w], bodies[w])
        log(w, "submitted", status=s, response=r)
        return s, r
    res = both(go)
    intents = {w: r["intent_id"] for w, (s, r) in res.items() if s == 202 and isinstance(r, dict) and r.get("intent_id")}
    return bodies, intents


def phase_working(log):
    problems = []
    before = {w: acct(w) for w in list(S) + list(OTHERS)}
    log("all", "before", accounts=before)
    bodies, intents = submit_both("working", "far", log)
    if set(intents) != set(S):
        sys.exit("not both accepted; stop, no resend")
    both(lambda w: wait(w, intents[w], "ACTIVE", log))
    views = {w: call("GET", f"/api/v1/strategy-accounts/{w}/orders/{intents[w]}", TOK[w])[1] for w in S}
    for w in S:
        if views[w].get("state") != "ACTIVE":
            problems.append(f"{w} not ACTIVE")
    mid = {w: acct(w) for w in list(S) + list(OTHERS)}
    log("all", "both_active", accounts=mid)
    for w in OTHERS:
        if mid[w]["reserved"] != before[w]["reserved"]:
            problems.append(f"{w} reserve changed while sim strategies were working")
    # same-security duplicate by the same strategy -> refused, not 500
    dup = body_for("sim_grid", "working", "far")
    s, r = call("POST", "/api/v1/strategy-accounts/sim_grid/orders", TOK["sim_grid"], dup)
    log("sim_grid", "same_security_duplicate", status=s, response=r)
    if s != 409 or "another unsettled intent owns this security" not in str(r):
        problems.append(f"duplicate on same security not refused cleanly: {s} {str(r)[:100]}")
    # cross-owner securities
    for who, code in (("sim_rot", S["sim_grid"][0]), ("sim_grid", S["sim_rot"][0])):
        b = body_for(who, "working", "far"); b["stock_code"] = code
        s, r = call("POST", f"/api/v1/strategy-accounts/{who}/orders", TOK[who], b)
        log(who, "cross_owner_security", status=s, response=r)
        if s != 409 or "unowned or belongs to another strategy" not in str(r):
            problems.append(f"{who} could order {code}: {s} {str(r)[:100]}")
    # cross-read/cancel and bad token
    s, v = call("GET", f"/api/v1/strategy-accounts/sim_grid/orders/{intents['sim_rot']}", TOK["sim_grid"]); log("sim_grid", "cross_read", status=s)
    if s == 200: problems.append("cross read allowed")
    s, v = call("POST", f"/api/v1/strategy-accounts/sim_rot/orders/{intents['sim_grid']}/cancel", TOK["sim_rot"]); log("sim_rot", "cross_cancel", status=s, response=v)
    if s == 200: problems.append("cross cancel allowed")
    s, v = call("GET", "/api/v1/strategy-accounts/sim_grid", "bad-token"); log("sim_grid", "bad_token", status=s)
    if s == 200: problems.append("bad token accepted")
    # concurrent cancel
    def cancel(w):
        s, c = call("POST", f"/api/v1/strategy-accounts/{w}/orders/{intents[w]}/cancel", TOK[w]); log(w, "cancel", status=s, response=c)
        return wait(w, intents[w], "DONE", log)
    done = both(cancel)
    for w in S:
        v = done[w]
        if not (isinstance(v, dict) and v.get("state") == "DONE" and v.get("filled") == 0 and v.get("remaining_reserve") == "0"):
            problems.append(f"{w} cancel not clean: {str(v)[:120]}")
    after = {w: acct(w) for w in list(S) + list(OTHERS)}
    log("all", "after", accounts=after, problems=problems)
    for w in S:
        if after[w]["reserved"] != before[w]["reserved"]:
            problems.append(f"{w} reserve not back to start: {before[w]['reserved']} -> {after[w]['reserved']}")
    return problems


def phase_fill(log):
    problems = []
    before = {w: acct(w) for w in list(S) + list(OTHERS)}
    log("all", "before", accounts=before)
    bodies, intents = submit_both("fill", "fill", log)
    if set(intents) != set(S):
        sys.exit("not both accepted; stop, no resend")
    res = both(lambda w: wait(w, intents[w], "DONE", log, 90))
    for w in S:
        v = res[w]
        if not (isinstance(v, dict) and v.get("state") == "DONE" and v.get("filled") == 100 and v.get("remaining_reserve") == "0"):
            problems.append(f"{w} not cleanly filled: {str(v)[:150]}")
    after = {w: acct(w) for w in list(S) + list(OTHERS)}
    log("all", "after", accounts=after)
    for w in S:
        code = S[w][0]
        if after[w]["pos"].get(code, (0, 0))[0] != before[w]["pos"].get(code, (0, 0))[0] + 100:
            problems.append(f"{w} position did not rise by 100")
        if after[w]["pos"].get(code, (0, 0))[1] != 0:
            problems.append(f"{w} bought shares are sellable today (T+1 violated)")
    for w in OTHERS:
        if after[w]["pos"] != before[w]["pos"]:
            problems.append(f"{w} positions changed by another strategy's trade")
    return problems


def phase_sell_t1(log):
    problems = []
    before = {w: acct(w) for w in S}
    log("all", "before", accounts=before)
    for w in S:
        code = S[w][0]
        b = body_for(w, "sell", "far"); b["direction"] = 24; b["limit_price"] = b["send_price"] = "0.01"
        b["order_remark"] = b["order_remark"].replace("BUY", "SELL")
        s, r = call("POST", f"/api/v1/strategy-accounts/{w}/orders", TOK[w], b)
        log(w, "sell_today_shares", status=s, response=r)
        if s == 202:
            problems.append(f"{w} SELL of T+1 shares was accepted")
    after = {w: acct(w) for w in S}
    log("all", "after", accounts=after)
    if after != before:
        problems.append("accounts changed by refused sells")
    return problems


def phase_inflight(log):
    problems = []
    before = {w: acct(w) for w in S}
    bodies, intents = submit_both("inflight", "far", log)
    if set(intents) != set(S):
        sys.exit("not both accepted; stop, no resend")
    res = both(lambda w: wait(w, intents[w], "ACTIVE", log))
    for w in S:
        if not (isinstance(res[w], dict) and res[w].get("state") == "ACTIVE"):
            problems.append(f"{w} not ACTIVE before restart")
    (OUT / "inflight-intents.json").write_text(json.dumps(intents), encoding="utf-8")
    log("all", "ready_for_restart", intents=intents, problems=problems)
    return problems


def phase_inflight_after(log):
    problems = []
    intents = json.loads((OUT / "inflight-intents.json").read_text(encoding="utf-8"))
    for w in S:
        s, v = call("POST", f"/api/v1/strategy-accounts/{w}/orders/{intents[w]}/refresh", TOK[w]); log(w, "refresh_after_restart", status=s, view=v)
        if not (s == 200 and v.get("state") == "ACTIVE"):
            problems.append(f"{w} not ACTIVE after restart: {s} {str(v)[:100]}")
    def cancel(w):
        s, c = call("POST", f"/api/v1/strategy-accounts/{w}/orders/{intents[w]}/cancel", TOK[w]); log(w, "cancel", status=s, response=c)
        return wait(w, intents[w], "DONE", log)
    done = both(cancel)
    for w in S:
        v = done[w]
        if not (isinstance(v, dict) and v.get("state") == "DONE" and v.get("filled") == 0 and v.get("remaining_reserve") == "0"):
            problems.append(f"{w} cancel after restart not clean: {str(v)[:120]}")
    return problems


PHASES = {"working": phase_working, "fill": phase_fill, "sell_t1": phase_sell_t1,
          "inflight": phase_inflight, "inflight_after": phase_inflight_after}

def phase_partial(log):
    """sim_grid BUY 500 of a thin stock at its ask-1 price: expect a partial fill, then cancel the rest."""
    problems = []
    code = "002215.SZ"
    tick, inst, last, ask, low, high = market(code)
    vol1 = tick["askVol"][0]
    log("sim_grid", "market", ask=str(ask), ask_vol_lots=vol1)
    before = acct("sim_grid")
    rid = f"s2-partial-{uuid.uuid4().hex[:8]}"
    body = {"request_id": rid, "stock_code": code, "volume": 500, "direction": 23, "limit_price": str(ask),
            "send_price": str(ask), "fee_ceiling": "5", "order_remark": f"POLICY:BUY:{code}|tid={rid}"}
    s, r = call("POST", "/api/v1/strategy-accounts/sim_grid/orders", TOK["sim_grid"], body)
    log("sim_grid", "submitted", status=s, response=r)
    if s != 202:
        sys.exit("not accepted; stop")
    intent = r["intent_id"]
    seen = None
    for _ in range(12):
        time.sleep(2)
        s, v = call("POST", f"/api/v1/strategy-accounts/sim_grid/orders/{intent}/refresh", TOK["sim_grid"])
        log("sim_grid", "refresh", state=v.get("state"), filled=v.get("filled"), reserve=v.get("remaining_reserve"), children=v.get("children"))
        seen = v
        if v.get("state") == "DONE" or (v.get("filled") or 0) > 0 and v.get("state") == "ACTIVE":
            break
    log("sim_grid", "observed", view=seen)
    if seen.get("state") == "ACTIVE":
        s, c = call("POST", f"/api/v1/strategy-accounts/sim_grid/orders/{intent}/cancel", TOK["sim_grid"]); log("sim_grid", "cancel", status=s, response=c)
        seen = wait("sim_grid", intent, "DONE", log)
    after = acct("sim_grid")
    log("sim_grid", "after", before=before, after=after, final=seen)
    f = seen.get("filled") if isinstance(seen, dict) else None
    if not (isinstance(seen, dict) and seen.get("state") == "DONE" and seen.get("remaining_reserve") == "0"):
        problems.append(f"not cleanly closed: {str(seen)[:150]}")
    if f is None or not (0 < f < 500):
        problems.append(f"expected a partial fill (0 < filled < 500), got {f}")
    got = after["pos"].get(code, (0, 0))[0] - before["pos"].get(code, (0, 0))[0]
    if f is not None and got != f:
        problems.append(f"ledger position rose {got} but order filled {f}")
    log("sim_grid", "verdict", filled=f, position_delta=got, problems=problems)
    return problems


PHASES["partial"] = phase_partial


def phase_partial2(log):
    """Pick, at order time, a registered thin stock (ask-1 <= 2 lots) and buy more than ask-1 at the ask-1 price."""
    problems = []
    pool = ["002215.SZ", "002614.SZ", "300205.SZ", "300101.SZ", "000048.SZ", "300226.SZ"]
    code = tick = ask = None
    for c in pool * 4:
        tk, inst, last, a, low, high = market(c)
        if tk["askVol"][0] <= 2 and 0 < a <= 20:
            code, tick, ask = c, tk, a
            break
        time.sleep(1)
    if code is None:
        sys.exit("no thin stock found right now; nothing sent")
    qty = (tick["askVol"][0] + 6) * 100
    log("sim_grid", "chosen", code=code, ask=str(ask), ask_vol_lots=tick["askVol"][0], qty=qty)
    before = acct("sim_grid")
    rid = f"s2-partial2-{uuid.uuid4().hex[:8]}"
    body = {"request_id": rid, "stock_code": code, "volume": qty, "direction": 23, "limit_price": str(ask),
            "send_price": str(ask), "fee_ceiling": "5", "order_remark": f"POLICY:BUY:{code}|tid={rid}"}
    s, r = call("POST", "/api/v1/strategy-accounts/sim_grid/orders", TOK["sim_grid"], body)
    log("sim_grid", "submitted", status=s, response=r)
    if s != 202:
        sys.exit("not accepted; stop")
    intent = r["intent_id"]
    seen = None
    for _ in range(12):
        time.sleep(2)
        s, v = call("POST", f"/api/v1/strategy-accounts/sim_grid/orders/{intent}/refresh", TOK["sim_grid"])
        log("sim_grid", "refresh", state=v.get("state"), filled=v.get("filled"), reserve=v.get("remaining_reserve"), children=v.get("children"))
        seen = v
        if v.get("state") == "DONE" or (v.get("filled") or 0) > 0 and v.get("state") == "ACTIVE":
            break
    if seen.get("state") == "ACTIVE":
        mid = acct("sim_grid")
        log("sim_grid", "partial_state", account=mid)
        s, c = call("POST", f"/api/v1/strategy-accounts/sim_grid/orders/{intent}/cancel", TOK["sim_grid"]); log("sim_grid", "cancel", status=s, response=c)
        seen = wait("sim_grid", intent, "DONE", log)
    after = acct("sim_grid")
    f = seen.get("filled") if isinstance(seen, dict) else None
    got = after["pos"].get(code, (0, 0))[0] - before["pos"].get(code, (0, 0))[0]
    if not (isinstance(seen, dict) and seen.get("state") == "DONE" and seen.get("remaining_reserve") == "0"):
        problems.append(f"not cleanly closed: {str(seen)[:150]}")
    if f is None or not (0 < f < qty):
        problems.append(f"expected a partial fill (0 < filled < {qty}), got {f}")
    if f is not None and got != f:
        problems.append(f"ledger position rose {got} but order filled {f}")
    log("sim_grid", "verdict", code=code, qty=qty, filled=f, position_delta=got, before=before, after=after, problems=problems)
    return problems


PHASES["partial2"] = phase_partial2


PHASES["partial3"] = phase_partial2


if __name__ == "__main__":  # phases are registered above
    phase = sys.argv[1]
    path = OUT / f"step2-{phase}.json"
    if path.exists():
        sys.exit(f"{phase} already ran; inspect {path}, never resend")
    s, h = call("GET", "/health")
    assert h["backend"] == "core" and h["write_ready"] is True, h
    log = Log(path)
    problems = PHASES[phase](log)
    print(json.dumps({"phase": phase, "problems": problems or "none"}, ensure_ascii=False))

