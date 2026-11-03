"""Build financial_schema.json: QMT .DAT record layouts (field name -> 8-byte slot) with how each slot was verified.

Inputs: QMT ini files (field order/labels), slot_assign.json (QMT API value == DAT slot, 10 stocks, 2023+),
ts_slot_match.json (Tushare value == DAT slot, all stocks, 10 report periods), fill_all.json (non-zero counts per slot).
"""
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = os.getenv('QMT_CONFIG_DIR', 'D:/国金QMT交易端模拟/config/').rstrip('/\\') + '/'
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, '..', '..', 'src', 'qmt_bridge', 'financial_schema.json')


def load(name):
    return json.load(open(os.path.join(HERE, name), encoding='utf-8'))


assign = load('slot_assign.json')
tsm = load('ts_slot_match.json')
fill = load('fill_all.json')
INI_USED = {}


def ini(name):
    raw = open(CFG + name, 'rb').read()
    INI_USED[name] = hashlib.sha256(raw).hexdigest()
    return [line.split('|') for line in raw.decode('utf-8').splitlines()[1:] if line.strip()]


# Tushare column that confirmed a slot -> reported as evidence
TSNAME = {
    ('7001', 3): 'fixed_assets_disp', ('7001', 4): 'payable_to_reinsurer', ('7001', 6): 'premium_receiv',
    ('7001', 7): 'reinsur_receiv', ('7001', 8): 'reinsur_res_receiv', ('7001', 23): 'oil_and_gas_assets',
    ('7001', 27): 'comm_payable', ('7001', 56): 'fair_value_fin_assets', ('7001', 61): 'fa_avail_for_sale',
    ('7001', 62): 'htm_invest', ('7001', 96): 'specific_payables',
    ('7002', 9): 'prem_refund', ('7002', 10): 'compens_payout', ('7002', 11): 'reser_insur_liab',
    ('7002', 12): 'div_payt', ('7002', 13): 'reins_exp',
    ('7003', 5): 'n_incr_insured_dep', ('7003', 6): 'n_incr_disp_tfa', ('7003', 10): 'pay_comm_insur_plcy',
    ('7003', 14): 'n_incr_pledge_loan',
}


def evidence(table, tn, name, slot):
    v = assign.get(table, {}).get(name)
    ev = []
    if v and v['n']:
        hit = dict((s, c) for s, c in v['top']).get(slot, 0)
        if hit >= 0.9 * v['n']:
            ev.append('QMT API == DAT: %d/%d points' % (hit, v['n']))
    ts = TSNAME.get((tn, slot))
    if ts:
        cnt = dict(tsm.get(tn, {}).get(str(slot), [])).get(ts, 0)
        if cnt:
            ev.append('Tushare %s == DAT: %d points' % (ts, cnt))
    return ev


def field(table, tn, name, cn, camel, slot, status, note=None):
    d = {'name': name, 'label': cn, 'slot': slot, 'type': 'f8', 'status': status}
    if camel and camel != name:
        d['alias'] = [camel]
    if slot is not None:
        ev = evidence(table, tn, name, slot)
        if ev:
            d['status'] = 'verified'
            d['evidence'] = ev
        d['nonzero_records'] = fill[tn]['nonzero'][slot]
    if note:
        d['note'] = note
    return d


tables = {}


def report_table(table, tn, rec, ini_name, period_slot, announce_slot, label, slot_of):
    rows = ini(ini_name)[2:]
    seen, fields, uniq = set(), [], []
    for p in rows:
        if p[1] not in seen:
            seen.add(p[1])
            uniq.append(p)
    for idx, p in enumerate(uniq):
        cn, name = p[0], p[1]
        camel = p[2] if len(p) > 2 else None
        slot, status, note = slot_of(idx, name)
        fields.append(field(table, tn, name, cn, camel, slot, status, note=note))
    tables[table] = {'file': tn, 'record_bytes': rec, 'label': label, 'period_slot': period_slot,
                     'announce_slot': announce_slot, 'kind': 'report', 'fields': fields}


# balance: slot = position + 2 (every testable field follows it, no exception)
report_table('ASHAREBALANCESHEET', '7001', 1264, 'sharebalance_new_1.ini', 0, 1, '资产负债表',
             lambda i, n: (i + 2, 'order', 'slot from ini position (+2); every testable field in this table follows it'))
