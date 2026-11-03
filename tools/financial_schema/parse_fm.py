import json, collections
LOG = 'D:/国金QMT交易端模拟/userdata/log/XtClient_FormulaOutput_20261102.log'
good, bad = {}, []
n = 0
for line in open(LOG, encoding='utf-8', errors='replace'):
    i = line.find('output = FM|')
    if i >= 0:
        s = line[i + 9:].rstrip('\r\n')
    elif line.startswith('FM|'):
        s = line.rstrip('\r\n')
    else:
        continue
    n += 1
    p = s.split('|')
    if len(p) != 7:
        bad.append(s[:160]); continue
    _, tbl, code, fld, cnt, body, chk = p
    try:
        ok = sum(ord(c) for c in body) % 1000003 == int(chk)
    except ValueError:
        ok = False
    if not ok:
        bad.append(s[:160]); continue
    rows = {}
    for it in (body.split(',') if body else []):
        d, v = it.split(':')
        rows[d] = None if v == 'nan' else float(v)
    good[(tbl, code, fld)] = rows
print('lines', n, 'good', len(good), 'bad', len(bad))
fields = collections.defaultdict(set)
for (t, c, f) in good: fields[t].add(f)
print({t: len(v) for t, v in fields.items()})
json.dump({'|'.join(k): v for k, v in good.items()}, open('fm_good.json', 'w'))
json.dump(bad, open('fm_bad.json', 'w'), ensure_ascii=False, indent=0)
