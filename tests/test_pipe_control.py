import copy
import json

import pytest

from qmt_bridge.pipe_auth import AUTH_PARAM, ExecutionGate, AuthorizationError
from qmt_bridge.pipe_control import FAMILY, REQUEST_ID_PARAM, PipeControl, PipeControlError, single_call_sender

KEY = b'not-a-production-controller-key-123456789'
ACCOUNT = '12345678'
SESSION = 'session-20261015-test'


class Server:
    def __init__(self):
        self.gate = ExecutionGate(KEY, ACCOUNT, SESSION, clock=lambda: 1000)
        self.calls = []
    def metadata(self):
        return dict(bridge_family=FAMILY, core_protocol=1, native_sdk_enabled=False,
                    business_in_qmt=False, account_id=ACCOUNT,
                    execution_authorization=self.gate.metadata())
    def __call__(self, request, timeout):
        self.calls.append(copy.deepcopy(request))
        method = request['method']
        if method == 'get_deployment_info':
            data = self.metadata()
        elif method in ('submit_order', 'cancel_order', 'control_probe'):
            data = self.gate.check(method, request['params'], consume=True)
            assert data.pop(REQUEST_ID_PARAM) == request['request_id']
        else:
            assert AUTH_PARAM not in request['params']
            data = {'read': True}
        return dict(schema_version=1, request_id=request['request_id'], account_id=ACCOUNT,
                    method=method, ok=True, data=data)


def controller(server=None, **kwargs):
    server = server or Server()
    c = PipeControl(server, KEY, ACCOUNT, clock=lambda: 1000, **kwargs)
    return c, server


def test_no_constructor_connection_and_explicit_fetch_probe():
    c, s = controller()
    assert s.calls == []
    c.fetch_deployment()
    assert len(s.calls) == 1 and AUTH_PARAM not in s.calls[0]['params']
    assert c.call('control_probe', {'purpose': 'startup'}) == {'purpose': 'startup'}
    assert len(s.calls) == 2


@pytest.mark.parametrize('method', ['submit_order', 'cancel_order', 'control_probe'])
def test_only_explicit_methods_signed_without_mutating_params(method):
    c, s = controller()
    c.bind_deployment(s.metadata())
    p = {'account_id': ACCOUNT, 'value': 100}
    assert c.call(method, p, request_id='durable-intent-001') == p
    assert AUTH_PARAM not in p
    a = s.calls[-1]['params'][AUTH_PARAM]
    assert a['expires_at'] == 1030 and len(a['nonce']) == 64


def test_reads_unsigned_even_after_binding_and_bool_read_params_allowed():
    c, s = controller()
    c.bind_deployment(s.metadata())
    c.call('query_orders', {'cancelable_only': False})
    assert AUTH_PARAM not in s.calls[-1]['params']


@pytest.mark.parametrize('method', ['order_stock', 'passorder', 'submit_orders_batch', 'exec', 'reload', ''])
def test_no_alias_or_arbitrary_execution(method):
    c, s = controller()
    c.bind_deployment(s.metadata())
    with pytest.raises(PipeControlError):
        c.call(method, {}, request_id='test-request-001')
    assert s.calls == []


@pytest.mark.parametrize('change', [
    {'bridge_family': 'other'}, {'core_protocol': True}, {'native_sdk_enabled': True},
    {'business_in_qmt': True}, {'account_id': 'different'}])
def test_deployment_identity_rejected(change):
    c, s = controller()
    info = s.metadata()
    info.update(change)
    with pytest.raises(PipeControlError):
        c.bind_deployment(info)
    assert not s.calls


def test_wrong_auth_metadata_readonly_and_unbound_writes():
    c, s = controller()
    with pytest.raises(PipeControlError):
        c.call('control_probe')
    info = s.metadata()
    info['execution_authorization']['account_id'] = 'other'
    with pytest.raises(PipeControlError):
        c.bind_deployment(info)
    info = s.metadata()
    info['execution_authorization']['auth_enabled'] = False
    c.bind_deployment(info)
    with pytest.raises(PipeControlError):
        c.call('control_probe')
    assert s.calls == []


def test_new_server_session_is_not_automatically_rebound_or_retried():
    c, s = controller()
    c.bind_deployment(s.metadata())
    s.gate = ExecutionGate(KEY, ACCOUNT, 'new-server-boot-session', clock=lambda: 1000)
    with pytest.raises(AuthorizationError):
        c.call('submit_order', {'price': '13.60'}, request_id='central-intent-001')
    assert len(s.calls) == 1
    assert s.calls[0]['params'][AUTH_PARAM]['session_id'] == SESSION


def test_tampered_economics_after_signing_are_refused_once():
    s = Server()
    def tamper(request, timeout):
        request['params']['price'] = '99.99'
        return s(request, timeout)
    c = PipeControl(tamper, KEY, ACCOUNT, clock=lambda: 1000)
    c.bind_deployment(s.metadata())
    with pytest.raises(AuthorizationError):
        c.call('submit_order', {'price': '13.60'}, request_id='central-intent-001')
    assert len(s.calls) == 1


def test_rpc_request_identity_is_signed_and_cannot_be_rebound():
    s = Server()
    calls = []
    def tamper_id(request, timeout):
        calls.append(request)
        request['request_id'] = 'different-rpc-id'
        clean = s.gate.check(request['method'], request['params'], consume=False)
        if clean[REQUEST_ID_PARAM] != request['request_id']:
            raise PermissionError('bound request identity differs')
        raise AssertionError('tampered request cannot dispatch')
    c = PipeControl(tamper_id, KEY, ACCOUNT, clock=lambda: 1000)
    c.bind_deployment(s.metadata())
    with pytest.raises(PermissionError):
        c.call('submit_order', {'price': '13.60'}, request_id='central-intent-001')
    assert len(calls) == 1 and not s.gate._nonces


