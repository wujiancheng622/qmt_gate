"""A core built without a controller key (for a real-money read-only client) refuses every order method.

Builds the committed baseline offline, initialises it in a disposable interpreter with every native trading
function replaced by a tripwire, and sends unsigned and forged submit/cancel requests to the core's own service.
"""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "core/QMT_CORE_BASE_071_settle15.py"
TOOLS = ROOT / "data/upstream_0.3.71/tools"

CHILD = r'''
import contextlib, io, json, pathlib, sys, tokenize
root = pathlib.Path(sys.argv[1])
sys.path.insert(0, str(root / 'scripts'))
import build_qmt_core as builder
with tokenize.open(root / 'core/QMT_CORE_BASE_071_settle15.py') as source:
    base = source.read()
account = '12345678'
output, report = builder.build(base, account, 'offline_readonly_core', None, root / 'data/upstream_0.3.71/tools')
native_calls = []
def tripwire(*a, **k):
    native_calls.append(a)
    raise AssertionError('native trading call reached')
ns = {'__file__': str(root / 'offline_readonly_core.py'), '__name__': 'offline_readonly_core',
      'passorder': tripwire, 'cancel': tripwire, 'get_trade_detail_data': lambda *a, **k: [],
      'download_history_data': lambda *a: True, 'down_history_data': lambda *a: True}
log = io.StringIO()
with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
    exec(compile(output, 'offline-readonly-core', 'exec'), ns)
    load = ns['_load_local_module']
    rpc = load('bigqmt_signal_trader.redis_rpc')
    started = []
    rpc.RedisPubSubRpcService.start = lambda self: started.append(self)
    load('bigqmt_signal_trader.transports.pipe_push_channel').PipeQuotePushChannel.start_publisher = lambda self: None
    pipe = load('bigqmt_signal_trader.transports.pipe_transport')
    pipe.NamedPipeTransport.start_receiving = tripwire
    pipe.NamedPipeTransport.send_request = tripwire
    class Context:
        request_id = 'offline-context'
        def set_account(self, *a): pass
        def run_time(self, *a, **k): pass
    ns['init'](Context())
    service = started[-1]
    def call(method, params):
        return service.process_request({'schema_version': 1, 'request_id': 'ro-' + method, 'account_id': account,
                                        'method': method, 'params': params})
    order = {'stock_code': '600000.SH', 'order_type': 23, 'order_volume': 100, 'price_type': 11, 'price': 9.5,
             'order_remark': 'readonly-must-refuse'}
    forged = dict(order, __qmt_core_auth__={'mac': '0' * 64, 'nonce': 'x' * 64, 'expires_at': 9999999999})
    results = {
        'allow_order_methods': service.handlers.allow_order_methods,
        'auth_enabled': service.handlers.handle('get_deployment_info', {})['execution_authorization']['auth_enabled'],
        'submit_unsigned': call('submit_order', order)['ok'],
        'submit_forged': call('submit_order', forged)['ok'],
        'cancel_unsigned': call('cancel_order', {'order_sys_id': '1'})['ok'],
        'positions_read': call('get_positions', {})['ok'],
        'native_calls': len(native_calls),
        'rpc_allow_order_methods': ns['BIGQMT_REDIS_CONFIG']['rpc_allow_order_methods'],
    }
print('READONLY_RESULT=' + json.dumps(results))
'''


@pytest.fixture(scope="module")
def readonly_core():
    if not BASE.exists() or not TOOLS.exists():
        pytest.skip("core baseline or pinned build tools unavailable")
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    done = subprocess.run([sys.executable, "-c", CHILD, str(ROOT)], cwd=ROOT, env=env, capture_output=True,
                          text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stdout[-6000:] + done.stderr[-6000:]
    line = next(x for x in done.stdout.splitlines() if x.startswith("READONLY_RESULT="))
    return json.loads(line.split("=", 1)[1])


def test_keyless_core_has_order_methods_switched_off(readonly_core):
    assert readonly_core["allow_order_methods"] is False
    assert readonly_core["rpc_allow_order_methods"] is False
    assert readonly_core["auth_enabled"] is False


def test_keyless_core_refuses_unsigned_and_forged_orders_and_cancels_without_native_calls(readonly_core):
    assert readonly_core["submit_unsigned"] is False
    assert readonly_core["submit_forged"] is False
    assert readonly_core["cancel_unsigned"] is False
    assert readonly_core["native_calls"] == 0


def test_keyless_core_still_serves_reads(readonly_core):
    assert readonly_core["positions_read"] is True
