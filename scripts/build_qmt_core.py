"""Build a stable pipe-only QMT core from the reviewed, embedded baseline.

Build time may read files. The resulting QMT strategy never loads external
Python, accepts executable payloads, or contains individual test manifests.
This does not install, start a service, or send orders.
"""
from __future__ import annotations

import argparse
import ast
import copy
import importlib
import json
from pathlib import Path
import sys
import tokenize

try:
    from .qmt_core_pruning import prune_pipe_sources
except ImportError:
    from qmt_core_pruning import prune_pipe_sources

EXTENDED_READ_METHODS = (
    'get_etf_info_ext', 'get_industry_info', 'get_sector_tree', 'get_index_weight',
    'get_turnover_rate', 'get_holders', 'get_option_info', 'get_future_info',
    'get_quote_extended', 'get_history_meta', 'get_ipo_info_ext',
)
READ_METHODS = (
    'ping', 'get_deployment_info', 'probe_capabilities', 'query_account_infos',
    'query_account_status', 'get_asset', 'get_positions', 'query_orders',
    'query_trades', 'get_value_by_order_id', 'get_ticks', 'get_instrument',
    'get_trading_dates', 'get_trading_calendar', 'get_market_data_ex',
    'get_market_data', 'get_stock_list_in_sector', 'get_sector_list',
    'get_divid_factors', 'get_history_trade_detail_data',
    'subscribe_whole_quote', 'unsubscribe_whole_quote', 'quote_keepalive',
    'quote_subscription_status', 'get_request_outcome',
) + EXTENDED_READ_METHODS
SIGNED_METHODS = ('submit_order', 'cancel_order', 'control_probe', 'prepare_history')
FAMILY = 'qmt-gate-core-pipe-v1'
EXTRA_READONLY_GLOBALS = (
    'get_etf_info', 'get_etf_iopv', 'get_industry_name_of_stock',
    'get_sector_list', 'get_market_time', 'turnover_rate',
    'get_holder_number', 'get_top10_holder', 'get_stock_list_in_sector',
)

CORE_ADAPTERS = '''
from .adapters.market_bigqmt import BigQmtMarketDataProvider
from .adapters.order_bigqmt import BigQmtOrderGateway
from .adapters.position_bigqmt import BigQmtPositionProvider

class NativeBridgeAdapters:
    # This object holds native adapters only. No signals, ledger or allocation.
    position_sync_sink = None
    def on_order_event(self, event):
        return None
    def on_trade_event(self, event):
        return None
    def sync_positions(self, reason='manual'):
        return None

def build_app(context_info=None, config=None):
    config = config or {}
    qmt_api = dict(config.get('qmt_api') or {})
    account_id = str(config.get('account_id') or '')
    if config.get('mode') != 'bigqmt' or config.get('account_type') != 'STOCK':
        raise PermissionError('native core requires configured cash-stock adapters')
    raw_context = getattr(context_info, 'context_info', context_info)
    app = NativeBridgeAdapters()
    app.market_data = BigQmtMarketDataProvider(context_info, qmt_api=qmt_api, native_xtdata_enabled=False)
    app.position_provider = BigQmtPositionProvider(get_trade_detail_data_func=qmt_api.get('get_trade_detail_data'), account_type='STOCK')
    app.order_gateway = BigQmtOrderGateway(context_info=raw_context, account_id=account_id,
        passorder_func=qmt_api.get('passorder'), cancel_func=qmt_api.get('cancel'),
        get_trade_detail_data_func=qmt_api.get('get_trade_detail_data'), account_type='STOCK',
        combo_type=1101, price_type=11, quick_trade=2)
    return app
'''

