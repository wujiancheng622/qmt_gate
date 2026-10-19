"""Long-running soak of the research market service (read-only, low rate).

python scripts/query_soak.py [host:port] [hours] [out.csv]
Every ~4 s issues one random query (tick / daily / instrument / dividends / 5m / calendar),
and once a minute appends: time, requests, failures, p50/p95/max latency (ms), service
memory MB and handles (read via PowerShell), plus any HTTP/transport error samples.
"""
import csv
import json
import random
import subprocess
import sys
import time
import urllib.parse
import urllib.request

BASE = "http://" + (sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1:8002")
HOURS = float(sys.argv[2]) if len(sys.argv) > 2 else 10
OUT = sys.argv[3] if len(sys.argv) > 3 else "data/soak_20261019/soak.csv"
PORT = BASE.rsplit(":", 1)[1]
CODES = ["600036.SH", "000001.SZ", "300750.SZ", "600519.SH", "601318.SH", "002594.SZ", "510300.SH", "512880.SH", "159915.SZ", "688981.SH"]


def get(path, **q):
    t = time.time()
    try:
        with urllib.request.urlopen(BASE + path + "?" + urllib.parse.urlencode(q), timeout=120) as r:
            r.read()
            return r.status, (time.time() - t) * 1000
    except urllib.error.HTTPError as e:
        return e.code, (time.time() - t) * 1000
    except Exception:  # noqa: BLE001
        return 0, (time.time() - t) * 1000


def proc_stats():
    cmd = (f"$p=(Get-NetTCPConnection -LocalPort {PORT} -State Listen -EA SilentlyContinue).OwningProcess;"
           "if($p){$x=Get-Process -Id $p;\"$($x.Id),$([int]($x.WorkingSet64/1MB)),$($x.HandleCount),$($x.Threads.Count)\"}")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True, timeout=30).stdout.strip()
        pid, mb, handles, threads = out.split(",")
        return int(pid), int(mb), int(handles), int(threads)
    except Exception:  # noqa: BLE001
        return 0, 0, 0, 0


def one():
    c = random.choice(CODES)
    k = random.randrange(6)
    if k == 0: return get("/api/v1/tick", stock_code=c)
    if k == 1: return get("/api/v1/market_data", stock_code=c, period="1d", count=250)
    if k == 2: return get("/api/v1/instrument", stock_code=c)
    if k == 3: return get("/api/v1/dividends", stock_code=c)
    if k == 4: return get("/api/v1/market_data", stock_code=c, period="5m", count=48)
    return get("/api/v1/trading_calendar", market="SH", start_time="20261001", end_time="20261031")


end = time.time() + HOURS * 3600
with open(OUT, "a", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    if f.tell() == 0:
        w.writerow(["time", "requests", "failures", "p50_ms", "p95_ms", "max_ms", "pid", "mem_mb", "handles", "threads", "error_samples"])
    while time.time() < end:
        lat, fails, errs, minute_end = [], 0, [], time.time() + 60
        while time.time() < minute_end:
            status, ms = one()
            lat.append(ms)
            if status != 200:
                fails += 1
                if len(errs) < 3:
                    errs.append(str(status))
            time.sleep(4)
        lat.sort()
        pid, mb, handles, threads = proc_stats()
        w.writerow([time.strftime("%Y-%m-%d %H:%M:%S"), len(lat), fails, int(lat[len(lat) // 2]),
                    int(lat[int(len(lat) * 0.95) - 1]), int(lat[-1]), pid, mb, handles, threads, "|".join(errs)])
        f.flush()
