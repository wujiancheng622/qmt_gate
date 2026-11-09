"""Build and initialize the actual embedded core in a disposable interpreter.

All I/O/service lifecycle entry points are replaced before init. No real pipe,
QMT process, native account or shared ledger is opened by these offline tests.
"""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "data/demo_pipe_20261021/QMT_FIXED_FILL_DEMO_071.py"
TOOLS = ROOT / "data/upstream_0.3.71/tools"

CHILD = r'''
import ast, contextlib, copy, datetime, importlib.util, io, json, pathlib, sys, time, tokenize
from types import SimpleNamespace
root = pathlib.Path(sys.argv[1])
sys.path.insert(0, str(root / 'scripts'))
import build_qmt_core as builder
with tokenize.open(root / 'data/demo_pipe_20261021/QMT_FIXED_FILL_DEMO_071.py') as source:
    base = source.read()
key = 'offline-builder-control-key-0000000000000000000'
account = '12345678'
output, build_report = builder.build(base, account, 'offline_core_no_pipe', key,
                                    root / 'data/upstream_0.3.71/tools')
ast.parse(output, feature_version=(3,6))
tree = ast.parse(output)
sources = builder._module_sources(tree)
embedded_pipe = sources['bigqmt_signal_trader/transports/pipe_transport.py'].decode()
assert ast.dump(ast.parse(embedded_pipe)) == ast.dump(ast.parse(
    (root / 'src/qmt_bridge/pipe_transport.py').read_text(encoding='utf-8')))
rpc_source = sources['bigqmt_signal_trader/redis_rpc.py'].decode()
rpc_tree = ast.parse(rpc_source)
assert not any(isinstance(n,(ast.FunctionDef,ast.ClassDef)) and n.name in
               ('FixedTradeGuard','validate_manifest') for n in ast.walk(rpc_tree))
assert '_DEMO_FIXED_MANIFEST' not in rpc_source
assert build_report['native_sdk_enabled'] is False
assert build_report['fixed_test_manifests_in_qmt'] is False
assert build_report['signal_loop_enabled'] is False
assert build_report['auto_reload_enabled'] is False
strategy_tree = ast.parse(sources['bigqmt_signal_trader_strategy.py'])
adjust = next(n for n in strategy_tree.body if isinstance(n,ast.FunctionDef) and n.name=='adjust')
adjust_text = ast.unparse(adjust)
assert 'tick_app' not in adjust_text and 'download' not in adjust_text and 'reload' not in adjust_text
assert '_drain_rpc_service' in adjust_text and '_flush_held_presysid_orders' in adjust_text
log = io.StringIO()
native_calls = []
history_calls = []
def native_forbidden(*a, **k):
    raise AssertionError('unexpected native operation during init')
def history_native(*args):
    history_calls.append(args)
    return True
ns = {'__file__': str(root / 'offline_test_core_not_installed.py'), '__name__':'offline_qmt_core',
      'passorder': native_forbidden, 'cancel': native_forbidden,
      'get_trade_detail_data': native_forbidden, 'download_history_data':history_native,
      'down_history_data':history_native}
with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
    exec(compile(output,'offline-QMT_CORE','exec'),ns)
    load = ns['_load_local_module']
    rpc = load('bigqmt_signal_trader.redis_rpc')
    auth = load('bigqmt_signal_trader.qmt_core_auth')
    strategy = load('bigqmt_signal_trader_strategy')
    models = load('bigqmt_signal_trader.models')
    # Before init, replace lifecycle entry points: instances and all dispatch
    # methods remain the real generated classes, but no wire/thread is started.
    started = []
    rpc.RedisPubSubRpcService.start = lambda self: started.append(self)
    push = load('bigqmt_signal_trader.transports.pipe_push_channel')
    push.PipeQuotePushChannel.start_publisher = lambda self: None
    pipe = load('bigqmt_signal_trader.transports.pipe_transport')
    pipe.NamedPipeTransport.start_receiving = native_forbidden
    pipe.NamedPipeTransport.send_request = native_forbidden
    class Context:
        request_id = 'offline-context'
        def set_account(self,*args): pass
        def run_time(self,*args,**kwargs): pass
    context=Context()
    ns['init'](context)
    assert started, 'core init did not construct a service: ' + log.getvalue()[-4000:]
    assert not history_calls
    active = started[-1]
    assert active.handlers.market_data.native_xtdata_enabled is False
    assert active.handlers.handle('get_deployment_info', {})['pipe_transport_version'] == '0.3.78'
    app=load('bigqmt_signal_trader.runner').get_app()
    assert app is not None and type(app).__name__=='NativeBridgeAdapters'
    assert app.market_data.native_xtdata_enabled is False
    assert app.order_gateway.context_info is context
    assert not hasattr(app,'signal_source') and not hasattr(app,'state_store') and not hasattr(app,'tick')
    assert 'bigqmt_signal_trader.app' not in sys.modules
    assert app.on_order_event(object()) is None and app.on_trade_event(object()) is None
    adapters=load('bigqmt_signal_trader.adapter_factory')
    wrapped=adapters.build_app(SimpleNamespace(context_info=context),
        {'mode':'bigqmt','account_type':'STOCK','account_id':account,
         'qmt_api':{'passorder':native_forbidden,'cancel':native_forbidden,
                    'get_trade_detail_data':native_forbidden}})
    assert wrapped.order_gateway.context_info is context
    assert wrapped.market_data.native_xtdata_enabled is False
    callbacks=[]
    original_publish=strategy._publish_exec_event
    strategy._publish_exec_event=lambda kind,obj,context_info=None,normalized_event=None:callbacks.append(kind)
    strategy.order_callback(context,object())
    strategy.deal_callback(context,object())
    strategy._publish_exec_event=original_publish
    assert callbacks==['order','trade']
    assert all('failed:' not in line.lower() for line in log.getvalue().splitlines()), log.getvalue()[-4000:]
    info = active.handlers.handle('get_deployment_info',{})
    assert info['bridge_family'] == builder.FAMILY
    assert info['core_protocol'] == 1 and info['native_sdk_enabled'] is False
    assert info['business_in_qmt'] is False
    assert info['source_commit']=='07642cd67612c81f5e4501085a66bb362066a6ea'
    assert 'demo_phase' not in info
    assert info['execution_authorization']['auth_enabled'] is True
    assert key not in json.dumps(info)
    # HK Connect: same account id, other sub-account types, position reads only; STOCK stays the default.
    assert info['hk_connect_positions'] is True and build_report['hk_connect_positions'] is True
    hk_handlers = active.handlers
    detail_calls = []
    hk_handlers.position_provider.get_trade_detail_data = lambda acc, kind, what, *rest: detail_calls.append((kind, what)) or []
    for kind in ('HUGANGTONG', 'SHENGANGTONG'):
        hk_handlers._core_validate(account, 'get_positions', {'account_id': account, 'account_type': kind})
        hk_handlers._core_validate(account, 'query_stock_positions', {'account_id': account, 'account_type': kind})
        for method in ('get_asset', 'query_orders', 'query_trades'):
            try:
                hk_handlers._core_validate(account, method, {'account_id': account, 'account_type': kind})
                raise AssertionError(method + ' accepted ' + kind)
            except PermissionError:
                pass
        assert hk_handlers.handle('get_positions', {'account_id': account, 'account_type': kind}) == {}
    assert hk_handlers.handle('get_positions', {'account_id': account}) == {}
    assert detail_calls == [('HUGANGTONG', 'POSITION'), ('SHENGANGTONG', 'POSITION'), ('STOCK', 'POSITION')], detail_calls
    try:
        hk_handlers._core_validate(account, 'get_positions', {'account_id': account, 'account_type': 'CREDIT'})
        raise AssertionError('CREDIT accepted')
    except PermissionError:
        pass
    capture = ns['_capture_qmt_api']() if '_capture_qmt_api' in ns else ns['_runtime'].capture_qmt_injected_funcs(ns)
    assert capture['down_history_data'] is history_native
    assert capture['download_history_data'] is history_native
    # Actual embedded service/handler dispatch; only native gateway is fake.
    class Gateway:
        def submit(self, request):
            native_calls.append(request)
            return models.OrderSubmitResult('SUBMITTED', request.remark, 'offline-3819')
    gateway = Gateway()
    handlers = rpc.BigQmtRpcHandlers(account_id=account,
        market_data=SimpleNamespace(native_xtdata_enabled=False), position_provider=object(),
        order_gateway=gateway, allow_order_methods=True,
        allowed_methods=list(builder.READ_METHODS+builder.SIGNED_METHODS))
    class Transport:
        def __init__(self): self.replies=[]
        def send_response(self,request,response): self.replies.append(response)
    transport = Transport()
    service = rpc.RedisPubSubRpcService(redis_client=None,handlers=handlers,
        account_id=account,transport=transport,background_threads=False,heavy_offload=False)
    params = {'stock_code':'002236.SZ','order_type':23,'order_volume':100,'price_type':11,
              'price':1.25,'order_remark':'offline-builder-auth-only'}
    def signed(method, clean, nonce, identity, session=None):
        data=copy.deepcopy(clean)
        data['__qmt_gate_request_id__']=identity
        metadata=handlers._core_gate().metadata()
        data[auth.AUTH_PARAM]=auth.make_authorization(key,account,session or metadata['session_id'],
            method,data,nonce,int(time.time())+60)
        return data
    def request(identity, method='submit_order', data=None, envelope_account=account):
        return {'schema_version':1,'request_id':identity,'account_id':envelope_account,
                'method':method,'params':params if data is None else data}
    for bad in (request('poison-shared'), request('poison-shared',envelope_account='other')):
        response=service.process_request(bad)
        assert response['ok'] is False
        assert not service._order_requests and not native_calls
    invalid=signed('submit_order',params,'offline-bad-mac-000001','poison-shared')
    invalid[auth.AUTH_PARAM]['mac']='0'*64
    assert service.process_request(request('poison-shared',data=invalid))['ok'] is False
    assert not service._order_requests and not native_calls
    # Cancel aliases are accepted only when they name one identical contract.
    for field in ('order_sys_id','order_sysid','order_id'):
        check=signed('cancel_order',{field:'offline-contract'},'cancel-alias-'+field+'-0001',field)
        assert handlers._core_validate(account,'cancel_order',check,request_id=field)[field]=='offline-contract'
    conflicting=signed('cancel_order',{'order_sys_id':'one','order_id':'two'},
                       'cancel-conflict-nonce-0001','conflict')
    assert service.process_request(request('conflict',method='cancel_order',data=conflicting))['ok'] is False
    assert not service._order_requests and not native_calls
    probe=signed('control_probe',{},'offline-probe-nonce-0001','probe')
    response=service.process_request(request('probe',method='control_probe',data=probe))
    assert response['ok'] is True and response['data']['authenticated'] is True, response
    assert response['data']['native_calls']==0 and not native_calls
    assert not service._order_requests
    # A nonce cannot dispatch under a different request, or a different boot.
    probe_again=signed('control_probe',{},'offline-probe-nonce-0001','probe-again')
    assert service.process_request(request('probe-again',method='control_probe',data=probe_again))['ok'] is False
    crossboot=signed('control_probe',{},'offline-cross-boot-0001','oldboot',session='old-boot-session-0000000')
    assert service.process_request(request('oldboot',method='control_probe',data=crossboot))['ok'] is False
    good=signed('submit_order',params,'offline-submit-nonce-0001','poison-shared')
    first=service.process_request(request('poison-shared',data=good))
    assert first['ok'] is True, first
    assert len(native_calls)==1
    assert native_calls[0].volume==100 and native_calls[0].price==1.25
    assert native_calls[0].remark=='offline-builder-auth-only'
    cached=service.process_request(request('poison-shared',data=good))
    assert cached==first and len(native_calls)==1
    # Bad MAC cannot reveal an existing cached response either.
    assert service.process_request(request('poison-shared',data=invalid))['ok'] is False
    assert len(native_calls)==1
    outcome=service.process_request(request('lookup',method='get_request_outcome',
                                           data={'request_id':'poison-shared'}))
    assert outcome['ok'] is True and outcome['data']['request_id']=='poison-shared'
    reused_params=signed('submit_order',params,'offline-submit-nonce-0001','different-id')
    reused=service.process_request(request('different-id',data=reused_params))
    assert reused['ok'] is False and len(native_calls)==1
    # Same key material, different handler boot still rejects the old signature.
    other=rpc.BigQmtRpcHandlers(account_id=account,market_data=object(),position_provider=object(),
        order_gateway=gateway,allow_order_methods=True,allowed_methods=list(builder.READ_METHODS+builder.SIGNED_METHODS))
    try: other.handle('submit_order',good)
    except PermissionError: pass
    else: raise AssertionError('old session reached new handler boot')
    assert len(native_calls)==1
    # End-to-end through the actual external adapter, not a handwritten signer.
    sys.path.insert(0,str(root/'src'))
    from qmt_bridge.pipe_control import PipeControl, PipeControlError
    controller_submits=[]
    controller_cancels=[]
    controller_requests=[]
    class ControllerGateway:
        def submit(self, request):
            controller_submits.append(request)
            return models.OrderSubmitResult('SUBMITTED',request.remark,'offline-controller-contract')
        def cancel(self, ref, account_id):
            controller_cancels.append((ref.order_sys_id,account_id))
            return models.CancelResult(False,'offline fake ACK only')
        def query_orders(self,account_id,strategy_name): return []
        def query_trades(self,account_id,strategy_name): return []
    class Positions:
        def get_positions(self,account_id): return {}
        def get_asset(self,account_id): return models.AssetSnapshot(account_id,12345,12345)
    c_handlers=rpc.BigQmtRpcHandlers(account_id=account,
        market_data=SimpleNamespace(native_xtdata_enabled=False),position_provider=Positions(),
        order_gateway=ControllerGateway(),allow_order_methods=True,
        qmt_api={'down_history_data':history_native},
        allowed_methods=list(builder.READ_METHODS+builder.SIGNED_METHODS))
    c_service=rpc.RedisPubSubRpcService(redis_client=None,handlers=c_handlers,
        account_id=account,transport=Transport(),background_threads=False,heavy_offload=False)
    def send_control(envelope,timeout):
        controller_requests.append(copy.deepcopy(envelope))
        return c_service.process_request(envelope)
    control=PipeControl(send_control,key,account)
    assert not controller_requests
    c_info=control.fetch_deployment()
    assert c_info['bridge_family']==builder.FAMILY
    assert auth.AUTH_PARAM not in controller_requests[-1]['params']
    c_probe=control.call('control_probe',{'purpose':'offline-end-to-end'},request_id='external-probe')
    assert c_probe['authenticated'] is True and not controller_submits and not controller_cancels
    for name in ('get_positions','query_orders','query_trades'):
        result=control.call(name,request_id='query-'+name)
        assert result==({} if name=='get_positions' else [])
        assert auth.AUTH_PARAM not in controller_requests[-1]['params']
    c_params=dict(params,wait_settlement=False)
    reply=control.call('submit_order',c_params,request_id='external-submit')
    assert reply['order_sys_id']=='offline-controller-contract'
    assert len(controller_submits)==1 and not c_params.get(auth.AUTH_PARAM)
    assert control.call('submit_order',c_params,request_id='external-submit')==reply
    assert len(controller_submits)==1
    for field in ('order_volume','price'):
        bad_params=dict(c_params,**{field:True})
        identity='external-bool-'+field
        try: control.call('submit_order',bad_params,request_id=identity)
        except PipeControlError: pass
        else: raise AssertionError('signed boolean financial value accepted: '+field)
        assert (account,identity) not in c_service._order_requests
        assert controller_requests[-1]['params'][auth.AUTH_PARAM]['mac']
    assert len(controller_submits)==1
    cancel_reply=control.call('cancel_order',{'order_sys_id':'offline-controller-contract'},
                              request_id='external-cancel')
    assert cancel_reply['success'] is False
    assert controller_cancels==[('offline-controller-contract',account)]
    try:
        control.call('cancel_order',{'order_sys_id':'one','order_id':'two'},
                     request_id='external-conflicting-cancel')
    except PipeControlError: pass
    else: raise AssertionError('external conflicting cancel accepted')
    assert (account,'external-conflicting-cancel') not in c_service._order_requests
    assert len(controller_cancels)==1
    tampered_responses=[]
    def tamper_request_id(envelope,timeout):
        changed=copy.deepcopy(envelope)
        changed['request_id']='changed-after-signing'
        response=c_service.process_request(changed)
        tampered_responses.append(response)
        return response
    tampering=PipeControl(tamper_request_id,key,account)
    tampering.bind_deployment(c_info)
    try: tampering.call('submit_order',c_params,request_id='signed-original-identity')
    except PipeControlError: pass
    else: raise AssertionError('modified signed envelope identity accepted')
    assert tampered_responses[-1]['ok'] is False
    assert (account,'changed-after-signing') not in c_service._order_requests
    assert (account,'signed-original-identity') not in c_service._order_requests
    assert len(controller_submits)==1
    # Signed, bounded data preparation calls exactly the injected QMT function;
    # it neither authenticates completion nor touches the financial gateway.
    today=datetime.datetime.now().strftime('%Y%m%d')
    history={'stock_code':'510300.SH','period':'1d','start_time':today,'end_time':today}
    unsigned=c_service.process_request(request('unsigned-history',method='prepare_history',data=history))
    assert unsigned['ok'] is False and not history_calls
    prepared=control.call('prepare_history',history,request_id='external-history-once')
    assert prepared=={'native_result':True,'native_function':'down_history_data','history_complete':False}
    assert history_calls==[('510300.SH','1d',today,today)]
    too_old=(datetime.datetime.now()-datetime.timedelta(days=3661)).strftime('%Y%m%d')
    too_old_minute=(datetime.datetime.now()-datetime.timedelta(days=8)).strftime('%Y%m%d')
    future=(datetime.datetime.now()+datetime.timedelta(days=1)).strftime('%Y%m%d')
    for index,bad_history in enumerate((dict(history,start_time=too_old),
            dict(history,period='1m',start_time=too_old_minute),
            dict(history,end_time=future),dict(history,stock_code='SH'),
            dict(history,stock_code=['510300.SH']),dict(history,period='tick'))):
        try: control.call('prepare_history',bad_history,request_id='bad-history-'+str(index))
        except PipeControlError: pass
        else: raise AssertionError('invalid signed history preparation accepted')
    assert len(history_calls)==1 and len(controller_submits)==len(controller_cancels)==1
    # HK metadata uses the same explicit identity in ticks and signed history.
    # Exercise the generated handler, preserving its cash-order exclusion.
    hk_tick_calls=[]
    c_handlers.market_data.get_ticks=lambda codes: hk_tick_calls.append(codes) or {code:{'lastPrice':1} for code in codes}
    assert set(control.call('get_ticks',{'codes':['03968.HK','00939.HK']}))=={'03968.HK','00939.HK'}
    assert hk_tick_calls==[['03968.HK','00939.HK']]
    for index,code in enumerate(('03968.HK','00939.HK')):
        for period in ('1d','1m'):
            prepared=control.call('prepare_history',dict(history,stock_code=code,period=period),request_id='hk-history-'+str(index)+period)
            assert prepared['history_complete'] is False
            assert history_calls[-1]==(code,period,today,today)
        bad_order=signed('submit_order',dict(params,stock_code=code),'hk-order-nonce-000'+str(index),'hk-order-'+str(index))
        assert c_service.process_request(request('hk-order-'+str(index),data=bad_order))['ok'] is False
    for index,code in enumerate(('3968.HK','003968.HK','03968.HGT','03968.SGT','03968.HK\n','SH','０３９６８.HK')):
        response=c_service.process_request(request('bad-hk-tick-'+str(index),method='get_ticks',data={'codes':[code]}))
        assert response['ok'] is False
        try:control.call('prepare_history',dict(history,stock_code=code),request_id='bad-hk-history-'+str(index))
        except PipeControlError:pass
        else:raise AssertionError('invalid HK identity reached native history')
    assert len(hk_tick_calls)==1 and len(history_calls)==5
    assert len(controller_submits)==len(controller_cancels)==1
print('CORE_TEST_RESULT='+json.dumps({'passed':True,'build_report':build_report,
    'init_constructed_service':True,'native_false_actual_rpc_provider':True,
    'signed_probe_native_calls':0,'signed_submit_fake_calls':len(native_calls),
    'bad_auth_did_not_claim_request_id':True,'duplicate_submit_cached':True,
    'nonce_and_boot_replay_denied':True,'qmt_capture_preserved':True,
    'adjust_only_rpc_events':True,'normal_runtime_IO_started':False,
    'native_adapter_container_without_business':True,'raw_order_context_unwrapped':True,
    'native_callback_publish_preserved':True,'cancel_alias_conflict_rejected':True,
    'actual_pipe_control_adapter_end_to_end':True,'controller_async_submit_fake_calls':len(controller_submits),
    'signed_boolean_economics_denied':True,'signed_envelope_id_tamper_preclaim_denied':True,
    'bounded_signed_history_preparation_fake_calls':len(history_calls),
    'hk_market_identity_and_cash_order_exclusion':True,
    'hk_connect_position_reads_only':True,
    'history_unsigned_and_invalid_ranges_denied':True}))
'''


