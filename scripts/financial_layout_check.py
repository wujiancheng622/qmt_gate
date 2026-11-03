"""Re-check the financial DAT layout after a big download or a QMT upgrade. Exit code 1 means: look before trusting.

Reads every Finance/*/86400/*_700x.DAT under QMT_FINANCIAL_ROOT (or argv[1]) and reports
- files whose size is not a whole number of records, records without valid dates, padding fingerprints that moved
  (QMT changed the record format);
- slots that hold values but have no field in financial_schema.json (QMT stores data this gateway cannot name yet);
- QMT field-list ini files that differ from the ones the schema was built from (QMT_CONFIG_DIR or argv[2]).

    python scripts/financial_layout_check.py "D:/国金QMT交易端模拟/datadir/Finance" "D:/国金QMT交易端模拟/config"
"""

import glob
import hashlib
import json
import os
import sys
from pathlib import Path

import numpy as np

schema = json.loads((Path(__file__).resolve().parents[1] / "src" / "qmt_bridge" / "financial_schema.json").read_text(encoding="utf-8"))
root = sys.argv[1] if len(sys.argv) > 1 else os.getenv("QMT_FINANCIAL_ROOT", "")
config = sys.argv[2] if len(sys.argv) > 2 else os.getenv("QMT_CONFIG_DIR", "D:/国金QMT交易端模拟/config")
if not root:
    sys.exit("usage: financial_layout_check.py <Finance dir> [QMT config dir]")
problems = 0


def valid_dates(a, t):
    ms = a[:, [t["period_slot"], t["announce_slot"]]]
    lo, hi = 631123200000 - 8 * 3_600_000, 4133952000000  # 1990-01-01 .. 2100-12-31, Beijing time
    return ((ms >= lo) & (ms <= hi)).all(axis=1)


for name, t in schema["tables"].items():
    n = t["record_bytes"] // 8
    seen = np.zeros(n, dtype=np.int64)
    records = bad_size = bad_dates = bad_fp = 0
    for path in glob.glob(f"{root}/*/86400/*_{t['file']}.DAT"):
        raw = np.fromfile(path, dtype="<i8")
        if os.path.getsize(path) % t["record_bytes"]:
            bad_size += 1
        a = raw[: len(raw) // n * n].reshape(-1, n)
        records += len(a)
        bad_dates += int((~valid_dates(a, t)).sum())
        for fp in t.get("fingerprint", []):
            bad_fp += int((a[:, fp["slot"]] != fp["int64"]).sum())
        if t["kind"] == "report":
            f = a.view("<f8")
            seen += (np.isfinite(f) & (np.abs(f) < 1e300) & (f != 0) & (np.abs(f) > 1e-300)).sum(axis=0)
    line = f"{name}: {records} records; size not whole records: {bad_size} files; no valid dates: {bad_dates}; fingerprint moved: {bad_fp}"
    problems += bad_size + bad_fp + (bad_dates > 0.001 * max(records, 1))
    if t["kind"] == "report":  # holder tables carry text; their layout is covered by dates and the unit tests
        mapped = {f["slot"] for f in t["fields"] if f["slot"] is not None} | set(t.get("ignore_slots", []))
        unmapped = [(i, int(seen[i])) for i in range(n) if seen[i] and i not in mapped]
        empty = [f["name"] for f in t["fields"] if f["slot"] is not None and not seen[f["slot"]]]
        line += f"; populated slots without a field: {unmapped or 'none'}; mapped fields empty everywhere: {len(empty)}"
        problems += len(unmapped)
    print(line)
for ini, digest in schema.get("source_ini", {}).items():
    p = Path(config) / ini
    now = hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else "missing"
    if now != digest:
        problems += 1
        print(f"QMT field list {ini} changed since the schema was built ({now[:12]} vs {digest[:12]}): re-verify positions "
              "(tools/financial_schema/README.md) before trusting new data")
print("OK" if not problems else f"{problems} problem(s)")
sys.exit(1 if problems else 0)