# This is native/transport validation, not strategy allocation or test logic.
CORE_METHODS = '''
def _core_gate(self):
    gate = getattr(self, '_qmt_core_gate', None)
    if gate is None:
        gate = ExecutionGate(_QMT_CORE_KEY, str(self.account_id))
        self._qmt_core_gate = gate
    return gate

def _core_validate(self, envelope_account, method, params, consume=False, request_id=None):
    import re
    import math
    method = self._canonical_method(str(method or ''))
    if str(envelope_account) != str(self.account_id):
        raise PermissionError('core account mismatch')
    if method not in _QMT_CORE_READS + _QMT_CORE_SIGNED:
        raise PermissionError('method outside core interface')
    if not isinstance(params, dict):
        if method in _QMT_EXTENDED_READS:
            raise QmtReadInputError('core parameters must be an object')
        raise ValueError('core parameters must be an object')
    if method in _QMT_CORE_SIGNED:
        params = self._core_gate().check(method, params, consume=consume)
        signed_id = params.pop('__qmt_gate_request_id__', None)
        if not isinstance(signed_id, str) or not 1 <= len(signed_id) <= 128:
            raise PermissionError('signed RPC request identity required')
        if request_id is not None and signed_id != request_id:
            raise PermissionError('signed RPC request identity mismatch')
    else:
        params = dict(params)
        if AUTH_PARAM in params:
            raise PermissionError('authorization supplied to a read')
    for key in ('account_id', 'accountID', 'acct_id'):
        if key in params and str(params[key]) != str(self.account_id):
            raise PermissionError('core account parameter mismatch')
    if 'account' in params:
        account = params['account']
        if isinstance(account, dict):
            ids = [account[k] for k in ('account_id','accountID','id') if k in account]
            if not ids or any(str(v) != str(self.account_id) for v in ids):
                raise PermissionError('core account object mismatch')
        elif str(account) != str(self.account_id):
            raise PermissionError('core account mismatch')
    account_type = params.get('account_type', 'STOCK')
    if account_type != 'STOCK' and not (method == 'get_positions' and account_type in ('HUGANGTONG', 'SHENGANGTONG')):
        raise PermissionError('core supports this configured cash-stock account only')
    if method == 'submit_order':
        allowed = {'account_id','account_type','stock_code','order_type','order_volume',
                   'price_type','price','strategy_name','order_remark','wait_settlement'}
        if set(params) - allowed:
            raise ValueError('ambiguous single-child order parameters')
        if (type(params.get('order_type')) is not int or params['order_type'] not in (23,24)
            or type(params.get('order_volume')) is not int
            or not 0 < params['order_volume'] < 1000000
            or type(params.get('price_type')) is not int):
            raise ValueError('invalid single-child cash order shape')
        code = params.get('stock_code')
        if not isinstance(code, str) or not re.match(r'^[0-9]{6}\\.(SH|SZ)$', code):
            raise ValueError('unsupported cash-stock security')
        price = params.get('price')
        if type(price) not in (int,float,str) or not math.isfinite(float(price)) or float(price) < 0:
            raise ValueError('invalid native price')
        if not isinstance(params.get('order_remark'), str) or not 1 <= len(params['order_remark']) <= 128:
            raise ValueError('original controller order identity required')
    if method == 'cancel_order':
        allowed = {'account_id','account_type','order_sys_id','order_sysid','order_id','user_order_id'}
        identities = [str(params[k]) for k in ('order_sys_id','order_sysid','order_id') if k in params]
        if set(params) - allowed or not identities or any(not v or v != identities[0] for v in identities):
            raise ValueError('original contract identity required')
    if method == 'prepare_history':
        import datetime
        if set(params) != {'stock_code','period','start_time','end_time'}:
            raise ValueError('explicit single-security history preparation required')
        if not isinstance(params['stock_code'], str) or not re.fullmatch(r'(?:[0-9]{6}\\.(?:SH|SZ)|[0-9]{5}\\.HK)', params['stock_code']):
            raise ValueError('invalid history security')
        if params['period'] not in ('1d','1m'):
            raise ValueError('unsupported preparation period')
        start, end = params['start_time'], params['end_time']
        if not isinstance(start,str) or not isinstance(end,str) or not re.match(r'^[0-9]{8}$',start) or not re.match(r'^[0-9]{8}$',end):
            raise ValueError('explicit preparation dates required')
        first = datetime.datetime.strptime(start,'%Y%m%d').date()
        last = datetime.datetime.strptime(end,'%Y%m%d').date()
        if not 0 <= (last-first).days <= (3660 if params['period']=='1d' else 7) or last > datetime.date.today():
            raise ValueError('split history preparation in external controller')
    if method in ('get_ticks','subscribe_whole_quote'):
        codes = params.get('codes')
        if (not isinstance(codes,list) or not 1 <= len(codes) <= 100
            or any(not isinstance(c,str) or not re.fullmatch(r'(?:[0-9]{6}\\.(?:SH|SZ)|[0-9]{5}\\.HK)',c) for c in codes)):
            raise ValueError('bounded explicit securities required')
    if method in ('get_market_data_ex','get_market_data'):
        codes = params.get('stock_list') or params.get('codes')
        if not isinstance(codes,list) or not 1 <= len(codes) <= 20:
            raise ValueError('bounded explicit bar securities required')
        count = params.get('count', -1)
        if type(count) is not int or count == 0 or count < -1 or count > 5000:
            raise ValueError('invalid core bar count')
        if count == -1:
            import datetime
            start = str(params.get('start_time') or '')
            end = str(params.get('end_time') or '')
            if not re.match(r'^[0-9]{8}([0-9]{6})?$',start) or not re.match(r'^[0-9]{8}([0-9]{6})?$',end):
                raise ValueError('unbounded history is forbidden; specify dates or a count')
            days = (datetime.datetime.strptime(end[:8],'%Y%m%d') - datetime.datetime.strptime(start[:8],'%Y%m%d')).days
            period = params.get('period','1d')
            limit = 3660 if period in ('1d','1w','1mon','1q','1hy','1y') else 7
            if not 0 <= days <= limit or len(codes) > 4 or period == 'tick':
                raise ValueError('split large history reads in the external controller')
    if method == 'get_turnover_rate':
        codes = params.get('stock_list')
        if not isinstance(codes, list) or not 1 <= len(codes) <= 50:
            raise ValueError('turnover_rate requires 1..50 stock codes')
    if method == 'get_holders':
        codes = params.get('stock_list')
        if not isinstance(codes, list) or not 1 <= len(codes) <= 20:
            raise ValueError('holders query requires 1..20 stock codes')
        if params.get('mode') not in ('count', 'top10'):
            raise ValueError('holders mode must be count or top10')
        if params.get('mode') == 'top10' and params.get('holder_type', 'holder') not in ('holder', 'flow_holder'):
            raise ValueError('holder_type must be holder or flow_holder')
    return params

def _handle_prepare_history(self, params):
    function = self.qmt_api.get('down_history_data')
    if not callable(function):
        raise RuntimeError('QMT native down_history_data is not bound')
    result = function(params['stock_code'], params['period'], params['start_time'], params['end_time'])
    return dict(native_result=result, native_function='down_history_data', history_complete=False)

def _core_json_safe(self, value):
    import math
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, bytes):
        return value.decode('utf-8', errors='replace')
    if hasattr(value, 'item') and callable(getattr(value, 'item')):
        try:
            return self._core_json_safe(value.item())
        except Exception:
            pass
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            out[str(k)] = self._core_json_safe(v)
        return out
    if isinstance(value, (list, tuple, set)):
        return [self._core_json_safe(v) for v in value]
    if hasattr(value, 'to_dict') and hasattr(value, 'columns'):
        records = []
        idx = list(getattr(value, 'index', []))
        cols = list(value.columns)
        for r_i in range(len(value)):
            row = {'_index': self._core_json_safe(idx[r_i]) if r_i < len(idx) else r_i}
            for c_i, col in enumerate(cols):
                col_key = '.'.join(str(x) for x in col) if isinstance(col, tuple) else str(col)
                row[col_key] = self._core_json_safe(value.iloc[r_i, c_i])
            records.append(row)
        return records
    return str(value)

''' + r'''
def _core_ctx(self):
    ctx = getattr(self.market_data, 'context_info', None)
    if ctx is None:
        raise QmtReadUnsupported('QMT ContextInfo is not bound')
    return ctx

def _core_call_ctx(self, name, *args):
    fn = getattr(self._core_ctx(), name, None)
    if not callable(fn):
        raise QmtReadUnsupported('ContextInfo.%s is not available' % name)
    return fn(*args)

def _core_call_global(self, name, *args):
    fn = self.qmt_api.get(name)
    if not callable(fn):
        raise QmtReadUnsupported('QMT global %s is not available' % name)
    return fn(*args)

def _handle_get_etf_info_ext(self, params):
    code = self._core_text(params, 'code', '').strip()
    self._core_check_code(code)
    info = self._core_call_global('get_etf_info', code)
    if info is not None and not isinstance(info, dict):
        raise TypeError('invalid QMT ETF detail')
    if not info:
        return {'code': code, 'found': False, 'info': {}, 'iopv': None}
    iopv = None
    if callable(self.qmt_api.get('get_etf_iopv')):
        iopv = self.qmt_api['get_etf_iopv'](code)
        if iopv is not None and not finite_real(iopv):
            raise ValueError('invalid QMT ETF IOPV')
        iopv = self._core_json_safe(iopv)
    return {'code': code, 'found': True, 'info': self._core_json_safe(info), 'iopv': iopv}

def _core_check_extension_name(self, name, value):
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise QmtReadInputError(name + ' must not contain ASCII control characters')

def _handle_get_industry_info(self, params):
    mode = self._core_text(params, 'mode', '').strip()
    if mode == 'stock':
        code = self._core_text(params, 'code', '').strip()
        standard = self._core_text(params, 'standard', 'SW').strip().upper()
        if not code:
            raise QmtReadInputError('code is required')
        if standard not in ('SW', 'CSRC'):
            raise QmtReadInputError('standard must be SW or CSRC')
        if not self._core_instrument_exists(code):
            return {'found': False}
        ind = self._core_call_global('get_industry_name_of_stock', standard, code)
        if ind is not None and not isinstance(ind, str):
            raise TypeError('invalid QMT industry')
        return {'code': code, 'standard': standard, 'industry': ind if ind and ind.strip() else None}
    if mode == 'members':
        industry = self._core_text(params, 'industry', '')
        self._core_check_extension_name('industry', industry)
        industry = industry.strip()
        if not industry:
            raise QmtReadInputError('industry is required')
        stocks = self._core_call_ctx('get_industry', industry)
        return {'industry': industry, 'stocks': self._core_string_list(stocks)}
    raise QmtReadInputError('mode must be stock or members')

def _core_string_list(self, value):
    if not isinstance(value, (list, tuple)) or any(not isinstance(item, str) or not item for item in value):
        raise TypeError('invalid QMT string list')
    return list(value)

def _handle_get_sector_tree(self, params):
    sector = self._core_text(params, 'sector', '')
    self._core_check_extension_name('sector', sector)
    sector = sector.strip()
    raw = self._core_call_global('get_sector_list', sector)
    if not isinstance(raw, (list, tuple)):
        raise TypeError('invalid QMT sector tree')
    if len(raw) == 2 and not all(isinstance(item, str) for item in raw):
        leaf_sectors, sub_sectors = (self._core_string_list(part) for part in raw)
    else:
        leaf_sectors, sub_sectors = [], self._core_string_list(raw)
    return {'sector': sector, 'leaf_sectors': leaf_sectors, 'sub_sectors': sub_sectors}

def _handle_get_index_weight(self, params):
    index_code = self._core_text(params, 'index_code', '').strip()
    stock_code = self._core_text(params, 'stock_code', '').strip()
    if not index_code or not stock_code:
        raise QmtReadInputError('index_code and stock_code are required')
    self._core_check_code(stock_code)
    if not self._core_instrument_exists(index_code):
        return {'found': False}
    if stock_code.upper() != index_code.upper() and not self._core_instrument_exists(stock_code):
        return {'found': False}
    weight = self._core_call_ctx('get_weight_in_index', index_code, stock_code)
    if not finite_real(weight) or not 0 <= weight <= 100:
        raise ValueError('invalid QMT index weight')
    if weight == 0 and (self._core_kind('is_stock', index_code) or self._core_kind('is_fund', index_code)):
        raise QmtReadInputError('index_code identifies a stock or fund')
    return {'index_code': index_code, 'stock_code': stock_code, 'weight': float(weight),
            'unit': 'percent', 'weight_status': 'reported' if weight else 'zero_unclassified'}

def _core_text(self, params, name, default=''):
    value = params.get(name, default)
    if type(value) is not str:
        raise QmtReadInputError(name + ' must be a string')
    return value

def _core_check_code(self, code):
    import re
    if type(code) is not str or not re.fullmatch(r'(?:[0-9]{6}\.(?:SH|SZ|BJ)|[0-9]{5}\.HK)', code):
        raise QmtReadInputError('invalid security code')

def _core_kind(self, method, code):
    value = self._core_call_ctx(method, code)
    if type(value) is not bool:
        raise TypeError('invalid QMT instrument classification')
    return value

def _core_instrument_exists(self, code):
    from collections.abc import Mapping
    self._core_check_code(code)
    detail = self.market_data.get_instrument(code, strict=True)
    if detail is None:
        return False
    if not isinstance(detail, Mapping):
        raise TypeError('invalid QMT instrument detail')
    if all(value is None or (isinstance(value, str) and not value.strip()) for value in detail.values()):
        return False
    symbol, _, market = code.upper().partition('.')
    identity = detail.get('InstrumentID'), detail.get('ExchangeID')
    if any(not isinstance(value, str) for value in identity):
        raise ValueError('missing QMT instrument identity')
    if tuple(value.strip().upper() for value in identity) != (symbol, market):
        raise ValueError('mismatched QMT instrument identity')
    return True

def _core_date(self, value):
    from datetime import datetime, timedelta, timezone
    import re
    if type(value) is not str or not re.fullmatch(r'[0-9]{8}', value):
        raise QmtReadInputError('date must be YYYYMMDD')
    try:
        parsed = datetime.strptime(value, '%Y%m%d').date()
    except ValueError:
        raise QmtReadInputError('invalid calendar date') from None
    if parsed > datetime.now(timezone(timedelta(hours=8))).date():
        raise QmtReadInputError('date must not be later than today')
    return parsed

def _core_history_args(self, params, max_codes, turnover=False):
    from calendar import monthrange
    codes = params.get('stock_list')
    if not isinstance(codes, list) or not 1 <= len(codes) <= max_codes:
        raise QmtReadInputError('stock_list requires 1..%d codes' % max_codes)
    for code in codes:
        self._core_check_code(code)
    start_time, end_time = params.get('start_time'), params.get('end_time')
    start, end = self._core_date(start_time), self._core_date(end_time)
    if start > end:
        raise QmtReadInputError('start_time must not be later than end_time')
    if turnover and len(codes) == 1:
        year = start.year + 40
        if end.year >= year and end > start.replace(year=year, day=min(start.day, monthrange(year, start.month)[1])):
            raise QmtReadInputError('single-code turnover window must be at most 40 years')
    elif len(codes) * ((end - start).days + 1) > 36500:
        raise QmtReadInputError('query budget exceeds 36500 code-days')
    return [code.strip() for code in codes], start_time, end_time

def _handle_get_turnover_rate(self, params):
    codes, start_time, end_time = self._core_history_args(params, 50, turnover=True)
    import pandas as pd

    raw = self._core_call_ctx('get_turnover_rate', codes, start_time, end_time)
    if isinstance(raw, pd.DataFrame) and raw.index.is_unique and raw.columns.is_unique:
        values = {code: dict(zip(raw.index, raw[code])) for code in raw.columns}
    elif isinstance(raw, dict):
        values = raw
    else:
        raise TypeError('invalid QMT turnover response')
    out = {}
    for code, series in values.items():
        if code not in codes or not isinstance(series, dict):
            raise ValueError('invalid QMT turnover security or series')
        out[code] = normalized = {}
        for date, value in series.items():
            self._core_report_date(date)
            if finite_real(value):
                normalized[str(date)] = self._core_json_safe(value)
            elif value is None or (pd.api.types.is_scalar(value) and pd.isna(value)):
                normalized[str(date)] = None
            else:
                raise ValueError('invalid QMT turnover value')
    missing = [
        code for code in dict.fromkeys(codes)
        if not any(value is not None for value in (out.get(code) or {}).values())
    ]
    return {'start_time': start_time, 'end_time': end_time, 'data': out,
            'missing_codes': missing, 'unit': 'decimal'}

def _core_report_date(self, value):
    from datetime import date, datetime
    from numbers import Integral
    import re
    if isinstance(value, date):
        return value.strftime('%Y-%m-%d')
    if isinstance(value, Integral) and not isinstance(value, bool):
        value = str(int(value))
    if isinstance(value, str):
        if re.fullmatch(r'[0-9]{8}', value):
            return datetime.strptime(value, '%Y%m%d').date().isoformat()
        iso = re.fullmatch(
            r'([0-9]{4}-[0-9]{2}-[0-9]{2})(?:[ T]([0-9]{2}:[0-9]{2})'
            r'(?::([0-9]{2})(?:[.,][0-9]+)?)?(Z|[+-][0-9]{2}:?[0-9]{2})?)?', value)
        if iso:
            day, hour_minute, seconds, offset = iso.groups()
            if hour_minute:
                datetime.strptime(hour_minute, '%H:%M')
            if seconds:
                datetime.strptime(seconds, '%S')
            if offset and offset != 'Z':
                datetime.strptime(offset[1:].replace(':', ''), '%H%M')
            return datetime.strptime(day, '%Y-%m-%d').date().isoformat()
    raise ValueError('invalid QMT report date')

def _core_holder_count(self, raw, codes):
    import pandas as pd
    if not isinstance(raw, pd.DataFrame) or not raw.columns.is_unique:
        raise TypeError('invalid QMT holder count frame')
    if not len(raw.index):
        return []
    required = ('stockCode', 'timetag')
    numbers = ('holdNum', 'AHoldNum', 'BHoldNum', 'HHoldNum',
               'uncirculatedHoldNum', 'circulatedHoldNum')
    records = []
    for index, row in raw.iterrows():
        code, timetag = (row[name] for name in required)
        if not isinstance(code, str) or code not in codes or pd.isna(timetag):
            raise ValueError('invalid QMT holder count identity')
        self._core_report_date(timetag)
        stamp = str(timetag)
        record = {'_index': self._core_json_safe(index), 'stockCode': code, 'timetag': stamp}
        for name in numbers:
            value = row.get(name)
            if finite_real(value) and value >= 0:
                record[name] = self._core_json_safe(value)
            elif value is None or (pd.api.types.is_scalar(value) and pd.isna(value)):
                record[name] = None
            else:
                raise ValueError('invalid QMT holder count')
        records.append(record)
    return records

def _core_top10(self, raw, codes):
    from collections.abc import Mapping, Sequence
    from numbers import Integral
    import numpy as np

    def vector(value):
        return (isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray))
                or isinstance(value, np.ndarray) and value.ndim == 1)

    if not isinstance(raw, Mapping):
        raise TypeError('invalid QMT top10 response')
    records = []
    for code, reports in raw.items():
        if code not in codes or not isinstance(reports, Mapping):
            raise ValueError('invalid QMT top10 security or report map')
        for date_key, columns in reports.items():
            date = self._core_report_date(date_key)
            if not vector(columns) or len(columns) != 10 or not all(map(vector, columns)):
                raise ValueError('invalid QMT top10 column vectors')
            if any(len(column) > len(columns[0]) for column in columns[1:]):
                raise ValueError('QMT top10 column longer than holder names')
            for position, name in enumerate(columns[0]):
                if name is None or isinstance(name, str) and not name.strip():
                    continue
                if not isinstance(name, str):
                    raise ValueError('invalid QMT holder name')
                rank = columns[6][position] if position < len(columns[6]) else None
                if isinstance(rank, bool) or not isinstance(rank, Integral) or rank <= 0:
                    raise ValueError('invalid QMT holder rank')
                record = {'stock_code': code, 'report_date': date, 'rank': int(rank), 'hold_name': name}
                for col, key, is_text in ((1, 'holder_type', True), (2, 'hold_num', False),
                                          (4, 'hold_ratio', False), (3, 'change_reason', True)):
                    value = columns[col][position] if position < len(columns[col]) else None
                    if value is not None and not (isinstance(value, str) if is_text else finite_real(value)):
                        raise ValueError('invalid QMT holder field ' + key)
                    record[key] = self._core_json_safe(value)
                records.append(record)
    return sorted(records, key=lambda row: (row['stock_code'], row['report_date']))

def _handle_get_holders(self, params):
    mode = self._core_text(params, 'mode')
    if mode not in ('count', 'top10'):
        raise QmtReadInputError('mode must be count or top10')
    holder_type = self._core_text(params, 'holder_type', 'holder')
    if holder_type not in ('holder', 'flow_holder'):
        raise QmtReadInputError('holder_type must be holder or flow_holder')
    codes, start_time, end_time = self._core_history_args(params, 20)
    if mode == 'count':
        raw = self._core_call_ctx('get_holder_num', codes, start_time, end_time, 'report_time')
        records = self._core_holder_count(raw, codes)
        seen = {row['stockCode'] for row in records}
        result = {'mode': mode}
    else:
        raw = self._core_call_global('get_top10_holder', codes, holder_type, start_time, end_time, 'report_time')
        records = self._core_top10(raw, codes)
        seen = {row['stock_code'] for row in records}
        result = {'mode': mode, 'holder_type': holder_type}
    result.update(records=records, missing_codes=[code for code in dict.fromkeys(codes) if code not in seen])
    return result

def _handle_get_option_info(self, params):
    mode = self._core_text(params, 'mode', '').strip()
    if mode == 'chain':
        import re
        undl = self._core_text(params, 'undl_code', '').strip()
        month = self._core_text(params, 'month', '').strip()
        raw_opt_type = self._core_text(params, 'opt_type', '')
        opt_type = raw_opt_type.strip().upper()
        is_his = params.get('is_his', False)
        if type(is_his) is not bool:
            raise QmtReadInputError('is_his must be a boolean')
        if is_his:
            raise QmtReadInputError('is_his is unsupported for expiry-month queries')
        if opt_type not in ('', 'CALL', 'PUT'):
            raise QmtReadInputError('opt_type must be CALL or PUT')
        self._core_check_code(undl)
        if month:
            if not re.fullmatch(r'[0-9]{4}(?:0[1-9]|1[0-2])', month):
                raise QmtReadInputError('month must be YYYYMM with a month from 01 to 12')
            contracts = self._core_call_ctx('get_option_list', undl, month, opt_type, False)
        else:
            if opt_type:
                raise QmtReadInputError('month is required to filter by opt_type or is_his')
            contracts = self._core_call_ctx('get_option_undl_data', undl)
        return {'undl_code': undl, 'month': month, 'opt_type': opt_type, 'contracts': self._core_string_list(contracts)}
    if mode == 'detail':
        code = self._core_text(params, 'code', '').strip()
        import re
        if not re.fullmatch(r'[0-9]{8}\.(?:SHO|SZO)', code):
            raise QmtReadInputError('invalid option code')
        detail = self._core_call_ctx('get_option_detail_data', code)
        if detail is not None and not isinstance(detail, dict):
            raise TypeError('invalid QMT option detail')
        if not detail:
            return {'code': code, 'detail': {}, 'undl_code': None, 'iv': None}
        undl = self._core_call_ctx('get_option_undl', code)
        if undl is not None and not isinstance(undl, str):
            raise TypeError('invalid QMT option underlying')
        if undl in ('', '.'):
            undl = None
        iv = self._core_call_ctx('get_option_iv', code)
        iv = float(iv) if finite_real(iv) and iv > 0 else None
        return {'code': code, 'detail': self._core_json_safe(detail), 'undl_code': self._core_json_safe(undl), 'iv': self._core_json_safe(iv)}
    if mode in ('bsm_price', 'bsm_iv'):
        opt_type, spot, strike = (params.get(key) for key in ('opt_type', 'target_price', 'strike_price'))
        rate, days = params.get('risk_free'), params.get('days')
        sigma, price = params.get('sigma'), params.get('opt_price')
        lower, upper = validate_bsm(mode, opt_type, spot, strike, rate, days,
                                    sigma, price, params.get('dividend', 0.0))
        args = (rate, sigma, days) if mode == 'bsm_price' else (price, rate, days)
        value = self._core_call_ctx(mode, opt_type, spot, strike, *args)
        if mode == 'bsm_iv':
            if not finite_real(value) or value <= 0:
                raise RuntimeError('QMT could not produce a positive IV')
        elif (not finite_real(value) or value < 0 or value < lower - rounding_tol(value, lower)
              or value > upper + rounding_tol(value, upper)):
            raise ValueError('invalid QMT theoretical option price')
        return {'mode': mode, 'value': float(value)}
    raise QmtReadInputError('mode must be chain, detail, bsm_price or bsm_iv')

def _handle_get_future_info(self, params):
    code = self._core_text(params, 'code', '').strip()
    import re
    if not re.fullmatch(r'[A-Za-z]{1,4}00\.(?:IF|SF|DF|ZF|INE|GF)', code):
        raise QmtReadInputError('invalid continuous futures code')
    main_contract = self._core_call_ctx('get_main_contract', code)
    if main_contract is not None and not isinstance(main_contract, str):
        raise TypeError('invalid QMT main contract')
    if main_contract is None or main_contract.strip() in ('', '0'):
        return {'code': code, 'found': False}
    main_contract = main_contract.strip()
    prefix, _, market = code.partition('.')
    if main_contract.split('.', 1)[0].lower() == prefix.lower():
        return {'code': code, 'found': False}
    target = main_contract if '.' in main_contract or not market else main_contract + '.' + market
    expire_date = self._core_json_safe(self._core_call_ctx('get_contract_expire_date', target))
    if not expire_date or str(expire_date).strip() in ('', '0', '99999999'):
        return {'code': code, 'found': False}
    multiplier = self._core_call_ctx('get_contract_multiplier', target)
    if not finite_real(multiplier) or multiplier <= 0:
        raise ValueError('invalid QMT contract multiplier')
    return {
        'code': code,
        'found': True,
        'main_contract': self._core_json_safe(main_contract),
        'contract_code': target,
        'multiplier': self._core_json_safe(multiplier),
        'expire_date': expire_date,
    }

def _handle_get_quote_extended(self, params):
    code = self._core_text(params, 'code', '').strip()
    if not code:
        raise QmtReadInputError('code is required')
    if not self._core_instrument_exists(code):
        return {'code': code, 'found': False}
    market = code.split('.', 1)[1] if '.' in code else 'SH'
    def _quote_field(method_name, *args):
        value = self._core_call_ctx(method_name, *args)
        if not finite_real(value):
            raise ValueError('invalid QMT quote field ' + method_name)
        return self._core_json_safe(value)
    is_stock = self._core_kind('is_stock', code)
    is_fund = self._core_kind('is_fund', code)
    shares = is_stock or is_fund
    float_caps = self._core_call_ctx('get_float_caps', code)
    total_share = self._core_call_ctx('get_total_share', code)
    open_date = self._core_call_ctx('get_open_date', code)
    if not all(map(finite_real, (float_caps, total_share, open_date))):
        raise ValueError('invalid QMT quote numeric field')
    market_time = None
    if callable(self.qmt_api.get('get_market_time')):
        market_time = self._core_json_safe(self.qmt_api['get_market_time'](market))
    return {
        'code': code,
        'found': True,
        'units': {'svol_bvol': 'lots_100_shares_or_10_cb_bonds',
                  'risk_free_rate': 'percent', 'market_time': 'HHMMSS',
                  'float_caps_total_share': 'shares' if shares else None},
        'svol': _quote_field('get_svol', code),
        'bvol': _quote_field('get_bvol', code),
        'is_suspended': self._core_kind('is_suspended_stock', code),
        'float_caps': self._core_json_safe(float_caps) if shares or float_caps > 0 else None,
        'total_share': self._core_json_safe(total_share) if shares or total_share > 0 else None,
        'last_close': _quote_field('get_last_close', code),
        'open_date': self._core_json_safe(open_date) if open_date > 0 else None,
        'is_stock': is_stock,
        'is_fund': is_fund,
        'market_time': market_time,
        'risk_free_rate': _quote_field('get_risk_free_rate', -1),
    }

def _handle_get_history_meta(self, params):
    mode = self._core_text(params, 'mode', '').strip()
    if mode == 'st':
        code = self._core_text(params, 'code', '').strip()
        self._core_check_code(code)
        return {'mode': 'st', 'code': code, 'data': self._core_json_safe(self._core_call_ctx('get_his_st_data', code))}
    if mode == 'index_weight':
        index_code = self._core_text(params, 'index_code', '').strip()
        self._core_check_code(index_code)
        return {'mode': 'index_weight', 'index_code': index_code, 'data': self._core_json_safe(self._core_call_ctx('get_his_index_data', index_code))}
    if mode == 'contracts':
        market = self._core_text(params, 'market', 'SHO').strip().upper()
        if market not in ('SHO', 'SZO', 'IF', 'SF', 'DF', 'ZF', 'INE', 'GF', 'SH', 'SZ'):
            raise QmtReadInputError('invalid contract market')
        return {'mode': 'contracts', 'market': market, 'data': self._core_string_list(self._core_call_ctx('get_his_contract_list', market))}
    if mode == 'sector':
        sector = self._core_text(params, 'sector', '')
        self._core_check_extension_name('sector', sector)
        sector = sector.strip()
        date = params.get('date')
        self._core_date(date)
        if not sector:
            raise QmtReadInputError('sector is required')
        return {'mode': 'sector', 'sector': sector, 'date': date, 'stocks': self._core_string_list(self._core_call_ctx('get_stock_list_in_sector', sector, date))}
    raise QmtReadInputError('mode must be st, index_weight, contracts or sector')

def _handle_get_ipo_info_ext(self, params):
    ipo_type = self._core_text(params, 'ipo_type', '').strip().upper()
    if ipo_type not in ('', 'STOCK', 'BOND'):
        raise QmtReadInputError('invalid IPO type')
    if ipo_type:
        raw = self._core_call_global('get_ipo_data', ipo_type)
    else:
        raw = self._core_call_global('get_ipo_data')
    if not isinstance(raw, (dict, list, tuple)):
        raise TypeError('invalid QMT IPO data')
    return {'ipo_type': ipo_type, 'data': self._core_json_safe(raw)}
'''


