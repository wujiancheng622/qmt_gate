import json, urllib.parse, urllib.request, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
import numpy as np, pandas as pd
ORIG = Path("/home/wjc/src/github/etf/etf_data_fetcher/data/source_snapshots/r5_data_20260924_final_v2")
SH = timezone(timedelta(hours=8))
def api(**q):
    with urllib.request.urlopen("http://127.0.0.1:8002/api/v1/market_data?" + urllib.parse.urlencode(q), timeout=600) as r: return json.loads(r.read())
codes = sorted(p.stem for p in (ORIG/"qmt"/"daily_raw").glob("*.parquet"))
tot = {"rows": 0, "missing_dates": 0, "extra_dates": 0}; worst = {}; bad_codes = []
t0 = time.time()
for code in codes:
    o = pd.read_parquet(ORIG/"qmt"/"daily_raw"/f"{code}.parquet")
    start = str(o["trade_date"].min())
    bars = api(stock_code=code, period="1d", start_time=start, end_time="20260924", count=-1, dividend_type="none", fill_data="false")["bars"]
    n = pd.DataFrame(bars)
    n = n.rename(columns={"preClose": "pre_close"})
    n["trade_date"] = [datetime.fromtimestamp(t/1000, SH).strftime("%Y%m%d") for t in n["time"]]
    m = o.merge(n, on="trade_date", how="outer", suffixes=("_o", "_n"), indicator=True)
    tot["rows"] += len(o); tot["missing_dates"] += int((m["_merge"] == "left_only").sum()); tot["extra_dates"] += int((m["_merge"] == "right_only").sum())
    both = m[m["_merge"] == "both"]
    if "volume" not in both and "volume_n" in both: both = both.rename(columns={"volume_n": "volume"})
    code_bad = False
    for col in ("open", "high", "low", "close", "pre_close", "amount"):
        if col + "_n" not in both: worst[col + "_MISSING_IN_API"] = 1; continue
        x = both[col + "_o"].astype(float); y = both[col + "_n"].astype(float)
        d = (x - y).abs().max() if len(both) else 0.0
        worst[col] = max(worst.get(col, 0.0), float(d))
        if d > 1e-9: code_bad = True
    vd = (both["source_volume"].astype(float) - both["volume"].astype(float)).abs().max() if len(both) else 0.0
    worst["volume(lots)"] = max(worst.get("volume(lots)", 0.0), float(vd))
    if code_bad: bad_codes.append(code)
print(f"{len(codes)} ETFs, {tot['rows']} original rows, API rows missing {tot['missing_dates']}, extra {tot['extra_dates']}, {time.time()-t0:.0f}s")
print("max abs difference API(8002) vs published snapshot:", {k: f"{v:.3g}" for k, v in worst.items()})
print("codes with any |diff| > 1e-9 in price/amount columns:", bad_codes)
