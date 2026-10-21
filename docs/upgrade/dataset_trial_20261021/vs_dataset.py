import json, sys, urllib.parse, urllib.request
from pathlib import Path
import numpy as np, pandas as pd
D = Path("/home/wjc/src/github/etf/etf_data_fetcher/data/r5_equity_20261005/ed07c46754966c7be841e968773e003bd51413bd3f8c3f11492832869a8145a4")
NEW = Path(sys.argv[1]) / "qmt"
rb = pd.read_parquet(D / "raw_bars.parquet"); fb = pd.read_parquet(D / "factor_bars.parquet"); cal = pd.read_parquet(D / "calendar.parquet")
codes = sorted(rb["instrument_id"].unique()); print("Dataset instruments:", len(codes), "raw rows", len(rb), "factor rows", len(fb))
def norm(df):
    df = df.copy(); df["trade_date"] = df["trade_date"].astype(str).str.replace("-", ""); return df
rb, fb = norm(rb), norm(fb)
mx = {}; rows = missing = 0; badcodes = set()
def upd(k, v): mx[k] = max(mx.get(k, 0.0), float(v))
for code in codes:
    r = pd.read_parquet(NEW / "daily_raw" / f"{code}.parquet"); f = pd.read_parquet(NEW / "daily_back_ratio" / f"{code}.parquet")
    a = rb[rb.instrument_id == code].merge(r, on="trade_date", how="outer", indicator=True, suffixes=("_d", "_n"))
    both = a[a["_merge"] == "both"]; missing += int((a["_merge"] != "both").sum()); rows += len(both)
    # the Dataset only keeps rows inside its own window; the replica has the full listing history
    for dc, nc in (("raw_open", "open"), ("raw_high", "high"), ("raw_low", "low"), ("raw_close", "close"), ("raw_preclose", "pre_close"), ("volume_units", "volume"), ("amount_cny", "amount"), ("source_volume", "source_volume")):
        c1, c2 = (dc + "_d", nc + "_n") if dc == nc else (dc, nc)
        d = (both[c1].astype(float) - both[c2].astype(float)).abs().max(); upd(dc, d)
        if d > 1e-9: badcodes.add(code)
    b = fb[fb.instrument_id == code].merge(f, on="trade_date", how="inner", suffixes=("_d", "_n"))
    for dc, nc in (("factor_open", "factor_open"), ("factor_high", "factor_high"), ("factor_low", "factor_low"), ("factor_close", "factor_close")):
        c1, c2 = (dc + "_d", nc + "_n") if dc == nc else (dc, nc)
        upd("back_ratio_" + dc, (b[c1].astype(float) - b[c2].astype(float)).abs().max())
print("raw rows matched:", rows, " dates present on only one side:", missing)
print("max abs diff, Dataset vs 8002:", {k: f"{v:.3g}" for k, v in mx.items()})
print("instruments with any difference:", sorted(badcodes) or "none")
# calendars from 8002
def cal8002(m):
    q = urllib.parse.urlencode(dict(market=m, start_time="20050223", end_time="20260924"))
    with urllib.request.urlopen("http://127.0.0.1:8002/api/v1/trading_dates?" + q, timeout=120) as r: return json.loads(r.read())
for m in ("SH", "SZ"):
    try:
        c = cal8002(m); dates = c if isinstance(c, list) else c.get("dates", c.get("trading_dates", c))
        got = pd.to_datetime(pd.Series(dates), unit="ms") if isinstance(dates[0], (int, float)) else pd.to_datetime(pd.Series(dates).astype(str))
        got = set(got.dt.strftime("%Y%m%d").tolist()) if hasattr(got, "dt") else set(got)
        pub = set(cal["trade_date"].astype(str).str.replace("-", ""))
        print(f"calendar {m}: 8002 {len(got)} days vs Dataset {len(pub)} days; only-8002 {len(got-pub)} only-Dataset {len(pub-got)}")
    except Exception as e:
        print("calendar", m, "ERR", repr(e)[:160])