def _mapping(tree):
    return next(n for n in tree.body if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == '_MODULE_FUNCS' for t in n.targets))


def _module_sources(tree):
    mapping = _mapping(tree)
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    sources = {}
    for key, value in zip(mapping.value.keys, mapping.value.values):
        body = [copy.deepcopy(n) for n in functions[value.id].body if not isinstance(n, ast.Global)]
        sources[ast.literal_eval(key)] = (ast.unparse(ast.Module(body=body, type_ignores=[])) + '\n').encode()
    return sources


def _encoded_ascii(value):
    # Inline the configuration without its literal text or a terminal filesystem lookup.
    return 'bytes(%r).decode("ascii")' % (tuple(value.encode('ascii')),)


def _patch_rpc(source, key, *, encode_config=False):
    tree = ast.parse(source)
    # These were per-test financial authorization and must not survive.
    remove = {'ACCOUNT','DAY','CODE','validate_manifest','FixedTradeGuard','_DEMO_FIXED_MANIFEST'}
    tree.body = [n for n in tree.body if not (
        isinstance(n,(ast.FunctionDef,ast.ClassDef)) and n.name in remove
        or isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id in remove for t in n.targets))]
    tree.body[:0] = ast.parse(
        'from .qmt_core_auth import ExecutionGate, AUTH_PARAM\n'
        '_QMT_CORE_KEY = ' + (_encoded_ascii(key) if encode_config and key is not None else repr(key)) + '\n'
        '_QMT_CORE_READS = ' + repr(READ_METHODS) + '\n'
        '_QMT_CORE_SIGNED = ' + repr(SIGNED_METHODS)).body
    shared_bsm = Path(__file__).resolve().parents[1] / 'src/qmt_bridge/readonly_bsm.py'
    tree.body[:0] = ast.parse(shared_bsm.read_text(encoding='utf-8')).body
    tree.body[:0] = ast.parse('_QMT_EXTENDED_READS = ' + repr(EXTENDED_READ_METHODS)).body
    handlers = next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name == 'BigQmtRpcHandlers')
    if any(isinstance(n,ast.FunctionDef) and n.name.startswith('_core_') for n in handlers.body):
        raise ValueError('base already contains core authorization; do not layer builds')
    handlers.body.extend(ast.parse(CORE_METHODS).body)
    init = next(n for n in handlers.body if isinstance(n,ast.FunctionDef) and n.name == '__init__')
    init.body.extend(ast.parse('self._qmt_core_gate = ExecutionGate(_QMT_CORE_KEY, str(self.account_id))').body)
    handle = next(n for n in handlers.body if isinstance(n,ast.FunctionDef) and n.name == 'handle')
    begin = next(i for i,n in enumerate(handle.body) if isinstance(n,ast.If) and "('submit_order', 'cancel_order')" in ast.unparse(n.test))
    end = next(i for i,n in enumerate(handle.body) if isinstance(n,ast.Assign)
               and any(isinstance(t,ast.Attribute) and t.attr == '_last_server_error' for t in n.targets))
    handle.body[begin:end] = ast.parse(
        "params = self._core_validate(self.account_id, method, params, consume=method in _QMT_CORE_SIGNED)\n"
        "if method == 'control_probe':\n    return dict(authenticated=True, native_calls=0, **self._core_gate().metadata())").body
    info = next(n for n in handlers.body if isinstance(n,ast.FunctionDef) and n.name == '_handle_get_deployment_info')
    info.body = [n for n in info.body if not (isinstance(n,ast.Expr) and isinstance(n.value,ast.Call)
                 and isinstance(n.value.func,ast.Attribute) and n.value.func.attr == 'update'
                 and 'demo_phase' in ast.unparse(n))]
    info.body[-1:-1] = ast.parse("info.update(bridge_family=" + repr(FAMILY) + ", core_protocol=1, source_commit='07642cd67612c81f5e4501085a66bb362066a6ea', native_sdk_enabled=False, business_in_qmt=False)\ninfo['execution_authorization'] = self._core_gate().metadata()").body
    info.body[-1:-1] = ast.parse("info['pipe_transport_version'] = '0.3.78'").body
    info.body[-1:-1] = ast.parse("info['hk_connect_positions'] = True").body
    service = next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name == 'RedisPubSubRpcService')
    deadline = next(n for n in service.body if isinstance(n, ast.FunctionDef) and n.name == '_client_deadline')
    deadline.body[:0] = ast.parse('''
if 'deadline_at' in request and request.get('method') in _QMT_EXTENDED_READS:
    absolute = request['deadline_at']
    timeout = request.get('timeout_seconds')
    received = request.get('_received_at')
    if any(type(value) not in (int, float) or not finite_real(value) or value <= 0
           for value in (absolute, timeout, received)) or timeout > 120:
        raise QmtReadInputError('invalid extended read deadline')
    return min(absolute, received + timeout - min(self.expire_margin_seconds, timeout * 0.25))
''').body
    process = next(n for n in service.body if isinstance(n,ast.FunctionDef) and n.name == 'process_request')
    claim = next(i for i,n in enumerate(process.body) if isinstance(n,ast.Assign)
                 and any(isinstance(t,ast.Name) and t.id == 'order_key' for t in n.targets))
    process.body[claim:claim] = ast.parse('''
try:
    if method in _QMT_EXTENDED_READS and 'deadline_at' in request:
        self._client_deadline(request)
    self.handlers._core_validate(account_id, method, request.get('params', {}), consume=False, request_id=request_id)
except Exception as exc:
    response = dict(schema_version=1,request_id=request_id,account_id=account_id,method=method,
                    ok=False,data=None,error=type(exc).__name__+': '+str(exc),server_error='')
    try:
        self._publish_response(request,response)
    except Exception:
        pass
    return response
''').body
    ast.fix_missing_locations(tree)
    return (ast.unparse(tree) + '\n').encode()


