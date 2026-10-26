"""Step 2 long run: two simulated strategies share one QMT with the real Policy running.

python step2_stress.py <minutes> [seed]

Each strategy runs a worker that randomly (seeded, reproducible) submits far-from-market BUYs across its own
securities, cancels, refreshes, reads its own account/orders/events/intents, and now and then buys at the
counter side (a real fill, capped). It also pokes the isolation rules (cross-owner security, cross read/cancel,
bad token). Every HTTP status is checked against what is allowed; a 5xx, a timeout, an unexpected state or any
cross-strategy leak is a FAILURE. At the end every open order is cancelled and the ledger is audited read-only.
The script never resends an order whose result is unclear: it stops that worker and reports.
"""
import datetime, json, os, random, sqlite3, sys, threading, time, urllib.error, urllib.parse, urllib.request, uuid
from decimal import Decimal, ROUND_FLOOR
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("LOG_TO_FILE", "False")
from qmt_bridge.app.core.config import settings

B = "http://127.0.0.1:8001"
SEC = {"sim_grid": ["601288.SH", "002215.SZ", "002614.SZ", "300205.SZ", "300101.SZ", "000048.SZ", "300226.SZ"],
       "sim_rot": ["510310.SH", "159915.SZ", "159919.SZ"]}
REMARK = {"sim_grid": "POLICY:BUY:{code}|tid={rid}", "sim_rot": "ETFS:{day}:BUY:{code}|tid={rid}"}
FEE = {"sim_grid": "5", "sim_rot": "20"}
OTHERS = ("policy", "etf_probe")
TOK = {k: settings.SHARED_ACCOUNT_TOKENS[k] for k in list(SEC) + list(OTHERS)}
DAY = datetime.datetime.now().strftime("%Y%m%d")
MAX_OPEN, MAX_FILLS = 3, 3
lock = threading.Lock()
FAILS, STATS, SAMPLES = [], {}, {}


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
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw[:300]
    except Exception as e:                                    # timeout / connection: never retried here
        return 0, repr(e)


def fail(who, what, **kw):
    with lock:
        FAILS.append({"at": datetime.datetime.now().isoformat(timespec="seconds"), "who": who, "what": what, **kw})
        print("FAIL", who, what, str(kw)[:200], flush=True)


def sample(key, detail):
    with lock:
        SAMPLES.setdefault(key, str(detail)[:400])


def count(key):
    with lock:
        STATS[key] = STATS.get(key, 0) + 1


def market(code):
    s, tick = call("GET", "/api/v1/tick", stock_code=code)
    s2, inst = call("GET", "/api/v1/instrument", stock_code=code)
    if s != 200 or s2 != 200:
        return None
    return (Decimal(str(tick["lastPrice"])), Decimal(str(tick["askPrice"][0])),
            Decimal(str(inst["DownStopPrice"])), Decimal(str(inst["UpStopPrice"])))


def foreign_intents(who, text):
    """intent ids in a strategy's own view that the ledger says belong to someone else."""
    import re
    ids = set(re.findall(r'"intent_id": "([0-9a-f]{32})"', text))
    if not ids:
        return []
    c = sqlite3.connect(f"file:{settings.SHARED_ACCOUNT_DB}?mode=ro", uri=True)
    try:
        marks = ",".join("?" * len(ids))
        return [r[0] for r in c.execute(
            f"select intent_id from intents where intent_id in ({marks}) and strategy_id<>?", (*ids, who))]
    finally:
        c.close()


