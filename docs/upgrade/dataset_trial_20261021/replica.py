"""Re-fetch the QMT part of the published R5 source snapshot through the 8002 research service and compare.

Uses R5's own collector (etf_data_fetcher.update_daily_from_qmt_bridge.collect_qmt) with the same symbols, end date,
price roles and listing dates as the original snapshot r5_data_20260924_final_v2. Read-only; never touches the
published snapshot or the dataset. Run with the ETF repo's python inside WSL.
"""
import asyncio, json, os, sys
from datetime import datetime
from pathlib import Path

FETCHER = Path("/home/wjc/.devspace/worktrees/etf-opendate-20261019/etf_data_fetcher")   # code incl. the OpenDate=0 fix
ORIG = Path("/home/wjc/src/github/etf/etf_data_fetcher/data/source_snapshots/r5_data_20260924_final_v2")
OUT_ROOT = Path("/mnt/d/src/qmt_gate/data/dataset_replica_20261021/out")
SNAP = "r5_8002_replica_" + datetime.now().strftime("%H%M%S")

os.environ["QMT_GATE_PATH"] = "/mnt/d/src/qmt_gate"
os.environ["QMT_HOST"] = "127.0.0.1"
os.environ["QMT_PORT"] = "8002"
sys.path.insert(0, str(FETCHER))
os.chdir(FETCHER)

import pandas as pd
from fetcher_config import load_config, make_qmt_client, date_string, SHANGHAI
from snapshot_io import SourceSnapshot
from update_daily_from_qmt_bridge import collect_qmt

manifest = json.loads((ORIG / "fetch_manifest.json").read_text(encoding="utf-8"))
codes = manifest["symbols"]
end = manifest["requested_end_date"]
listing = {}
for code in codes:
    basic = pd.read_parquet(ORIG / "tushare" / "fund_basic" / f"{code}.parquet")
    listing[code] = date_string(basic.iloc[0]["list_date"])


async def main():
    CFG = Path("/home/wjc/src/github/etf/etf_data_fetcher/config.yaml")
    config = load_config(CFG)
    client = make_qmt_client(config, CFG)
    print("endpoint", client.base_url, "symbols", len(codes), "end", end, flush=True)
    output = SourceSnapshot(OUT_ROOT, SNAP)
    now = datetime.now(SHANGHAI).isoformat()
    instruments, summary, failed = await collect_qmt(client, codes, end, now, output, listing_dates=listing)
    print("collected", len(instruments), "failures", failed, flush=True)
    (OUT_ROOT / SNAP / "summary.json").write_text(json.dumps({"summary": summary, "failed": failed}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print("SNAPSHOT", OUT_ROOT / SNAP)

asyncio.run(main())
