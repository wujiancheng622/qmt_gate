import ast
import copy
import importlib.util
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest


SOURCE = Path(__file__).parents[1] / 'src/qmt_bridge/pipe_auth.py'
spec = importlib.util.spec_from_file_location('standalone_pipe_auth', SOURCE)
auth = importlib.util.module_from_spec(spec)
spec.loader.exec_module(auth)
SECRET = b'control-test-key-not-production!!' * 2
ACCOUNT = '12345678'
SESSION = 'session-20261015-abcdef'
PARAMS = dict(stock_code='002236.SZ', quantity=100, price='13.60',
              remark='POLICY:test', nested={'values': [1, 1.25, None, '中文']})


def gate(**kwargs):
    return auth.ExecutionGate(SECRET, ACCOUNT, SESSION, clock=lambda: 1000, **kwargs)


def payload(nonce='unique-nonce-000001', expires=1060, params=None, method='submit_order'):
    result = copy.deepcopy(PARAMS if params is None else params)
    result[auth.AUTH_PARAM] = auth.make_authorization(
        SECRET, ACCOUNT, SESSION, method, result, nonce, expires)
    return result


def test_sign_verify_consume_and_cached_replay():
    g = gate()
    p = payload()
    assert g.check('submit_order', p) == PARAMS
    result = g.check('submit_order', p, consume=True)
    assert result == PARAMS and auth.AUTH_PARAM not in result
    result['nested']['values'].append('changed')
    assert g.check('submit_order', p) == PARAMS
    with pytest.raises(auth.AuthorizationError):
        g.check('submit_order', p, consume=True)


@pytest.mark.parametrize('field,value', [
    ('quantity', 101), ('quantity', True), ('price', '13.61'),
    ('price', 13.60), ('stock_code', '510300.SH'), ('extra', 'added')])
def test_economic_tampering_rejected(field, value):
    p = payload()
    p[field] = value
    with pytest.raises(auth.AuthorizationError):
        gate().check('submit_order', p)


@pytest.mark.parametrize('field,value', [
    ('account_id', 'other-account'), ('session_id', 'new-session-123456'),
    ('version', True), ('expires_at', True), ('expires_at', 1060.0),
    ('nonce', 'short'), ('nonce', 'nonce has spaces-1234'),
    ('nonce', '中文abcdefghijklmno'), ('nonce', 'n' * 129),
    ('mac', '0' * 64), ('mac', 'F' * 64), ('mac', 'x' * 65)])
def test_bad_authorization_fields(field, value):
    p = payload()
    p[auth.AUTH_PARAM][field] = value
    with pytest.raises(auth.AuthorizationError):
        gate().check('submit_order', p)


@pytest.mark.parametrize('expiry', [1000, 999, 1121])
def test_expiry_rejected(expiry):
    with pytest.raises(auth.AuthorizationError):
        gate().check('submit_order', payload(expires=expiry))


def test_ttl_exact_boundary_and_new_session():
    assert gate().check('submit_order', payload(expires=1120)) == PARAMS
    g = auth.ExecutionGate(SECRET, ACCOUNT, 'different-boot-session', clock=lambda: 1000)
    with pytest.raises(auth.AuthorizationError):
        g.check('submit_order', payload())


@pytest.mark.parametrize('p', [{}, {auth.AUTH_PARAM: None}, {auth.AUTH_PARAM: {}}, []])
def test_missing_auth(p):
    with pytest.raises(auth.AuthorizationError):
        gate().check('submit_order', p)


def test_missing_extra_auth_keys_and_method_binding():
    p = payload()
    del p[auth.AUTH_PARAM]['mac']
    with pytest.raises(auth.AuthorizationError):
        gate().check('submit_order', p)
    p = payload()
    p[auth.AUTH_PARAM]['extra'] = 'unexpected'
    with pytest.raises(auth.AuthorizationError):
        gate().check('submit_order', p)
    with pytest.raises(auth.AuthorizationError):
        gate().check('cancel_order', payload())