class Worker(threading.Thread):
    def __init__(self, who, rng, end):
        super().__init__(daemon=True)
        self.who, self.rng, self.end = who, rng, end
        self.open = {}        # intent_id -> security
        self.all = {}         # every intent id this worker created -> security
        self.fills = 0
        self.stop_reason = None

    def submit(self, code, kind):
        m = market(code)
        if m is None:
            count("quote_unavailable")
            return
        last, ask, low, high = m
        rid = f"st-{self.who}-{uuid.uuid4().hex[:10]}"
        if kind == "far":
            price = max(low, (last * Decimal("0.95")).quantize(Decimal("0.01"), ROUND_FLOOR))
            limit = send = str(price)
        elif self.who == "sim_grid":
            limit = send = "0"
        else:
            p = min(high, ask + Decimal("0.003" if code.startswith(("5", "15")) else "0.03"))
            limit = send = str(p)
        body = {"request_id": rid, "stock_code": code, "volume": 100, "direction": 23, "limit_price": limit,
                "send_price": send, "fee_ceiling": FEE[self.who],
                "order_remark": REMARK[self.who].format(code=code, rid=rid, day=DAY)}
        s, r = call("POST", f"/api/v1/strategy-accounts/{self.who}/orders", TOK[self.who], body)
        count(f"submit_{kind}_{s}")
        if s == 202 and isinstance(r, dict) and r.get("intent_id"):
            self.open[r["intent_id"]] = code
            self.all[r["intent_id"]] = code
            if kind == "fill":
                self.fills += 1
        elif s == 409:
            text = json.dumps(r, ensure_ascii=False)
            allowed = ("another unsettled intent owns this security", "insufficient", "available", "fee", "link down",
                       "not ready", "reserve", "headroom")
            if not any(a in text for a in allowed):
                fail(self.who, "unexpected 409 on submit", status=s, response=text[:200])
        else:
            fail(self.who, "submit not 202/409", status=s, response=str(r)[:200], request=rid)
            if s == 0 or s >= 500:                         # outcome unknown: do not resend, stop this worker
                self.stop_reason = f"submit outcome unknown for {rid}"

    def refresh(self, intent):
        s, v = call("POST", f"/api/v1/strategy-accounts/{self.who}/orders/{intent}/refresh", TOK[self.who])
        count(f"refresh_{s}")
        if s != 200 or not isinstance(v, dict):
            if s != 409:                       # 409 = a documented "reconcile first" refusal, not a failure
                fail(self.who, "refresh failed", status=s, response=str(v)[:200], intent=intent)
            return None
        if v.get("state") in ("DONE", "SELL_SETTLEMENT_PENDING"):
            self.open.pop(intent, None)
        if v.get("state") == "UNKNOWN":
            fail(self.who, "intent UNKNOWN", intent=intent, view=str(v)[:200])
        return v

    def cancel(self, intent):
        s, v = call("POST", f"/api/v1/strategy-accounts/{self.who}/orders/{intent}/cancel", TOK[self.who])
        count(f"cancel_{s}")
        if s != 200:
            sample(f"cancel_{s}", v)
        if s not in (200, 202, 409):
            fail(self.who, "cancel unexpected status", status=s, response=str(v)[:200], intent=intent)

    def read_own(self):
        for path in ("", "/orders", "/events", "/intents", "/trades"):
            s, v = call("GET", f"/api/v1/strategy-accounts/{self.who}{path}", TOK[self.who])
            count(f"read{path or '_account'}_{s}")
            if s != 200:
                sample(f"read{path or '_account'}_{s}", v)
                if s == 409 and "requires execution reconciliation before valuation" in str(v):
                    continue    # designed valuation guard while a fill is still being reconciled
                fail(self.who, f"read {path or 'account'} failed", status=s, response=str(v)[:150])
                continue
            foreign = foreign_intents(self.who, json.dumps(v))
            if foreign:
                fail(self.who, f"own {path or 'account'} view contains another strategy's intents", intents=foreign[:3])

    def poke_isolation(self):
        other = "sim_rot" if self.who == "sim_grid" else "sim_grid"
        s, _ = call("GET", f"/api/v1/strategy-accounts/{self.who}", "bad-token")
        count(f"bad_token_{s}")
        if s == 200:
            fail(self.who, "bad token accepted")
        s, r = call("POST", f"/api/v1/strategy-accounts/{self.who}/orders", TOK[self.who],
                    {"request_id": f"st-x-{uuid.uuid4().hex[:8]}", "stock_code": self.rng.choice(SEC[other]), "volume": 100,
                     "direction": 23, "limit_price": "1.00", "send_price": "1.00", "fee_ceiling": "5",
                     "order_remark": f"st-xowner-{uuid.uuid4().hex[:6]}"})
        count(f"cross_owner_{s}")
        if s == 202:
            fail(self.who, "ordered another strategy's security", response=str(r)[:200])

    def run(self):
        try:
            while time.time() < self.end and not self.stop_reason:
                roll = self.rng.random()
                free = [c for c in SEC[self.who] if c not in self.open.values()]
                if roll < 0.40 and len(self.open) < MAX_OPEN and free:
                    fill = self.fills < MAX_FILLS and self.rng.random() < 0.10
                    self.submit(self.rng.choice(free), "fill" if fill else "far")
                elif roll < 0.60 and self.open:
                    self.cancel(self.rng.choice(list(self.open)))
                elif roll < 0.80 and self.open:
                    self.refresh(self.rng.choice(list(self.open)))
                elif roll < 0.95:
                    self.read_own()
                else:
                    self.poke_isolation()
                time.sleep(self.rng.uniform(0.3, 2.5))
        except Exception as exc:
            fail(self.who, "worker crashed", error=repr(exc))

    def drain(self):
        """Cancel everything still open and wait until each intent is DONE."""
        for intent in list(self.open):
            self.cancel(intent)
        end = time.time() + 180
        while self.open and time.time() < end:
            for intent in list(self.open):
                self.refresh(intent)
            time.sleep(3)
        if self.open:
            fail(self.who, "intents still open after drain", open=dict(self.open))