@pytest.fixture(scope="module")
def built_core_result():
    if not BASE.is_file() or not TOOLS.is_dir():
        pytest.skip("private reviewed embedded baseline and pinned build tools are unavailable")
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    completed = subprocess.run([sys.executable, "-c", CHILD, str(ROOT)], cwd=ROOT,
        env=env, capture_output=True, text=True, encoding="utf-8", timeout=45)
    assert completed.returncode == 0, completed.stdout[-8000:] + completed.stderr[-8000:]
    line = next(line for line in completed.stdout.splitlines() if line.startswith("CORE_TEST_RESULT="))
    return json.loads(line.split("=",1)[1])


def test_actual_builder_initialization_metadata_and_native_disabled(built_core_result):
    assert built_core_result["passed"]
    assert built_core_result["init_constructed_service"]
    assert built_core_result["native_false_actual_rpc_provider"]
    assert built_core_result["qmt_capture_preserved"]
    assert built_core_result["build_report"]["fixed_test_manifests_in_qmt"] is False


def test_actual_embedded_authentication_precedes_idempotency_claim(built_core_result):
    assert built_core_result["bad_auth_did_not_claim_request_id"]
    assert built_core_result["signed_probe_native_calls"] == 0
    assert built_core_result["signed_submit_fake_calls"] == 1
    assert built_core_result["duplicate_submit_cached"]
    assert built_core_result["nonce_and_boot_replay_denied"]


