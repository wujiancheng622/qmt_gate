"""Generate a read-only QMT strategy that dumps every named financial field for a few stocks (report_time mode),
so each field name can be tied to its slot in the .DAT record using QMT's own answers."""
import json
CFG = 'D:/国金QMT交易端模拟/config/'
SPEC = {
    'ASHAREBALANCESHEET': 'sharebalance_new_1.ini',
    'ASHAREINCOME': 'shareincome_new_1.ini',
    'ASHARECASHFLOW': 'cashflow_new_1.ini',
    'PERSHAREINDEX': 'pershare_new.ini',
    'SHAREHOLDER': 'shareholder_new_1.ini',
    'TOP10HOLDER': 'top10holder_new_1.ini',
}
tables = {}
for table, f in SPEC.items():
    names = []
    for i, line in enumerate(open(CFG + f, encoding='utf-8')):
        parts = line.strip().split('|')
        if i == 0 or len(parts) < 2:
            continue
        n = parts[1].strip()
        if n in ('m_anntime', 'm_timetag', 'declareDate', 'endDate') or not n.replace('_', '').isalnum() or n in names:
            continue
        names.append(n)
    tables[table] = names
tables['CAPITALSTRUCTURE'] = ['total_capital', 'circulating_capital', 'restricted_circulation_shares', 'freeFloatCapital']
tables['TOP10FLOWHOLDER'] = list(tables['TOP10HOLDER'])
json.dump(tables, open('D:/src/qmt_gate/data/financial_schema_work/probe_fields.json', 'w'), ensure_ascii=False, indent=1)
print({k: len(v) for k, v in tables.items()})
CODES = ['600519.SH', '000001.SZ', '601318.SH', '600030.SH', '300750.SZ', '000002.SZ', '002415.SZ', '601899.SH', '688981.SH', '600276.SH']
TEMPLATE = '''# coding:gbk
# One-off read test: prints every named financial field of a few stocks. No orders, no file writes.
# Paste into the FIN_VERIFY strategy (replace everything). Never paste it into a bridge strategy.
import datetime

CODES = __CODES__
TABLES = __TABLES__
START, END = '20230101', '20261031'
BEIJING = datetime.timezone(datetime.timedelta(hours=8))


def day(key):
    try:
        return datetime.datetime.fromtimestamp(int(key) / 1000.0, BEIJING).strftime('%Y%m%d')
    except Exception:
        return 'BAD' + str(key)[:12]


def fmt(v):
    if v is None:
        return 'nan'
    try:
        if v != v:
            return 'nan'
        return repr(float(v))
    except Exception:
        return 'S' + str(v).replace(',', ' ').replace('|', ' ').replace(':', ' ')[:40]


def init(ContextInfo):
    print('FM_START')
    for table in sorted(TABLES):
        for code in CODES:
            for field in TABLES[table]:
                try:
                    data = ContextInfo.get_raw_financial_data([table + '.' + field], [code], START, END, 'report_time')
                    rows = (data.get(code, {}) if isinstance(data, dict) else {}).get(table + '.' + field) or {}
                    items = sorted((day(k), v) for k, v in rows.items())
                    if not items:
                        continue
                    body = ','.join('%s:%s' % (d, fmt(v)) for d, v in items)
                    print('FM|%s|%s|%s|%d|%s|%d' % (table, code, field, len(items), body, sum(ord(c) for c in body) % 1000003))
                except Exception as exc:
                    print('FM_ERR|%s|%s|%s|%s' % (table, code, field, (type(exc).__name__ + str(exc))[:80]))
    print('FM_END')


def handlebar(ContextInfo):
    pass
'''
text = TEMPLATE.replace('__CODES__', json.dumps(CODES)).replace('__TABLES__', json.dumps(tables))
open('D:/src/qmt_gate/data/financial_schema_work/QMT_FIELD_PROBE.py', 'w', encoding='gbk').write(text)
import ast; ast.parse(text); print('written', len(text), 'bytes; syntax ok')