# income: slot = position + 3
report_table('ASHAREINCOME', '7002', 664, 'shareincome_new_1.ini', 0, 2, '利润表',
             lambda i, n: (i + 3, 'order', 'slot from ini position (+3); every testable field in this table follows it'))

# cashflow: ini order is not slot order; slots listed explicitly (positions are in the de-duplicated ini order)
CF = {}
for i in range(0, 9):
    CF[i] = i + 3
CF.update({11: 13, 12: 14, 13: 15, 17: 17, 18: 18})
for i in range(19, 31):
    CF[i] = i
for i in range(33, 66):
    CF[i] = i - 1
CF_ORDER_ONLY = set(range(19, 26))
CF_UNRESOLVED = {9: 'slot 12 or none', 10: 'slot 12 or none', 14: 'slot 16 or none', 15: 'slot 16 or none',
                 16: 'slot 16 or none', 31: 'slot 31 or none', 32: 'slot 31 or none'}


def cf_slot(i, n):
    if i in CF:
        s = CF[i]
        if i in CF_ORDER_ONLY:
            return s, 'order', 'slot by position; no value stored in any downloaded record'
        return s, 'verified', None
    if i in CF_UNRESOLVED:
        return None, 'unresolved', 'slot not determined (%s); no values exist in the downloaded records' % CF_UNRESOLVED[i]
    return None, 'no_data', 'indirect-method item: QMT stores no value (slots 65-97 are empty in all records)'


report_table('ASHARECASHFLOW', '7003', 920, 'cashflow_new_1.ini', 0, 2, '现金流量表', cf_slot)

# pershare: ini lines 2-25 -> slots 2-25; lines 28,29 -> 26,27; lines 32-37 -> 28-33 (no values stored)
fields = []
for ln, p in enumerate(ini('pershare_new.ini')[0:], 2):
    if ln in (26, 27, 30, 31):
        continue  # duplicate rows of fields listed earlier / header rows
    cn, name, camel = p[0], p[1], p[2]
    if ln <= 25:
        slot = ln
    elif ln in (28, 29):
        slot = ln - 2
    else:
        slot = ln - 4
    note = 'no values stored in any downloaded record' if slot >= 28 else None
    fields.append(field('PERSHAREINDEX', '7008', name, cn, camel, slot, 'order', note=note))
tables['PERSHAREINDEX'] = {'file': '7008', 'record_bytes': 344, 'label': '主要财务指标', 'period_slot': 0,
                           'announce_slot': 1, 'kind': 'report', 'fields': fields}

# capital structure
cap = [('total_capital', '总股本', 'totalCapital', 2, 'total_capital'),
       ('circulating_capital', '已上市流通A股', 'floatCapitalA', 3, 'circulating_capital'),
       ('restrict_circulating_capital', '限售流通股份', 'otherCapital', 4, None),
       ('free_float_capital', '自由流通股份', 'freeFloatCapital', 5, 'freeFloatCapital')]
fields = []
for n, cn, camel, s, api in cap:
    f = field('CAPITALSTRUCTURE', '7004', n, cn, camel, s, 'order')
    if n == 'restrict_circulating_capital':
        f['alias'] = ['otherCapital', 'restricted_circulation_shares']
    if api:
        v = assign['CAPITALSTRUCTURE'][api]
        hit = dict((a, b) for a, b in v['top']).get(s, 0)
        f['status'] = 'verified'
        f['evidence'] = ['QMT API == DAT: %d/%d points' % (hit, v['n'])]
    else:
        f['note'] = ('do not use: position by ini order only and almost always 0 (non-zero in 0.05 percent of records; '
                     'total = float + this holds for 19 percent). For restricted shares use total_capital - circulating_capital')
    fields.append(f)
tables['CAPITALSTRUCTURE'] = {'file': '7004', 'record_bytes': 56, 'label': '股本结构', 'period_slot': 0,
                              'announce_slot': 1, 'kind': 'report', 'fields': fields,
                              'note': 'period = share-change date (slot 0); announce = declare date (slot 1); slot 6 is an integer flag, not a field'}

sh = [('shareholder', '股东总数', 2), ('shareholderA', 'A股东户数', 3), ('shareholderB', 'B股东户数', 4),
      ('shareholderH', 'H股东户数', 5), ('shareholderFloat', '已流通股东户数', 6), ('shareholderOther', '未流通股东户数', 7)]
