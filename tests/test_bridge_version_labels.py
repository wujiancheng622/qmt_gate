from types import SimpleNamespace
import asyncio
import pytest
from qmt_bridge.bridge_identity import deployment_version_fields
from qmt_bridge.core_provider import SDK_VERSION, SOURCE_COMMIT


def test_pipe_and_sdk_versions_are_explicit_and_legacy_sdk_value_is_preserved():
    svc=SimpleNamespace(client_bridge_version='0.3.71',server_bridge_version='0.3.71',
                        client_pipe_transport_version='0.3.78',server_pipe_transport_version='0.3.78')
    fields=deployment_version_fields(svc)
    assert fields['server_version_label']=='pipe 0.3.78 / SDK 0.3.71'
    assert fields['client_version_label']==fields['server_version_label']
    assert fields['server_sdk_version']==SDK_VERSION=='0.3.71'
    assert fields['pipe_transport_version_match'] is True
    assert svc.server_bridge_version=='0.3.71'


def test_missing_or_mismatched_pipe_is_not_claimed_upgraded():
    svc=SimpleNamespace(client_bridge_version='0.3.71',server_bridge_version='0.3.71')
    fields=deployment_version_fields(svc)
    assert fields['server_version_label']=='pipe unknown / SDK 0.3.71'
    assert fields['pipe_transport_version_match'] is None
    svc.client_pipe_transport_version='0.3.78';svc.server_pipe_transport_version='0.3.77'
    assert deployment_version_fields(svc)['pipe_transport_version_match'] is False


def test_core_refresh_records_the_actual_transport_and_reported_server(monkeypatch):
    from qmt_bridge.app.services.qmt_handler import QMTService
    svc=object.__new__(QMTService)
    svc.account_id='test-account';svc._uses_core_readonly=lambda:True
    svc._update_write_ready=lambda:None
    info=dict(bridge_family='qmt-gate-core-pipe-v1',core_protocol=1,native_sdk_enabled=False,
              business_in_qmt=False,version=SDK_VERSION,source_commit=SOURCE_COMMIT,
              pipe_transport_version='0.3.78',account_id='test-account',
              execution_authorization=dict(account_id='test-account',auth_scheme='hmac-sha256-v1',
                                           auth_enabled=True,max_ttl=120,session_id='offline-version-session-0001'))
    transport=SimpleNamespace(pipe_transport_version='0.3.78')
    svc.trader=SimpleNamespace(client=SimpleNamespace(call=lambda method:info,
                              _provider=SimpleNamespace(_transport=transport)))
    svc._refresh_deployment_info()
    assert svc.client_pipe_transport_version==svc.server_pipe_transport_version=='0.3.78'
    assert svc.client_bridge_version==svc.server_bridge_version==SDK_VERSION
    assert svc.bridge_version_match is True


def test_health_exposes_explicit_runtime_labels_without_rpc(monkeypatch):
    from qmt_bridge import main
    service=SimpleNamespace(last_ping_at=0.,connected=True,client_bridge_version='0.3.71',
                            server_bridge_version='0.3.71',client_pipe_transport_version='0.3.78',
                            server_pipe_transport_version='0.3.78',bridge_version_match=True)
    monkeypatch.setattr(main,'qmt_service',service)
    result=asyncio.run(main.health())
    assert result['server_version_label']=='pipe 0.3.78 / SDK 0.3.71'
    assert result['server_sdk_version']=='0.3.71'
    assert result['server_bridge_version']=='0.3.71'
    assert result['server_pipe_transport_version']=='0.3.78'
