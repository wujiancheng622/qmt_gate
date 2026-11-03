"""Read-only smoke test of the gateway's research/query API (no orders, no tokens).

Usage: python scripts/query_smoke.py [host:port]
Prints one PASS/FAIL line per check and a summary. Exit code 1 if any check fails.
"""
import json
import sys
import time
import urllib.parse
import urllib.request

BASE = "http://" + (sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1:8001")
results = []


def get(path, **q):
    url = BASE + path + ("?" + urllib.parse.urlencode(q) if q else "")
    t = time.time()
    try:
        with urllib.request.urlopen(url, timeout=90) as r:
            return r.status, json.loads(r.read()), time.time() - t
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:200], time.time() - t
    except Exception as e:  # noqa: BLE001 - report any transport failure
        return 0, str(e)[:200], time.time() - t


def post(path, body):
    req = urllib.request.Request(BASE + path, method="POST", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read()), time.time() - t
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:200], time.time() - t
    except Exception as e:  # noqa: BLE001
        return 0, str(e)[:200], time.time() - t


def check(name, fn, ok):
    status, data, secs = fn()
    try:
        good = status == 200 and ok(data)
    except Exception:  # noqa: BLE001
        good = False
    detail = "" if good else f" -> {status} {str(data)[:160]}"
    results.append(good)
    print(f"{'PASS' if good else 'FAIL'} {name} ({secs:.1f}s){detail}", flush=True)


def bars(d, n=1):
    return isinstance(d, dict) and isinstance(d.get("bars"), list) and len(d["bars"]) >= n


check("health", lambda: get("/health"), lambda d: d.get("connected") is True)
check("tick stock", lambda: get("/api/v1/tick", stock_code="600036.SH"), lambda d: d.get("lastPrice", 0) > 0)
check("tick etf", lambda: get("/api/v1/tick", stock_code="510300.SH"), lambda d: d.get("lastPrice", 0) > 0)
check("tick shenzhen", lambda: get("/api/v1/tick", stock_code="000001.SZ"), lambda d: d.get("lastPrice", 0) > 0)
check("instrument", lambda: get("/api/v1/instrument", stock_code="600036.SH"), lambda d: d.get("UpStopPrice", 0) > 0)
check("instrument etf", lambda: get("/api/v1/instrument", stock_code="510300.SH"), lambda d: bool(d.get("InstrumentName")))
check("trading_dates", lambda: get("/api/v1/trading_dates", market="SH", start_time="20260901", end_time="20261019"),
      lambda d: len(d.get("calendar", [])) > 10)
check("trading_calendar", lambda: get("/api/v1/trading_calendar", market="SH", start_time="20261001", end_time="20261031"),
      lambda d: len(d.get("calendar", [])) > 5)
check("kline 1d count60", lambda: get("/api/v1/market_data", stock_code="600036.SH", period="1d", count=60), lambda d: bars(d, 50))
check("kline 1d none", lambda: get("/api/v1/market_data", stock_code="600036.SH", period="1d", count=60, dividend_type="none"), lambda d: bars(d, 50))
check("kline 1d back_ratio", lambda: get("/api/v1/market_data", stock_code="600036.SH", period="1d", count=60, dividend_type="back_ratio"), lambda d: bars(d, 50))
check("kline 1d 3y range", lambda: get("/api/v1/market_data", stock_code="600036.SH", period="1d", start_time="20230101", end_time="20261019", count=-1), lambda d: bars(d, 600))
check("kline 1d 10y range", lambda: get("/api/v1/market_data", stock_code="600036.SH", period="1d", start_time="20160101", end_time="20261019", count=-1), lambda d: bars(d, 2000))
check("kline etf 1d", lambda: get("/api/v1/market_data", stock_code="510300.SH", period="1d", count=250), lambda d: bars(d, 200))
check("kline 1m today", lambda: get("/api/v1/market_data", stock_code="600036.SH", period="1m", count=100), lambda d: bars(d, 50))
check("kline 5m 1 week", lambda: get("/api/v1/market_data", stock_code="600036.SH", period="5m", start_time="20261012", end_time="20261019", count=-1), lambda d: bars(d, 200))
check("kline 1m 3 days", lambda: get("/api/v1/market_data", stock_code="600036.SH", period="1m", start_time="20261015", end_time="20261019", count=-1), lambda d: bars(d, 500))
check("kline 1m 7 weeks (auto-prepare)", lambda: get("/api/v1/market_data", stock_code="600036.SH", period="1m", start_time="20260901", end_time="20261019", count=-1), lambda d: bars(d, 5000))
check("kline new listing", lambda: get("/api/v1/market_data", stock_code="688981.SH", period="1d", count=120), lambda d: bars(d, 100))
check("kline download=true", lambda: get("/api/v1/market_data", stock_code="601398.SH", period="1d", count=60, download="true"), lambda d: bars(d, 50))
check("market_data batch", lambda: post("/api/v1/market_data/batch", {"stock_list": ["600036.SH", "000001.SZ", "510300.SH"], "period": "1d", "count": 30}),
      lambda d: isinstance(d, dict) and len(d) >= 3)
check("dividends all", lambda: get("/api/v1/dividends", stock_code="600036.SH"), lambda d: len(d.get("rows", [])) > 5)
check("dividends etf", lambda: get("/api/v1/dividends", stock_code="510300.SH"), lambda d: len(d.get("rows", [])) > 0)
check("sectors", lambda: get("/api/v1/sectors"), lambda d: len(d.get("sectors", d if isinstance(d, list) else [])) > 10)
check("sector_stocks", lambda: get("/api/v1/sector_stocks", sector_name="沪深300"), lambda d: len(d.get("stocks", d if isinstance(d, list) else [])) > 100)
check("data/download", lambda: post("/api/v1/data/download?stock_code=600036.SH&period=1d&start_time=20260101&end_time=20261019", {}),
      lambda d: True)
# Financial files are configured on 8002 only. Skip them only when this port says "not configured": a broken
# directory on 8002 is also a 503 and must fail here.
fin_status = get("/api/v1/financial/status")
if fin_status[0] == 503 and "not configured" in str(fin_status[1]):
    print("SKIP financial (not configured on this port)")
elif fin_status[0] == 404:
    print("SKIP financial (this gateway runs code from before the financial routes)")
else:
    def fin_ok(d):
        t = d["tables"]["ASHAREINCOME"]
        r = dict(zip(t["columns"], t["rows"][0]))
        return (r["first_announce"] <= r["announce"] <= 20240630 and r["revenue_inc"] > 0
                and len(d["tables"]["TOP10HOLDER"]["rows"]) == 10)

    def refused(status, *_):
        return (200 if status == 422 else status), {}, 0.0

    check("financial tables", lambda: get("/api/v1/financial/tables"), lambda d: len(d["tables"]) == 8)
    check("financial status", lambda: fin_status, lambda d: d["tables"]["ASHAREINCOME"]["files"] > 5000)
    check("financial as-of", lambda: post("/api/v1/financial/query", {
        "codes": ["600519.SH"], "tables": ["ASHAREINCOME", "TOP10HOLDER"], "start_period": "20231231", "end_period": "20231231",
        "as_of": "20240630"}), fin_ok)
    check("financial unknown field is 422", lambda: refused(*post("/api/v1/financial/query", {
        "codes": ["600519.SH"], "tables": ["ASHAREINCOME"], "fields": ["no_such_field"]})), lambda d: True)

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
