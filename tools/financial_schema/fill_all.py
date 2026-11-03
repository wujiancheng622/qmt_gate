"""Count, per file type and 8-byte slot, how many records hold a real (non-zero, non-missing) value -> fill_all.json.

    python tools/financial_schema/fill_all.py [Finance dir]
"""
import glob
import json
import os
import sys

import numpy as np

SIZES = {'7001': 1264, '7002': 664, '7003': 920, '7004': 56, '7005': 64, '7006': 416, '7007': 416, '7008': 344}
ROOT = sys.argv[1] if len(sys.argv) > 1 else os.getenv('QMT_FINANCIAL_ROOT', 'D:/国金QMT交易端模拟/datadir/Finance')
out = {}
for tn, sz in SIZES.items():
    n = sz // 8
    cnt = np.zeros(n, dtype=np.int64)
    tot = 0
    for f in glob.glob('%s/*/86400/*_%s.DAT' % (ROOT, tn)):
        a = np.fromfile(f, dtype='<f8')
        a = a[: (len(a) // n) * n].reshape(-1, n)
        ok = np.isfinite(a) & (np.abs(a) < 1e300) & (a != 0) & (np.abs(a) > 1e-300)
        cnt += ok.sum(axis=0)
        tot += len(a)
    out[tn] = {'records': tot, 'nonzero': cnt.tolist()}
    print(tn, tot, flush=True)
json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fill_all.json'), 'w'))