def test_sdk_envelope_response_ttl_preserved_without_signing_reads():
    c, s = controller()
    response = c.send_request(dict(schema_version=1, request_id='sdk-request-001',
                   account_id=ACCOUNT, method='ping', params={}, ttl_seconds=60), 4)
    assert response['ok'] and s.calls[0]['ttl_seconds'] == 60


def test_unknown_exception_never_retries_or_fetches_metadata():
    calls = []
    def fail(request, timeout):
        calls.append(request)
        raise TimeoutError('unknown outcome')
    c = PipeControl(fail, KEY, ACCOUNT, clock=lambda: 1000)
    c.bind_deployment(Server().metadata())
    with pytest.raises(TimeoutError):
        c.call('submit_order', {'price': '13.60'}, request_id='central-intent-001')
    assert len(calls) == 1


@pytest.mark.parametrize('field,value', [('request_id', 'wrong'), ('account_id', 'other'),
                                      ('method', 'cancel_order'), ('schema_version', True)])
def test_response_identity_mismatch_not_retried(field, value):
    s = Server()
    def bad_reply(request, timeout):
        result = s(request, timeout)
        result[field] = value
        return result
    c = PipeControl(bad_reply, KEY, ACCOUNT)
    with pytest.raises(PipeControlError):
        c.call('ping')
    assert len(s.calls) == 1


def test_user_auth_and_conflicting_account_and_missing_durable_id_rejected():
    c, s = controller()
    c.bind_deployment(s.metadata())
    for p in ({AUTH_PARAM: {}}, {REQUEST_ID_PARAM: 'forged'}, {'account_id': 'other'}):
        with pytest.raises(PipeControlError):
            c.call('control_probe', p)
    with pytest.raises(PipeControlError):
        c.call('submit_order', {})
    assert s.calls == []


def test_ttl_bounded_by_server_and_nonfinite_params_rejected():
    c, s = controller(ttl=120)
    info = s.metadata()
    info['execution_authorization']['max_ttl'] = 15
    c.bind_deployment(info)
    c.call('control_probe')
    assert s.calls[-1]['params'][AUTH_PARAM]['expires_at'] == 1015
    with pytest.raises(PipeControlError):
        c.call('control_probe', {'price': float('nan')})
    assert len(s.calls) == 1


def test_single_call_sender_bypasses_retrying_transport_api_and_drops_failed_handle():
    class Raw:
        def __init__(self):
            self.writes = self.reads = self.drops = 0
        def send_request(self, *args):
            raise AssertionError('upstream retrying API must not be called')
        def _client_handle(self):
            return 42
        def _write(self, handle, payload):
            self.writes += 1
            assert handle == 42 and json.loads(payload)['method'] == 'ping'
        def _read_with_watchdog(self, handle, timeout):
            self.reads += 1
            raise TimeoutError('uncertain')
        def _drop_client_handle(self):
            self.drops += 1
    raw = Raw()
    sender = single_call_sender(raw)
    with pytest.raises(TimeoutError):
        sender({'method': 'ping'}, 4)
    assert (raw.writes, raw.reads, raw.drops) == (1, 1, 1)


def test_secret_is_not_in_representation_and_nonces_differ():
    c, s = controller()
    c.bind_deployment(s.metadata())
    c.call('control_probe')
    c.call('control_probe')
    assert s.calls[0]['params'][AUTH_PARAM]['nonce'] != s.calls[1]['params'][AUTH_PARAM]['nonce']
    assert KEY.decode('ascii') not in repr(c)


@pytest.mark.parametrize('reply', [{'request_id': 'another-call'}, {}, []])
def test_one_shot_sender_drops_crossed_reply_without_resending(reply):
    class Raw:
        def __init__(self):
            self.writes, self.drops = 0, 0
        def _client_handle(self):
            return 77
        def _write(self, handle, payload):
            self.writes += 1
        def _read_with_watchdog(self, handle, timeout):
            return json.dumps(reply).encode('utf-8')
        def _drop_client_handle(self):
            self.drops += 1
    raw = Raw()
    with pytest.raises(PipeControlError, match='identity mismatch'):
        single_call_sender(raw)({'request_id': 'our-call', 'method': 'submit_order'}, 4)
    assert (raw.writes, raw.drops) == (1, 1)


def test_financial_calls_use_the_longer_reply_deadline_reads_keep_the_short_one():
    seen = []
    base = Server()
    def sender(request, timeout):
        seen.append((request['method'], timeout))
        return base(request, timeout)
    c = PipeControl(sender, KEY, ACCOUNT, clock=lambda: 1000, timeout_seconds=4, financial_timeout_seconds=20)
    c.bind_deployment(base.metadata())
    c.call('get_positions')
    c.call('submit_order', {'stock_code': '002236.SZ', 'order_type': 23, 'order_volume': 100, 'price_type': 11,
                            'price': 22.08, 'strategy_name': 's', 'order_remark': 'r'}, request_id='req-1')
    assert dict(seen)['get_positions'] == 4 and dict(seen)['submit_order'] == 20


@pytest.mark.parametrize('bad', [3, 121, '20', True])
def test_financial_timeout_must_not_be_shorter_than_the_read_timeout_and_is_bounded(bad):
    with pytest.raises(PipeControlError):
        PipeControl(Server(), KEY, ACCOUNT, timeout_seconds=4, financial_timeout_seconds=bad)