def build(base_source, account_id, pipe_name, control_key, tools_dir, prune=True, *, encode_config=False):
    if not account_id.isascii() or not account_id.isdigit() or not 4 <= len(account_id) <= 24:
        raise ValueError('explicit account identity required')
    if not pipe_name or not all(c.isascii() and (c.isalnum() or c == '_') for c in pipe_name):
        raise ValueError('invalid local pipe prefix')
    if control_key is not None and (not control_key.isascii() or len(control_key) < 32):
        raise ValueError('use a private controller key of at least32 ASCII characters')
    tree = ast.parse(base_source)
    sources = _module_sources(tree)
    # Adopt only the reviewed pipe fixes; all other embedded SDK modules stay .71.
    sources['bigqmt_signal_trader/transports/pipe_transport.py'] = (
        Path(__file__).resolve().parents[1] / 'src/qmt_bridge/pipe_transport.py').read_bytes()
    rpc = 'bigqmt_signal_trader/redis_rpc.py'
    sources[rpc] = _patch_rpc(sources[rpc].decode(), control_key, encode_config=encode_config)
    market_module = 'bigqmt_signal_trader/adapters/market_bigqmt.py'
    market_tree = ast.parse(sources[market_module])
    market_class = next(n for n in market_tree.body if isinstance(n, ast.ClassDef)
                        and n.name == 'BigQmtMarketDataProvider')
    instrument = next(n for n in market_class.body if isinstance(n, ast.FunctionDef)
                      and n.name == 'get_instrument')
    instrument.args.kwonlyargs.append(ast.arg(arg='strict'))
    instrument.args.kw_defaults.append(ast.Constant(False))
    instrument.body[-1:] = ast.parse('return data if strict else (data or {})').body
    ast.fix_missing_locations(market_tree)
    sources[market_module] = (ast.unparse(market_tree) + '\n').encode()
    sources['bigqmt_signal_trader/adapter_factory.py'] = CORE_ADAPTERS.encode()
    sources['bigqmt_signal_trader/qmt_core_auth.py'] = (Path(__file__).resolve().parents[1] / 'src/qmt_bridge/pipe_auth.py').read_bytes()
    strategy_name = 'bigqmt_signal_trader_strategy.py'
    st = ast.parse(sources[strategy_name])
    for n in ast.walk(st):
        if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == '_EXTRA_QMT_GLOBAL_FUNCS' for t in n.targets):
            existing = ast.literal_eval(n.value)
            merged = tuple(existing) + tuple(x for x in EXTRA_READONLY_GLOBALS if x not in existing)
            n.value = ast.parse(repr(merged), mode='eval').body
    adjust = next(n for n in st.body if isinstance(n,ast.FunctionDef) and n.name == 'adjust')
    # Drain native RPC/events only: no signal app, automatic reload/downloads.
    adjust.body = ast.parse("_record_adjust_tick()\n_record_adjust_source(_source)\nconfig = _build_config()\n_adjust_phase('drain', _drain_rpc_service, config)\n_adjust_phase('exec_hold', _flush_held_presysid_orders, config)\nreturn None").body
    ast.fix_missing_locations(st)
    sources[strategy_name] = (ast.unparse(st) + '\n').encode()
    runtime_name = 'bigqmt_signal_trader_redis_rpc_runtime.py'
    rt = ast.parse(sources[runtime_name])
    for n in ast.walk(rt):
        if isinstance(n,ast.Dict):
            for i,k in enumerate(n.keys):
                if isinstance(k,ast.Constant) and k.value == 'allowed_methods':
                    n.values[i] = ast.parse(repr(list(READ_METHODS + SIGNED_METHODS)),mode='eval').body
                if isinstance(k,ast.Constant) and k.value == 'allow_order_methods':
                    n.values[i] = ast.Constant(control_key is not None)
    ast.fix_missing_locations(rt)
    sources[runtime_name] = (ast.unparse(rt) + '\n').encode()
    before = set(sources)
    if prune:
        sources = prune_pipe_sources(sources)
    sys.path.insert(0,str(Path(tools_dir).resolve()))
    flat = importlib.import_module('build_no_redis_single_file_flat')
    if Path(flat.__file__).resolve().parent != Path(tools_dir).resolve():
        raise ValueError('builder imported from a different source tree')
    block = ast.parse(flat.module_funcs_block(sources, {}))
    mapping = _mapping(tree)
    first = min(i for i,n in enumerate(tree.body) if isinstance(n,ast.FunctionDef) and n.name in {v.id for v in mapping.value.values})
    old_account = next(ast.literal_eval(n.value) for n in tree.body[:first] if isinstance(n,ast.Assign)
                       and any(isinstance(t,ast.Name) and t.id == 'BIGQMT_ACCOUNT_ID' for t in n.targets))
    config = [copy.deepcopy(n) for n in tree.body[:first] if isinstance(n,ast.Assign)
              and any(isinstance(t,ast.Name) and t.id.startswith('BIGQMT_') for t in n.targets)]
    # STOCK stays the default for everything; the HK Connect types only let get_positions name them (_core_validate).
    for n in config:
        if any(isinstance(t,ast.Name) and t.id == 'BIGQMT_ACCOUNT_TYPE' for t in n.targets):
            if ast.literal_eval(n.value) != 'STOCK':
                raise ValueError('base account type must be STOCK')
            n.value = ast.parse(repr(['STOCK', 'HUGANGTONG', 'SHENGANGTONG']), mode='eval').body
    config.extend(ast.parse("_SHELL_CONFIG = {'BIGQMT_ACCOUNT_ID': BIGQMT_ACCOUNT_ID, 'BIGQMT_ACCOUNT_TYPE': BIGQMT_ACCOUNT_TYPE, 'BIGQMT_REDIS_CONFIG': BIGQMT_REDIS_CONFIG}").body)
    config_dict = next(n.value for n in config if any(isinstance(t,ast.Name) and t.id == 'BIGQMT_REDIS_CONFIG' for t in n.targets))
    for i,k in enumerate(config_dict.keys):
        if isinstance(k,ast.Constant) and k.value == 'rpc_allow_order_methods':
            config_dict.values[i] = ast.Constant(control_key is not None)
        if isinstance(k,ast.Constant) and k.value == 'pipe':
            config_dict.values[i] = ast.parse(repr({'pipe_name':pipe_name}),mode='eval').body
    imports = [copy.deepcopy(n) for n in tree.body[:first] if isinstance(n,(ast.Import,ast.ImportFrom))]
    cold = ast.parse("_core_roots = ('bigqmt_signal_trader','bigqmt_signal_trader_strategy','bigqmt_signal_trader_redis_rpc_runtime','bigqmt_signal_trader_local_config','bigqmt_no_redis')\nif any(any(n==r or n.startswith(r+'.') for r in _core_roots) for n in sys.modules):\n    raise RuntimeError('Core update requires a clean QMT session; no hot replacement')").body
    tail = copy.deepcopy(tree.body[tree.body.index(mapping)+1:])
    tail = [n for n in tail if not (isinstance(n,ast.FunctionDef) and n.name in ('_clear_local_modules','_stop_previous_rpc_service'))]
    for n in tail:
        if isinstance(n,ast.FunctionDef) and n.name == '_capture_qmt_api':
            n.body = ast.parse('return _runtime.capture_qmt_injected_funcs(globals())').body
        if isinstance(n,ast.Try) and any(isinstance(c,ast.Assign) and any(isinstance(t,ast.Name) and t.id == 'qmt_extra' for t in c.targets) for c in n.body):
            n.body = ast.parse("qmt_extra = _runtime.capture_qmt_injected_funcs(globals())\n_runtime.bind_runtime_api(passorder_func=globals().get('passorder'), cancel_func=globals().get('cancel'), get_trade_detail_data_func=globals().get('get_trade_detail_data'), extra_funcs=qmt_extra or None)").body
    result = ast.Module(body=[ast.Expr(value=ast.Constant('Stable QMT pipe core. Business, allocation, tests and durable reconciliation run outside QMT.'))]+imports+cold+config+block.body+tail,type_ignores=[])
    class RewriteAccount(ast.NodeTransformer):
        def visit_Constant(self,n):
            if n.value == old_account:
                if encode_config:
                    return ast.parse(_encoded_ascii(account_id), mode='eval').body
                n.value = account_id
            if n.value == 'qmt_ro_demo_20261014':
                n.value = pipe_name
            return n
    RewriteAccount().visit(result)
    ast.fix_missing_locations(result)
    output = '# coding:gbk\n'+ast.unparse(result)+'\n'
    ast.parse(output,feature_version=(3,6))
    compile(output,'QMT_CORE.py','exec')
    report = dict(bridge_family=FAMILY,pipe_name=pipe_name,
                  module_count=len(sources)+1,removed_modules=sorted(before-set(sources)),
                  writes_require_signed_control=control_key is not None,native_sdk_enabled=False,
                  signal_loop_enabled=False,auto_reload_enabled=False,core_protocol=1,
                  pipe_transport_version='0.3.78', hk_connect_positions=True,
                  fixed_test_manifests_in_qmt=False,live_validation='NOT_RUN')
    return output, report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--base',type=Path,required=True)
    p.add_argument('--tools-dir',type=Path,required=True)
    p.add_argument('--account-id')
    p.add_argument('--pipe-name')
    p.add_argument('--controller-key-file',type=Path)
    p.add_argument('--env-file',type=Path)
    p.add_argument('--market-env',type=Path)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    from_env = a.env_file is not None or a.market_env is not None
    if from_env and (not a.env_file or not a.market_env or a.account_id is not None
                     or a.pipe_name is not None or a.controller_key_file is not None):
        p.error('use --env-file and --market-env together for a market build')
    if not from_env and (a.account_id is None or a.pipe_name is None):
        p.error('--account-id and --pipe-name are required for an explicit build')
    copy_path=a.output.with_name(a.output.stem+'_COPY_UTF8.txt')
    phase = 'configuration'
    try:
        if from_env:
            from dotenv import dotenv_values

            local = dotenv_values(a.env_file, interpolate=False)
            market = dotenv_values(a.market_env, interpolate=False)
            backend = market.get('QMT_BACKEND')
            if market.get('QMT_ROLE') != 'market' or backend not in ('core', 'core_readonly'):
                raise ValueError('market build requires a market core configuration')
            account_id, pipe_name = local['ACCOUNT_ID'], market['QMT_CORE_PIPE_NAME']
            key = Path(market['QMT_CORE_KEY_FILE']).read_text(encoding='ascii').strip() if backend == 'core' else None
            if backend == 'core' and not key:
                raise ValueError('market core requires its configured key')
        else:
            account_id, pipe_name = a.account_id, a.pipe_name
            key = a.controller_key_file.read_text(encoding='utf-8').strip() if a.controller_key_file else None

        phase = 'source build'
        with tokenize.open(a.base) as f:
            source = f.read()
        output, report = build(source, account_id, pipe_name, key, a.tools_dir, encode_config=from_env)
        if from_env and (account_id in output or (key is not None and key in output)):
            raise ValueError('generated source contains literal configuration')
        gbk, utf8 = output.encode('gbk'), output.encode('utf-8')
        phase = 'output write'
        a.output.parent.mkdir(parents=True, exist_ok=True)
        if a.output.exists() or copy_path.exists():
            raise FileExistsError('output already exists')
        with a.output.open('xb') as f:
            f.write(gbk)
        with copy_path.open('xb') as f:
            f.write(utf8)
        if not from_env:
            a.output.with_suffix('.build.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    except Exception as exc:
        p.exit(1, 'Core build failed during %s (%s).\n' % (phase, type(exc).__name__))
    if from_env:
        report.pop('pipe_name')
    print(json.dumps(dict(output=str(a.output),copy=str(copy_path),**report)))


if __name__=='__main__':
    main()