fields = []
for n, cn, s in sh:
    f = field('SHAREHOLDER', '7005', n, cn, None, s, 'order')
    v = assign['SHAREHOLDER'].get(n)
    if v and v['n']:
        hit = dict((a, b) for a, b in v['top']).get(s, 0)
        if hit >= 0.9 * v['n']:
            f['status'] = 'verified'
            f['evidence'] = ['QMT API == DAT: %d/%d points' % (hit, v['n'])]
    fields.append(f)
tables['SHAREHOLDER'] = {'file': '7005', 'record_bytes': 64, 'label': '股东户数', 'period_slot': 1, 'announce_slot': 0,
                         'kind': 'report', 'fields': fields, 'note': 'announce = slot 0 (declare date); period = slot 1 (period end date)'}

# top10 holder tables: several rows (rank) per (period end, announce); strings are UTF-8, NUL terminated
top = [
    {'name': 'name', 'label': '股东名称', 'offset': 16, 'size': 256, 'type': 'text', 'status': 'verified',
     'evidence': ['Tushare holder names on version-matched lists: 99.5 percent or more of names from 2017 (2026-11-03)'],
     'note': 'a name longer than 256 bytes is cut; a character cut in half is dropped'},
    {'name': 'quantity', 'label': '持股数量', 'offset': 272, 'type': 'f8', 'status': 'verified',
     'evidence': ['QMT API == DAT: 173/176 points (top10), 164/167 (flow)']},
    {'name': 'reason', 'label': '变动原因', 'offset': 280, 'size': 16, 'type': 'text', 'status': 'constant',
     'note': 'always the text 不变 in every stored row: not a real change reason'},
    {'name': 'ratio', 'label': '持股比例', 'offset': 304, 'type': 'f8', 'status': 'verified',
     'evidence': ['QMT API == DAT: 172/176 points (top10), 146/150 (flow)']},
    {'name': 'nature', 'label': '股份性质', 'offset': 312, 'size': 96, 'type': 'text', 'status': 'verified',
     'evidence': ['every 2020 quarter-end row decodes to a share class such as 流通A股 / 流通受限股份 (2026-11-03)']},
    {'name': 'rank', 'label': '持股排名', 'offset': 412, 'type': 'i4', 'status': 'verified',
     'evidence': ['2020 quarter-end lists: ranks run 1..n and quantity never rises with rank, 100 percent (2026-11-03)'],
     'note': 'int32 in the high half of slot 51; prospectus-style lists rank beyond 10'},
    {'name': 'type', 'label': '股东类型', 'offset': None, 'type': 'text', 'status': 'no_data',
     'note': 'QMT stores no holder type (the bytes are uninitialised memory)'},
]
for tb, tn, label in (('TOP10HOLDER', '7006', '十大股东'), ('TOP10FLOWHOLDER', '7007', '十大流通股东')):
    tables[tb] = {'file': tn, 'record_bytes': 416, 'label': label, 'period_slot': 1, 'announce_slot': 0,
                  'kind': 'holders', 'rank_slot': 51, 'fields': json.loads(json.dumps(top)),
                  'note': 'announce = slot 0 (declare date); period = slot 1 (period end date); one row per holder'}

schema = {'version': 1, 'source': 'QMT local Finance/<SH|SZ>/86400/<code>_<file>.DAT',
          'byte_order': 'little-endian; 8-byte slots (int64 ms Beijing time or float64); missing = DBL_MAX',
          'tables': tables}
# Full reconciliation with official Tushare, version-matched record pairs, every quarter 2007-2026 (recon_deep.py)
MATCH = load('ts_field_match.json')
for _t, _r in MATCH.items():
    for _f in tables[_t]['fields']:
        _e = _r.get(_f['name'])
        if not _e:
            continue
        _vs = [v for v in _e.values() if v[2] >= 30 and v[3]]
        if _vs and len({v[0] for v in _vs}) == 1 and all(v[1] >= 0.9 * v[3] for v in _vs):
            _f['status'] = 'verified'
            _f.setdefault('evidence', []).append('Tushare %s, 2007-2026 version-matched: ' % _vs[0][0] + ', '.join(
                '%s %d/%d' % (k, v[1], v[3]) for k, v in _e.items() if v[2] >= 30 and v[3]))