@pytest.mark.parametrize('value', [float('nan'), float('inf'), -float('inf'),
                                  (1, 2), 'a' * 4097, 2 ** 64])
def test_invalid_json_values_cannot_be_signed(value):
    with pytest.raises(auth.AuthorizationError):
        payload(params={'value': value})


def test_deep_or_oversized_payload_and_nested_auth_rejected():
    v = {}
    for _ in range(15):
        v = {'child': v}
    for p in (v, {'list': ['x' * 4096] * 20}, {'nested': {auth.AUTH_PARAM: 'forged'}}):
        with pytest.raises(auth.AuthorizationError):
            payload(params=p)


def test_sdk_boolean_control_flags_are_authenticated_not_coerced():
    p = payload(params={'wait_settlement': False, 'nested': {'enabled': True}})
    assert gate().check('submit_order', p) == {'wait_settlement': False, 'nested': {'enabled': True}}
    p['wait_settlement'] = 0
    with pytest.raises(auth.AuthorizationError):
        gate().check('submit_order', p)


@pytest.mark.parametrize('secret', [b'short', '', '密' * 40, 123, b'x' * 4097])
def test_invalid_secret_rejected(secret):
    with pytest.raises(auth.AuthorizationError):
        auth.ExecutionGate(secret, ACCOUNT, SESSION)


def test_disabled_secret_and_safe_metadata():
    g = auth.ExecutionGate(None, ACCOUNT, SESSION)
    assert g.metadata()['auth_enabled'] is False
    with pytest.raises(auth.AuthorizationError):
        g.check('submit_order', payload())
    assert 'secret' not in repr(gate().metadata()).lower()
    assert SECRET.decode('ascii') not in repr(gate().metadata())


def test_nonce_capacity_fail_closed_then_expiry_cleanup():
    now = [1000]
    g = auth.ExecutionGate(SECRET, ACCOUNT, SESSION, clock=lambda: now[0], max_nonces=1)
    g.check('submit_order', payload(expires=1001), consume=True)
    p2 = payload(nonce='unique-nonce-000002', expires=1060)
    with pytest.raises(auth.AuthorizationError):
        g.check('submit_order', p2, consume=True)
    assert g.check('submit_order', p2) == PARAMS
    now[0] = 1002
    assert g.check('submit_order', p2, consume=True) == PARAMS


def test_atomic_concurrent_consume_has_exactly_one_winner():
    g = gate()
    p = payload()
    def attempt(_):
        try:
            g.check('submit_order', p, consume=True)
            return 1
        except auth.AuthorizationError:
            return 0
    with ThreadPoolExecutor(max_workers=16) as pool:
        assert sum(pool.map(attempt, range(64))) == 1


def test_session_entropy_failure_has_no_weak_fallback(monkeypatch):
    def unavailable(_):
        raise RuntimeError('entropy unavailable')
    monkeypatch.setattr(auth.os, 'urandom', unavailable)
    with pytest.raises(RuntimeError):
        auth.ExecutionGate(SECRET, ACCOUNT)


def test_new_boot_sessions_unique_and_python36_syntax():
    one = auth.ExecutionGate(SECRET, ACCOUNT)
    two = auth.ExecutionGate(SECRET, ACCOUNT)
    assert one.session_id != two.session_id
    ast.parse(SOURCE.read_text(encoding='utf-8'), feature_version=(3, 6))


@pytest.mark.parametrize('method', ['', 'x' * 129, 'unsafe method', True])
def test_invalid_method(method):
    with pytest.raises(auth.AuthorizationError):
        payload(method=method)


def test_canonical_json_key_order_and_strict_consume_type():
    p = payload()
    reordered = dict(reversed(list(p.items())))
    assert gate().check('submit_order', reordered) == PARAMS
    with pytest.raises(auth.AuthorizationError):
        gate().check('submit_order', p, consume=1)


@pytest.mark.parametrize('options', [{'max_ttl': 121}, {'max_ttl': True},
                                     {'max_nonces': 0}, {'max_nonces': True}])
def test_invalid_bounds(options):
    with pytest.raises(auth.AuthorizationError):
        gate(**options)
