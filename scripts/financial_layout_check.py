"""Re-check the financial DAT layout after a bigger download (older years, new QMT version).

Reads every Finance/*/86400/*_700x.DAT under QMT_FINANCIAL_ROOT (or argv[1]) and reports slots that hold values but
have no field in financial_schema.json, and fields whose slot is empty everywhere. A populated slot without a field
means QMT stores data this gateway cannot name yet (or an older year uses another layout): look before trusting it.

    python scripts/financial_layout_check.py "D:/国金QMT交易端模拟/datadir/Finance"
"""

import glob
import json
import os
import sys
from pathlib import Path

import numpy as np

schema = json.loads((Path(__file__).resolve().parents[1] / "src" / "qmt_bridge" / "financial_schema.json").read_text(encoding="utf-8"))
root = sys.argv[1] if len(sys.argv) > 1 else os.getenv("QMT_FINANCIAL_ROOT", "")
if not root:
    sys.exit("usage: financial_layout_check.py <Finance dir>")
problems = 0
for name, t in schema["tables"].items():
    if t["kind"] != "report":
        continue  # holder tables carry text; their layout is checked by the unit tests
    n = t["record_bytes"] // 8
    seen = np.zeros(n, dtype=np.int64)
    records = 0
    for path in glob.glob(f"{root}/*/86400/*_{t['file']}.DAT"):
        a = np.fromfile(path, dtype="<f8")
        a = a[: len(a) // n * n].reshape(-1, n)
        seen += (np.isfinite(a) & (np.abs(a) < 1e300) & (a != 0) & (np.abs(a) > 1e-300)).sum(axis=0)
        records += len(a)
    mapped = {f["slot"] for f in t["fields"] if f["slot"] is not None} | set(t.get("ignore_slots", []))
    unmapped = [(i, int(seen[i])) for i in range(n) if seen[i] and i not in mapped]
    empty = [f["name"] for f in t["fields"] if f["slot"] is not None and not seen[f["slot"]]]
    print(f"{name}: {records} records; populated slots without a field: {unmapped or 'none'}; mapped fields empty everywhere: {len(empty)}")
    problems += len(unmapped)
sys.exit(1 if problems else 0)
