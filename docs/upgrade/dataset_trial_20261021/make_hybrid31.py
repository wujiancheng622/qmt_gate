"""Compose a 31-symbol source snapshot: original Tushare tables/calendars + the QMT tables fetched through 8002."""
import json, shutil, sys
from pathlib import Path
sys.path.insert(0, "/home/wjc/src/github/etf/src")
from r5.universe.pool import POOL
R = Path("/mnt/d/src/qmt_gate/data/dataset_replica_20261021")
ORIG = Path("/home/wjc/src/github/etf/etf_data_fetcher/data/source_snapshots/r5_data_20260924_final_v2")
NEW = R / "out/r5_8002_replica_155345"
OUT = R / "out/source_8002_pool31"
if OUT.exists(): shutil.rmtree(OUT)
pool = sorted(POOL)
print("pool symbols:", len(pool))
shutil.copytree(ORIG, OUT)
drop = [c for c in json.loads((ORIG / "fetch_manifest.json").read_text())["symbols"] if c not in POOL]
print("dropping non-pool:", drop)
for sub in OUT.rglob("*"):
    if sub.is_file() and any(sub.stem == c or sub.name.startswith(c + ".") for c in drop):
        sub.unlink()
for folder in ("daily_raw", "daily_back_ratio", "instrument_details", "request_windows"):
    shutil.rmtree(OUT / "qmt" / folder)
    shutil.copytree(NEW / "qmt" / folder, OUT / "qmt" / folder)
    for sub in list((OUT / "qmt" / folder).rglob("*")):
        if sub.is_file() and any(sub.stem == c or sub.name.startswith(c + ".") for c in drop): sub.unlink()
import pandas as pd
inst = pd.read_parquet(NEW / "qmt/instruments.parquet"); inst = inst[inst["instrument_id"].isin(pool)]
inst.to_parquet(OUT / "qmt/instruments.parquet", index=False)
m = json.loads((OUT / "fetch_manifest.json").read_text(encoding="utf-8"))
m["snapshot_id"] = "r5_data_8002_pool31_20261021"
m["symbols"] = pool
m["qmt"] = [r for r in m["qmt"] if r["instrument_id"] in POOL]
m["tushare"] = [r for r in m["tushare"] if r["instrument_id"] in POOL]
m["qmt_endpoint"] = "http://127.0.0.1:8002/api/v1"
m["composition_note"] = "TEST: QMT tables fetched through 8002 (0.3.71 core); Tushare tables and calendars copied from r5_data_20260924_final_v2; 5 non-pool symbols removed."
(OUT / "fetch_manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
print("symbols", len(m["symbols"]), "qmt rows entries", len(m["qmt"]), "tushare entries", len(m["tushare"]), "->", OUT)
