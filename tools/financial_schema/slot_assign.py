import json, struct, datetime, collections, os, sys
BJ = datetime.timezone(datetime.timedelta(hours=8))
SIZES = {'7001': 1264, '7002': 664, '7003': 920, '7004': 56, '7005': 64, '7006': 416, '7007': 416, '7008': 344}
TBL = {'ASHAREBALANCESHEET': '7001', 'ASHAREINCOME': '7002', 'ASHARECASHFLOW': '7003', 'CAPITALSTRUCTURE': '7004',
       'SHAREHOLDER': '7005', 'TOP10HOLDER': '7006', 'TOP10FLOWHOLDER': '7007', 'PERSHAREINDEX': '7008'}
ROOT = 'D:/国金QMT交易端模拟/datadir/Finance'
DBLMAX = 1.7976931348623157e308
good = json.load(open('fm_good.json'))

def day(ms):
    try:
        return datetime.datetime.fromtimestamp(ms / 1000.0, BJ).strftime('%Y%m%d')
    except Exception:
        return None

def load(code, tn):
    c6, ex = code.split('.')
    p = '%s/%s/86400/%s_%s.DAT' % (ROOT, ex, c6, tn)
    b = open(p, 'rb').read()
    sz = SIZES[tn]
    recs = []
    for off in range(0, len(b) - sz + 1, sz):
        recs.append(struct.unpack('<%dd' % (sz // 8), b[off:off + sz]))
        recs[-1] = (struct.unpack('<q', b[off:off + 8])[0], recs[-1], struct.unpack('<%dq' % (sz // 8), b[off:off + sz]))
    return recs

def close(a, b):
    return abs(a - b) <= 1e-6 * max(1.0, abs(b))

res = {}
cache = {}
byfield = collections.defaultdict(list)
for k, rows in good.items():
    t, code, f = k.split('|')
    byfield[(t, f)].append((code, rows))
out = {}
for (t, f), lst in sorted(byfield.items()):
    tn = TBL[t]
    score = collections.Counter(); total = 0; zero_hits = collections.Counter()
    for code, rows in lst:
        if (code, tn) not in cache:
            try: cache[(code, tn)] = load(code, tn)
            except Exception as e: cache[(code, tn)] = []
        recs = cache[(code, tn)]
        nslots = SIZES[tn] // 8
        for d, v in rows.items():
            if v is None or v == 0: continue
            total += 1
            cands = [r for r in recs if day(r[0]) == d] or [r for r in recs if True and any(day(x) == d for x in r[2][:3])]
            for s in range(nslots):
                for r in cands:
                    x = r[1][s]
                    if x == x and x < DBLMAX and close(x, v):
                        score[s] += 1; break
    out[(t, f)] = (total, score.most_common(3))
res = {}
for (t, f), (total, top) in out.items():
    res.setdefault(t, {})[f] = {'n': total, 'top': top}
json.dump(res, open('slot_assign.json', 'w'), indent=0)
for t in res:
    print(t, 'fields', len(res[t]), 'untestable(n=0)', sum(1 for v in res[t].values() if v['n'] == 0))
