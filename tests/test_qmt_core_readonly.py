import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from qmt_bridge.pipe_auth import AUTH_PARAM
from qmt_bridge.pipe_control import FAMILY, PipeControl, PipeControlError

SOURCE = Path(__file__).parents[1]/'scripts/qmt_core_readonly.py'
spec = importlib.util.spec_from_file_location('readonly_cli_under_test', SOURCE)
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)
ACCOUNT = '12345678'


def test_native_account_credentials_not_persisted():
    assert cli._sanitize({'m_strAccountKey':'sensitive','nested':{'account_key':'sensitive','order_id':'x'}}) == {'nested':{'order_id':'x'}}


def args(tmp_path, monkeypatch, **changes):
    monkeypatch.setattr(cli, 'ROOT', tmp_path)
    a = dict(upstream_src=tmp_path/'unused-upstream', account_id=ACCOUNT,
             pipe_name='test_core', method='get_asset', params_file=None,
             key_file=None, output=tmp_path/'data/result.json', live=False)
    a.update(changes)
    return SimpleNamespace(**a)


class RawTransport:
    def __init__(self, bad_family=False, fail_read=None):
        self.calls = []
        self.stopped = self.drops = 0
        self.bad_family = bad_family
        self.fail_read = fail_read
    def _client_handle(self):
        return 42
    def _write(self, handle, payload):
        self.request = json.loads(payload)
        self.calls.append(self.request)
    def _read_with_watchdog(self, handle, timeout):
        if self.fail_read == len(self.calls):
            raise TimeoutError('unknown read result')
        if self.request['method'] == 'get_deployment_info':
            data = dict(bridge_family='wrong' if self.bad_family else FAMILY,
                        core_protocol=1, native_sdk_enabled=False, business_in_qmt=False,
                        execution_authorization=dict(account_id=ACCOUNT,
                            session_id='test-core-session-1234', auth_scheme='hmac-sha256-v1',
                            auth_enabled=True, max_ttl=120))
        else:
            data = dict(cash=100, password='must-not-persist',
                        **{AUTH_PARAM: {'mac': 'must-not-persist'}})
        return json.dumps(dict(schema_version=1, request_id=self.request['request_id'],
                    account_id=ACCOUNT, method=self.request['method'], ok=True, data=data)).encode()
    def _drop_client_handle(self):
        self.drops += 1
    def stop(self):
        self.stopped += 1


def test_default_preparation_never_imports_or_constructs_transport(tmp_path, monkeypatch):
    a = args(tmp_path, monkeypatch)
    def forbidden(*_):
        pytest.fail('must not connect without --live')
    result = cli.run(a, transport_factory=forbidden)
    assert result['connected'] is False and not a.output.exists()


@pytest.mark.parametrize('method', ['submit_order', 'cancel_order', 'order_stock', 'passorder', 'exec'])
@pytest.mark.parametrize('live', [False, True])
def test_financial_methods_never_reach_transport(tmp_path, monkeypatch, method, live):
    a = args(tmp_path, monkeypatch, method=method, live=live)
    def forbidden(*_):
        pytest.fail('financial CLI request reached factory')
    with pytest.raises(ValueError):
        cli.run(a, forbidden)


def test_no_key_live_read_and_result_redaction(tmp_path, monkeypatch):
    a = args(tmp_path, monkeypatch, live=True)
    raw = RawTransport()
    result = cli.run(a, lambda *_: raw)
    assert result['connected'] is True
    assert [r['method'] for r in raw.calls] == ['get_deployment_info', 'get_asset']
    assert all(AUTH_PARAM not in r['params'] for r in raw.calls)
    assert raw.stopped == 1
    saved = json.loads(a.output.read_text(encoding='utf-8'))
    assert saved['data'] == {'cash': 100}
    assert 'must-not-persist' not in a.output.read_text(encoding='utf-8')


def test_bad_deployment_stops_before_requested_read(tmp_path, monkeypatch):
    a = args(tmp_path, monkeypatch, live=True)
    raw = RawTransport(bad_family=True)
    with pytest.raises(PipeControlError):
        cli.run(a, lambda *_: raw)
    assert len(raw.calls) == 1 and raw.stopped == 1 and not a.output.exists()


@pytest.mark.parametrize('failing_call', [1, 2])
def test_read_failure_no_retry_finally_cleanup(tmp_path, monkeypatch, failing_call):
    a = args(tmp_path, monkeypatch, live=True)
    raw = RawTransport(fail_read=failing_call)
    with pytest.raises(TimeoutError):
        cli.run(a, lambda *_: raw)
    assert len(raw.calls) == failing_call and raw.stopped == 1 and raw.drops == 1
    assert not a.output.exists()


def test_probe_requires_key_before_connection(tmp_path, monkeypatch):
    a = args(tmp_path, monkeypatch, live=True, method='control_probe')
    with pytest.raises(ValueError):
        cli.run(a, lambda *_: pytest.fail('keyless probe connected'))


def test_keyed_control_probe_is_signed_nonfinancial_and_key_not_saved(tmp_path, monkeypatch):
    keyfile = tmp_path/'controller-private.txt'
    secret = 'not-a-production-control-key-123456789'
    keyfile.write_text(secret, encoding='ascii')
    a = args(tmp_path, monkeypatch, live=True, method='control_probe', key_file=keyfile)
    raw = RawTransport()
    cli.run(a, lambda *_: raw)
    assert [r['method'] for r in raw.calls] == ['get_deployment_info', 'control_probe']
    assert AUTH_PARAM in raw.calls[-1]['params'] and raw.stopped == 1
    assert secret not in a.output.read_text(encoding='utf-8')


def test_no_key_controller_cannot_sign_even_with_writable_metadata():
    calls = []
    c = PipeControl(lambda *a: calls.append(a), None, ACCOUNT)
    c.bind_deployment(dict(bridge_family=FAMILY, core_protocol=1,
             native_sdk_enabled=False, business_in_qmt=False,
             execution_authorization=dict(account_id=ACCOUNT, session_id='session-test-123456',
                 auth_scheme='hmac-sha256-v1', auth_enabled=True, max_ttl=120)))
    for method in ('control_probe', 'submit_order', 'cancel_order'):
        with pytest.raises(PipeControlError):
            c.call(method, {}, request_id='central-request-0001')
    assert calls == []


def test_output_must_stay_in_ignored_data(tmp_path, monkeypatch):
    a = args(tmp_path, monkeypatch, output=tmp_path/'public.json', live=True)
    with pytest.raises(ValueError):
        cli.run(a, lambda *_: pytest.fail('bad output connected'))


def test_existing_result_refused_without_connection(tmp_path, monkeypatch):
    a = args(tmp_path, monkeypatch, live=True)
    a.output.parent.mkdir()
    a.output.write_text('existing')
    with pytest.raises(FileExistsError):
        cli.run(a, lambda *_: pytest.fail('existing output connected'))