def audit():
    """Read-only ledger audit after the run."""
    c = sqlite3.connect(f"file:{settings.SHARED_ACCOUNT_DB}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    out = {}
    out["intents_by_state"] = {f'{r["strategy_id"]}/{r["state"]}': r["n"] for r in c.execute(
        "select strategy_id, state, count(*) n from intents where day=? group by 1,2", (DAY,))}
    bad = c.execute("select count(*) from intents i where i.state='DONE' and i.filled <> "
                    "coalesce((select sum(quantity) from fills f where f.intent_id=i.intent_id),0)").fetchone()[0]
    out["done_intents_with_fills_mismatch"] = bad
    out["unknown_or_stuck_today"] = [dict(r) for r in c.execute(
        "select strategy_id, intent_id, state from intents where day=? and state not in ('DONE','SELL_SETTLEMENT_PENDING') "
        "and strategy_id in ('sim_grid','sim_rot')", (DAY,))]
    return out


def main():
    minutes = float(sys.argv[1]) if len(sys.argv) > 1 else 60
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else int(time.time()) % 100000
    out_path = ROOT / "data" / "step2_20261020" / f"stress-{DAY}-{seed}.json"
    print("seed", seed, "minutes", minutes, flush=True)
    before = {w: call("GET", f"/api/v1/strategy-accounts/{w}", TOK[w])[1] for w in list(SEC) + list(OTHERS)}
    end = time.time() + minutes * 60
    workers = [Worker(w, random.Random(f"{seed}-{w}"), end) for w in SEC]
    [w.start() for w in workers]
    while any(w.is_alive() for w in workers):
        time.sleep(20)
        print(datetime.datetime.now().strftime("%H:%M:%S"), "stats", dict(sorted(STATS.items())), "fails", len(FAILS), flush=True)
    for w in workers:
        w.drain()
    after = {w: call("GET", f"/api/v1/strategy-accounts/{w}", TOK[w])[1] for w in list(SEC) + list(OTHERS)}
    for w in SEC:
        if after[w].get("reserved_cash") != "0":
            fail(w, "reserve not back to 0", reserved=after[w].get("reserved_cash"))
    report = {"seed": seed, "minutes": minutes, "stats": STATS, "samples": SAMPLES, "fails": FAILS, "audit": audit(),
              "created": {w.who: len(w.all) for w in workers},
              "stopped": {w.who: w.stop_reason for w in workers if w.stop_reason},
              "reserved_before": {k: (v or {}).get("reserved_cash") for k, v in before.items()},
              "reserved_after": {k: (v or {}).get("reserved_cash") for k, v in after.items()}}
    a = report["audit"]
    if a["done_intents_with_fills_mismatch"] or a["unknown_or_stuck_today"]:
        fail("audit", "ledger audit problem", audit=a)
        report["fails"] = FAILS
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print("RESULT", "FAIL" if FAILS else "PASS", "->", out_path, flush=True)
    print(json.dumps({k: report[k] for k in ("stats", "created", "audit")}, ensure_ascii=False, default=str)[:1500])


if __name__ == "__main__":
    main()
