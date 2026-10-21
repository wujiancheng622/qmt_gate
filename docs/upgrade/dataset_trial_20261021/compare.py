import json, sys
from pathlib import Path
import numpy as np
import pandas as pd

ORIG = Path("/home/wjc/src/github/etf/etf_data_fetcher/data/source_snapshots/r5_data_20260924_final_v2/qmt")
NEW = Path(sys.argv[1]) / "qmt"
codes = sorted(p.stem for p in (ORIG / "daily_raw").glob("*.parquet"))
print("symbols in original:", len(codes), "in replica:", len(list((NEW / "daily_raw").glob("*.parquet"))))


def load(base, folder, code):
    f = base / folder / f"{code}.parquet"
    return pd.read_parquet(f) if f.exists() else None


report = {}
for folder in ("daily_raw", "daily_back_ratio", "dividends"):
    exact = diff = missing = 0
    worst = []
    for code in codes:
        a, b = load(ORIG, folder, code), load(NEW, folder, code)
        if a is None or b is None:
            missing += 1; worst.append((code, "MISSING " + ("orig" if a is None else "new"))); continue
        a = a.reset_index(drop=True); b = b.reset_index(drop=True)
        if list(a.columns) != list(b.columns) or len(a) != len(b):
            diff += 1; worst.append((code, f"shape {a.shape} vs {b.shape}", list(a.columns) == list(b.columns))); continue
        same = True; badcols = []
        for col in a.columns:
            x, y = a[col], b[col]
            if pd.api.types.is_numeric_dtype(x) and pd.api.types.is_numeric_dtype(y):
                eq = (x.values == y.values) | (np.isnan(x.values.astype(float)) & np.isnan(y.values.astype(float)))
            else:
                eq = (x.astype(str).values == y.astype(str).values)
            if not eq.all():
                same = False; badcols.append((col, int((~eq).sum())))
        if same: exact += 1
        else:
            diff += 1; worst.append((code, badcols[:4]))
    report[folder] = dict(identical=exact, different=diff, missing=missing)
    print(f"[{folder}] identical {exact} / different {diff} / missing {missing}")
    for w in worst[:8]: print("   ", w)

# instrument details: compare stable fields
keep = ("InstrumentID", "ExchangeID", "InstrumentName", "PriceTick", "OpenDate", "ExpireDate", "FloatVolume", "TotalVolume", "UpStopPrice", "DownStopPrice", "PreClose")
dd = 0
for code in codes:
    fa, fb = ORIG / "instrument_details" / f"{code}.json", NEW / "instrument_details" / f"{code}.json"
    if not fb.exists():
        dd += 1; continue
    a, b = json.loads(fa.read_text(encoding="utf-8")), json.loads(fb.read_text(encoding="utf-8"))
    d = {k: (a.get(k), b.get(k)) for k in keep if a.get(k) != b.get(k)}
    if d:
        dd += 1
        if dd <= 6: print("   instrument", code, d)
print("[instrument_details] with differences in stable fields:", dd, "of", len(codes))

io = pd.read_parquet(ORIG / "instruments.parquet"); inew = pd.read_parquet(NEW / "instruments.parquet") if (NEW / "instruments.parquet").exists() else None
print("[instruments.parquet] new exists:", inew is not None)
if inew is not None:
    m = io.merge(inew, on="instrument_id", suffixes=("_o", "_n"))
    for col in ("name", "list_date", "price_tick"):
        if col + "_o" in m: print("   ", col, "different rows:", int((m[col + "_o"].astype(str) != m[col + "_n"].astype(str)).sum()))
json.dump(report, open(Path(sys.argv[1]) / "compare_summary.json", "w"), indent=1)
