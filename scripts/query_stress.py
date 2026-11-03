"""Scale / concurrency / error-message checks for the research market service (read-only).

python scripts/query_stress.py [host:port]
"""
import concurrent.futures as cf
import json
import sys
import time
import urllib.parse
import urllib.request

BASE = "http://" + (sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1:8002")


def call(method, path, body=None, timeout=300, **q):
    url = BASE + path + ("?" + urllib.parse.urlencode(q) if q else "")
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read()), time.time() - t
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:300], time.time() - t
    except Exception as e:  # noqa: BLE001
        return 0, str(e)[:200], time.time() - t


def report(name, ok, extra=""):
    print(f"{'PASS' if ok else 'FAIL'} {name} {extra}", flush=True)
    return ok


results = []
s, d, _ = call("GET", "/api/v1/sector_stocks", sector_name="沪深300")
hs300 = d["stocks"]
results.append(report("hs300 members", len(hs300) == 300, f"n={len(hs300)}"))

# 1. 300 stocks x 10y daily, 20 per batch request
t0 = time.time(); rows = 0; bad = 0
for i in range(0, 300, 20):
    s, d, secs = call("POST", "/api/v1/market_data/batch",
                      {"stock_list": hs300[i:i + 20], "period": "1d", "start_time": "20160101", "end_time": "20261019",
                       "count": -1, "dividend_type": "front", "fill_data": False})
    if s != 200 or not isinstance(d, dict):
        bad += 1; print("  batch fail", i, s, str(d)[:150])
    else:
        rows += sum(len(v) for v in d.values())
results.append(report("300 stocks x 10y daily (batch 20)", bad == 0 and rows > 300 * 2000, f"rows={rows} bad={bad} {time.time()-t0:.1f}s"))

# 2. concurrency: 12 threads mixed queries
codes = hs300[:60]
def one(i):
    c = codes[i % len(codes)]
    kind = i % 4
    if kind == 0: return call("GET", "/api/v1/tick", stock_code=c)[0]
    if kind == 1: return call("GET", "/api/v1/market_data", stock_code=c, period="1d", count=250)[0]
    if kind == 2: return call("GET", "/api/v1/instrument", stock_code=c)[0]
    return call("GET", "/api/v1/dividends", stock_code=c)[0]
t0 = time.time()
with cf.ThreadPoolExecutor(12) as ex:
    codes_ = list(ex.map(one, range(240)))
results.append(report("240 mixed queries, 12 threads", all(c == 200 for c in codes_), f"non200={[c for c in codes_ if c != 200][:5]} {time.time()-t0:.1f}s"))

# 3. long minute windows on a fresh stock (auto-prepare, many pages)
for code, start in (("600519.SH", "20260101"), ("600519.SH", "20250101")):
    s, d, secs = call("GET", "/api/v1/market_data", stock_code=code, period="1m", start_time=start, end_time="20261019", count=-1, fill_data="false")
    n = len(d["bars"]) if s == 200 else 0
    results.append(report(f"1m {code} from {start}", s == 200 and n > 10000, f"status={s} bars={n} {secs:.1f}s {'' if s==200 else str(d)[:160]}"))

# 4. error messages must be clear, not a bare 500
cases = [
    ("bad code", dict(stock_code="ZZZZZZ", period="1d", count=10)),
    ("bad period", dict(stock_code="600036.SH", period="7m", count=10)),
    ("huge count", dict(stock_code="600036.SH", period="1d", count=999999)),
    ("bad date", dict(stock_code="600036.SH", period="1d", start_time="20269999", end_time="20261019", count=-1)),
    ("future range", dict(stock_code="600036.SH", period="1d", start_time="20270101", end_time="20271231", count=-1)),
]
for name, q in cases:
    s, d, _ = call("GET", "/api/v1/market_data", **q)
    clear = s in (200, 400, 404, 422) and not (s == 500)
    results.append(report(f"error clarity: {name}", clear, f"status={s} {str(d)[:140]}"))

# 5. financial reports (8002 only; skipped where this port says "not configured"): big full-market queries in
# parallel must leave quotes and /health responsive, queue overflow must be a clean 429, oversize a fast 422
s, d, _ = call("GET", "/api/v1/financial/status")
if (s == 503 and "not configured" in str(d)) or s == 404:
    print("SKIP financial (not configured or not deployed on this port)")
else:
    big = {"codes": "all", "tables": ["ASHAREBALANCESHEET"], "start_period": "20250101", "end_period": "20251231"}
    lat = {"tick": [], "health": []}
    stop = []

    def probe():
        while not stop:
            for k, path, q in (("tick", "/api/v1/tick", {"stock_code": "510300.SH"}), ("health", "/health", {})):
                lat[k].append(call("GET", path, timeout=30, **q)[2])
            time.sleep(0.1)

    def fin(_):
        for attempt in range(8):  # 429 = queue full; back off like the SDK does
            st, body, secs = call("POST", "/api/v1/financial/query", big)
            if st != 429:
                return st, secs
            time.sleep(2 * (attempt + 1))
        return st, secs

    with cf.ThreadPoolExecutor(1) as pe:
        pf = pe.submit(probe)
        t0 = time.time()
        with cf.ThreadPoolExecutor(5) as ex:
            got = list(ex.map(fin, range(5)))
        stop.append(1)
        pf.result()
    p95 = sorted(lat["tick"])[int(len(lat["tick"]) * 0.95)] if lat["tick"] else 99
    hmax = max(lat["health"] or [99])
    results.append(report("financial 5 full-market balance queries at once (2 run, 3 wait)",
                          all(st == 200 for st, _ in got) and p95 < 0.5 and hmax < 2,
                          f"status={[st for st, _ in got]} secs={[round(x, 1) for _, x in got]} tick p95={p95 * 1000:.0f}ms "
                          f"health max={hmax * 1000:.0f}ms {time.time() - t0:.1f}s"))
    st, body, secs = call("POST", "/api/v1/financial/query", {"codes": "all", "tables": ["TOP10HOLDER"], "start_period": "20100101"})
    results.append(report("financial oversize is 422", st == 422 and "cells" in str(body), f"status={st} {secs:.1f}s"))

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
