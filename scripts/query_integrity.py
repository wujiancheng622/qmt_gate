"""Data-quality checks on daily history served by the research market service (read-only).

python scripts/query_integrity.py [host:port] [sector | @codes_file] [start]
Checks per stock: sorted unique dates, OHLC sanity, no NaN/negative, trading-day gaps
against the exchange calendar (after the first bar), and front-adjust consistency
(last adjusted close == raw close when no dividend is pending).
"""
import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime

BASE = "http://" + (sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1:8002")
SECTOR = sys.argv[2] if len(sys.argv) > 2 else "沪深300"
START = sys.argv[3] if len(sys.argv) > 3 else "20160101"
END = datetime.now().strftime("%Y%m%d")


def get(path, **q):
    with urllib.request.urlopen(BASE + path + "?" + urllib.parse.urlencode(q), timeout=600) as r:
        return json.loads(r.read())


def day(ms):
    return datetime.fromtimestamp(ms / 1000).strftime("%Y%m%d")


calendar = get("/api/v1/trading_dates", market="SH", start_time=START, end_time=END)["calendar"]
cal_set = set(calendar)
codes = (open(SECTOR[1:]).read().split() if SECTOR.startswith("@")
         else get("/api/v1/sector_stocks", sector_name=SECTOR)["stocks"])
problems = {}
total_rows = 0
for i, code in enumerate(codes):
    bad = []
    try:
        raw = get("/api/v1/market_data", stock_code=code, period="1d", start_time=START, end_time=END,
                  count=-1, dividend_type="none", fill_data="false")["bars"]
        adj = get("/api/v1/market_data", stock_code=code, period="1d", start_time=START, end_time=END,
                  count=-1, dividend_type="front", fill_data="false")["bars"]
    except Exception as e:  # noqa: BLE001
        problems[code] = [f"request failed: {str(e)[:80]}"]
        continue
    total_rows += len(raw)
    if not raw:
        problems[code] = ["no bars"]
        continue
    days = [day(b["time"]) for b in raw]
    if days != sorted(set(days)):
        bad.append("dates not sorted/unique")
    outside = [d for d in days if d not in cal_set]
    if outside:
        bad.append(f"{len(outside)} bars on non-trading days e.g. {outside[:2]}")
    first = days[0]
    expected = [d for d in calendar if d >= first]
    missing = [d for d in expected if d not in set(days)]
    # suspensions are legitimate; flag only large gaps (> 20% of the span or > 60 days)
    if len(missing) > max(60, 0.2 * len(expected)):
        bad.append(f"{len(missing)}/{len(expected)} calendar days missing after {first}")
    for b in raw:
        o, h, l, c, v = (b.get(k) for k in ("open", "high", "low", "close", "volume"))
        if any(x is None or x != x for x in (o, h, l, c, v)):
            bad.append(f"NaN on {day(b['time'])}"); break
        if v < 0 or min(o, h, l, c) < 0 or (v > 0 and (h < max(o, c) - 1e-6 or l > min(o, c) + 1e-6)):
            bad.append(f"OHLC inconsistent on {day(b['time'])}"); break
    if len(raw) != len(adj):
        bad.append(f"raw/front length differ {len(raw)}/{len(adj)}")
    elif abs(raw[-1]["close"] - adj[-1]["close"]) > 0.011:
        bad.append(f"last close raw {raw[-1]['close']} != front {adj[-1]['close']}")
    # last bar should be recent
    if days[-1] < calendar[-3]:
        bad.append(f"last bar {days[-1]} older than calendar tail {calendar[-3]}")
    if bad:
        problems[code] = bad
    if (i + 1) % 50 == 0:
        print(f"... {i+1}/{len(codes)} checked", flush=True)

print(f"\n{SECTOR}: {len(codes)} stocks, {total_rows} raw rows, {len(problems)} with problems")
for code, bad in list(problems.items())[:40]:
    print(" ", code, "; ".join(bad))
sys.exit(1 if problems else 0)
