import json, sys
from pathlib import Path
import numpy as np, pandas as pd
BASE = Path("/home/wjc/src/github/etf/etf_data_fetcher/data/r5_equity_20261005/ed07c46754966c7be841e968773e003bd51413bd3f8c3f11492832869a8145a4")
root = Path("/mnt/d/src/qmt_gate/data/dataset_replica_20261021/iso/out_data")
cands = [p for p in root.rglob("dataset_meta.json")]
assert len(cands) == 1, cands
NEW = cands[0].parent
print("new dataset id:", NEW.name, "\nbaseline id  :", BASE.name, "| same id:", NEW.name == BASE.name)
for name in sorted(p.name for p in BASE.glob("*.parquet")):
    a, b = pd.read_parquet(BASE / name), pd.read_parquet(NEW / name)
    key = [c for c in ("instrument_id", "trade_date", "ordinal", "event_id") if c in a.columns]
    same_shape = a.shape == b.shape and list(a.columns) == list(b.columns)
    if same_shape:
        a2 = a.sort_values(key).reset_index(drop=True) if key else a; b2 = b.sort_values(key).reset_index(drop=True) if key else b
        diffcols = []
        for c in a2.columns:
            x, y = a2[c], b2[c]
            if pd.api.types.is_numeric_dtype(x) and pd.api.types.is_numeric_dtype(y):
                ok = np.isclose(x.astype(float), y.astype(float), rtol=0, atol=1e-9, equal_nan=True).all()
            else:
                ok = (x.astype(str).values == y.astype(str).values).all()
            if not ok: diffcols.append(c)
        print(f"{name:28s} shape {a.shape} identical-shape; differing columns: {diffcols or 'none'}")
    else:
        print(f"{name:28s} baseline {a.shape} vs new {b.shape}; columns equal: {list(a.columns) == list(b.columns)}")
ma = json.loads((BASE / "dataset_meta.json").read_text()); mb = json.loads((NEW / "dataset_meta.json").read_text())
for k in sorted(set(ma) | set(mb)):
    if ma.get(k) != mb.get(k): print("meta differs:", k, "|", str(ma.get(k))[:80], "->", str(mb.get(k))[:80])
