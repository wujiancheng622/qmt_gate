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

READ_METHODS = (
    'ping', 'get_deployment_info', 'probe_capabilities', 'query_account_infos',
    'query_account_status', 'get_asset', 'get_positions', 'query_orders',
    'query_trades', 'get_value_by_order_id', 'get_ticks', 'get_instrument',
    'get_trading_dates', 'get_trading_calendar', 'get_market_data_ex',
    'get_market_data', 'get_stock_list_in_sector', 'get_sector_list',
    'get_divid_factors', 'get_history_trade_detail_data',
    'subscribe_whole_quote', 'unsubscribe_whole_quote', 'quote_keepalive',
    'quote_subscription_status', 'get_request_outcome',
)
SIGNED_METHODS = ('submit_order', 'cancel_order', 'control_probe', 'prepare_history')
FAMILY = 'qmt-gate-core-pipe-v1'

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
    return params

def _handle_prepare_history(self, params):
    function = self.qmt_api.get('down_history_data')
    if not callable(function):
        raise RuntimeError('QMT native down_history_data is not bound')
    result = function(params['stock_code'], params['period'], params['start_time'], params['end_time'])
    return dict(native_result=result, native_function='down_history_data', history_complete=False)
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


def _patch_rpc(source, key):
    tree = ast.parse(source)
    # These were per-test financial authorization and must not survive.
    remove = {'ACCOUNT','DAY','CODE','validate_manifest','FixedTradeGuard','_DEMO_FIXED_MANIFEST'}
    tree.body = [n for n in tree.body if not (
        isinstance(n,(ast.FunctionDef,ast.ClassDef)) and n.name in remove
        or isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id in remove for t in n.targets))]
    tree.body[:0] = ast.parse(
        'from .qmt_core_auth import ExecutionGate, AUTH_PARAM\n'
        '_QMT_CORE_KEY = ' + repr(key) + '\n'
        '_QMT_CORE_READS = ' + repr(READ_METHODS) + '\n'
        '_QMT_CORE_SIGNED = ' + repr(SIGNED_METHODS)).body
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
    process = next(n for n in service.body if isinstance(n,ast.FunctionDef) and n.name == 'process_request')
    claim = next(i for i,n in enumerate(process.body) if isinstance(n,ast.Assign)
                 and any(isinstance(t,ast.Name) and t.id == 'order_key' for t in n.targets))
    process.body[claim:claim] = ast.parse('''
try:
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


def build(base_source, account_id, pipe_name, control_key, tools_dir, prune=True):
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
    sources[rpc] = _patch_rpc(sources[rpc].decode(), control_key)
    sources['bigqmt_signal_trader/adapter_factory.py'] = CORE_ADAPTERS.encode()
    sources['bigqmt_signal_trader/qmt_core_auth.py'] = (Path(__file__).resolve().parents[1] / 'src/qmt_bridge/pipe_auth.py').read_bytes()
    strategy_name = 'bigqmt_signal_trader_strategy.py'
    st = ast.parse(sources[strategy_name])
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
                n.value = account_id
            if n.value == 'qmt_ro_demo_20261014':
                n.value = pipe_name
            return n
    RewriteAccount().visit(result)
    ast.fix_missing_locations(result)
    output = '# coding:gbk\n'+ast.unparse(result)+'\n'
    ast.parse(output,feature_version=(3,6))
    compile(output,'QMT_CORE.py','exec')
    report = dict(bridge_family=FAMILY,account_id=account_id,pipe_name=pipe_name,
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
    p.add_argument('--account-id',required=True)
    p.add_argument('--pipe-name',required=True)
    p.add_argument('--controller-key-file',type=Path)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    key=a.controller_key_file.read_text(encoding='utf-8').strip() if a.controller_key_file else None
    with tokenize.open(a.base) as f:source=f.read()
    output,report=build(source,a.account_id,a.pipe_name,key,a.tools_dir)
    a.output.parent.mkdir(parents=True,exist_ok=True)
    with a.output.open('x',encoding='gbk',newline='\n') as f:f.write(output)
    copy_path=a.output.with_name(a.output.stem+'_COPY_UTF8.txt')
    with copy_path.open('x',encoding='utf-8',newline='\n') as f:f.write(output)
    a.output.with_suffix('.build.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(dict(output=str(a.output),copy=str(copy_path),**report)))


if __name__=='__main__':
    main()