NOTES = {
    'ASHAREINCOME': {
        'int_inc': (None, 'QMT stores NET interest income here (bank 2023: 655.0bn = interest income 1405.0bn - interest expense 750.0bn), despite the name'),
        'total_operating_cost': ('verified', 'the reported total line; from 2018 Tushare total_cogs differs because it adds impairment items (13349/14874 equal the sum of the six cost lines)'),
        'il_net_loss_disp_noncur_asset': ('verified', 'asset disposal income, despite the name. Tushare asset_disp_income 12657/12881 (2018, 2021, 2023)'),
        'other_compreh_inc': ('verified', 'other income, not comprehensive income, despite the name. Tushare oth_income 14280/14710 (2018, 2021, 2023)'),
        'net_profit_incl_min_int_inc_after': ('verified', 'net profit excluding non-recurring items. Tushare fina_indicator profit_dedt 4915/5143 (2023 annual)'),
    },
    'ASHAREBALANCESHEET': {
        'long_term_liabilities': (None, 'not total non-current liabilities: equals Tushare total_ncl - lt_borr in 15862/19192 records'),
        'fix_assets': ('verified', 'fixed assets; from 2018 this is the total including disposals (Tushare fix_assets_total)'),
        'constru_in_process': ('verified', 'from 2018 includes construction materials (Tushare cip_total)'),
        'agency_bus_assets': (None, 'holds financial assets at fair value through profit or loss (matches Tushare fair_value_fin_assets), despite the name'),
    },
    'ASHARECASHFLOW': {
        'net_incr_fund_borr_ofi': ('order', 'matches neither Tushare n_inc_borr_oth_fi nor n_incr_loans_oth_bank consistently: do not rely on it'),
    },
    'CAPITALSTRUCTURE': {
        'free_float_capital': (None, 'vendor definition: only 78-87 percent equal Tushare free_share'),
    },
}
for _t, _n in NOTES.items():
    for _f in tables[_t]['fields']:
        if _f['name'] in _n:
            _st, _txt = _n[_f['name']]
            _f['note'] = _txt
            if _st:
                _f['status'] = _st
for _t in ('TOP10HOLDER', 'TOP10FLOWHOLDER'):
    for _f in tables[_t]['fields']:
        if _f['name'] == 'quantity':
            _f['note'] = 'before 2016 QMT keeps about 6 significant digits (521471000 for 521470862); exact from 2017'
# C struct padding inside the record (0x7FFFFFFF00000000, 0x7FFFFFFF, a pointer) and an integer flag: never data
IGNORE = {'ASHAREBALANCESHEET': [126, 127, 128], 'ASHAREINCOME': [65, 66, 67], 'ASHARECASHFLOW': [97, 98, 99],
          'CAPITALSTRUCTURE': [6]}
for _t, _s in IGNORE.items():
    tables[_t]['ignore_slots'] = _s
# A field no record of 2007-2026 fills cannot be located and has nothing to serve: always null. Its slot is left
# unmapped on purpose, so financial_layout_check.py flags it if QMT ever starts storing a value there.
for _t, _v in tables.items():
    if _v['kind'] != 'report':
        continue
    _nz = fill[_v['file']]['nonzero']
    for _f in _v['fields']:
        _s = _f.get('slot')
        if _s is None or _s in _v.get('ignore_slots', []) or not _nz[_s]:
            _f.update(slot=None, status='no_data', note='no record from 2007 to 2026 holds a value for this field')
            _f.pop('evidence', None)
            _f.pop('nonzero_records', None)
# Layout fingerprint: two padding slots hold these constants in every one of ~1M records (checked on the 2026-11-03
# snapshot). The reader refuses a file where they moved, i.e. QMT changed the record format.
FINGERPRINT = {'ASHAREBALANCESHEET': (126, 127), 'ASHAREINCOME': (65, 66), 'ASHARECASHFLOW': (97, 98)}
for _t, (_a, _b) in FINGERPRINT.items():
    tables[_t]['fingerprint'] = [{'slot': _a, 'int64': 0x7FFFFFFF00000000}, {'slot': _b, 'int64': 0x7FFFFFFF}]
# QMT field lists the positions were derived from; financial_layout_check.py warns when QMT ships different ones.
schema['source_ini'] = dict(sorted(INI_USED.items()))
json.dump(schema, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
for t, v in tables.items():
    c = {}
    for f in v['fields']:
        c[f['status']] = c.get(f['status'], 0) + 1
    print(t, len(v['fields']), c)