def test_actual_embedded_adjust_is_only_rpc_and_event_drain(built_core_result):
    assert built_core_result["adjust_only_rpc_events"]
    assert built_core_result["normal_runtime_IO_started"] is False


def test_actual_constructor_has_native_adapters_without_signal_business(built_core_result):
    assert built_core_result["native_adapter_container_without_business"]
    assert built_core_result["raw_order_context_unwrapped"]
    assert built_core_result["native_callback_publish_preserved"]
    assert built_core_result["cancel_alias_conflict_rejected"]


def test_actual_pipe_control_and_embedded_service_end_to_end(built_core_result):
    assert built_core_result["actual_pipe_control_adapter_end_to_end"]
    assert built_core_result["controller_async_submit_fake_calls"] == 1
    assert built_core_result["signed_boolean_economics_denied"]
    assert built_core_result["signed_envelope_id_tamper_preclaim_denied"]


def test_actual_signed_bounded_history_preparation_is_data_only(built_core_result):
    assert built_core_result["bounded_signed_history_preparation_fake_calls"] == 5
    assert built_core_result["history_unsigned_and_invalid_ranges_denied"]
    assert built_core_result["hk_market_identity_and_cash_order_exclusion"]


def test_actual_hk_connect_types_only_reach_position_reads(built_core_result):
    assert built_core_result["hk_connect_position_reads_only"]
    assert built_core_result["build_report"]["hk_connect_positions"] is True
