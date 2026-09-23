"""Regression coverage for the 0.3.53 bridge upgrade boundary."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from redis.exceptions import ConnectionError as RedisConnectionError

from qmt_bridge.app.routers import api
from qmt_bridge.app.services import qmt_handler
from qmt_bridge.app.services.qmt_handler import QMTService
from qmt_bridge.sdk import QMTClient, QMTClientConfig


def _bare_service(*, connected: bool = True) -> QMTService:
    service = object.__new__(QMTService)
    service.connected = connected
    service.account = object()
    service.account_id = "acct"
    service.client_bridge_version = "0.3.53"
    service.client_bridge_source_commit = qmt_handler.EXPECTED_BRIDGE_SOURCE_COMMIT
    service.client_manifest_id = qmt_handler.EXPECTED_BRIDGE_MANIFEST_ID
    service.client_redis_version = "5.2.1"
    service.server_bridge_version = "0.3.53"
    service.server_rpc_revision = "test"
    service.bridge_version_match = True
    service.write_ready = True
    service.write_block_reason = ""
    return service


def test_initial_connect_exception_starts_reconnect(monkeypatch):
    """A connect() exception must not leave a healthy HTTP process stranded."""

    class FailingTrader:
        def register_callback(self, _callback):
            pass

        def start(self):
            pass

        def connect(self):
            raise RuntimeError("redis rpc timeout")

        def stop(self):
            self.stopped = True

        stopped = False

    service = _bare_service(connected=False)
    service.trader = FailingTrader()
    reconnects = []
    heartbeats = []
    service._start_reconnect = lambda: reconnects.append(True)
    service._start_heartbeat = lambda: heartbeats.append(True)

    monkeypatch.setattr(qmt_handler, "_warn_if_no_client_config", lambda: None)
    service.start()

    assert service.connected is False
    assert service.trader.stopped is True
    assert reconnects == [True]
    assert heartbeats == [True]


def test_position_contract_error_is_503_not_422():
    """A malformed QMT POSITION row is unavailable server data, not bad input."""

    service = _bare_service()

    class BrokenTrader:
        def query_stock_positions(self, _account):
            raise ValueError("missing required field: volume")

    service.trader = BrokenTrader()

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(api._call_api(service.get_positions))

    assert exc_info.value.status_code == 503
    assert "position data unavailable" in exc_info.value.detail


@pytest.mark.parametrize("assets", [
    SimpleNamespace(cash=100.0, market_value=200.0),
    SimpleNamespace(cash=float("nan"), market_value=200.0, total_asset=300.0),
])
def test_missing_or_nonfinite_assets_are_503(monkeypatch, assets):
    monkeypatch.setattr(api.qmt_service, "get_assets", lambda: assets)
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(api.get_assets())
    assert exc_info.value.status_code == 503


@pytest.mark.parametrize("positions", [
    [SimpleNamespace(stock_code="510300.SH", volume=100,
                     can_use_volume=0, open_price=4.6)],
    [SimpleNamespace(stock_code="510300.SH", volume="bad",
                     can_use_volume=0, open_price=4.6, market_value=460.0)],
    [SimpleNamespace(stock_code="510300.SH", volume=100,
                     can_use_volume=0, open_price=4.6, market_value=460.0)] * 2,
])
def test_malformed_or_conflicting_position_rows_are_503(positions):
    service = _bare_service()
    service.trader = SimpleNamespace(query_stock_positions=lambda _account: positions)
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(api._call_api(service.get_positions))
    assert exc_info.value.status_code == 503


@pytest.mark.parametrize("positions", [
    [],
    [SimpleNamespace(stock_code="510300.SH", volume=0,
                     can_use_volume=0, open_price=0.0, market_value=0.0)],
])
def test_explicit_empty_or_complete_zero_position_is_valid(positions):
    service = _bare_service()
    service.trader = SimpleNamespace(query_stock_positions=lambda _account: positions)
    result = asyncio.run(api._call_api(service.get_positions))
    assert len(result) == len(positions)


@pytest.mark.parametrize("payload", [None, {}, {"positions": None}, {"positions": {}}])
def test_sdk_rejects_malformed_position_success(payload):
    client = QMTClient(QMTClientConfig())

    async def malformed(*_args, **_kwargs):
        return 200, payload

    client._request_json_with_retry = malformed
    with pytest.raises(RuntimeError, match="malformed positions response"):
        asyncio.run(client.get_positions())


@pytest.mark.parametrize("error", [
    RedisConnectionError("Connection closed by server"),
    RuntimeError("redis rpc timeout"),
])
def test_transport_failure_is_503_and_marks_bridge_disconnected(monkeypatch, error):
    disconnects = []
    service = SimpleNamespace(
        connected=True,
        on_disconnected=lambda: disconnects.append(True),
    )
    monkeypatch.setattr(api, "qmt_service", service)

    def unavailable():
        raise error

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(api._call_api(unavailable))

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "QMT transport unavailable"
    assert disconnects == [True]


def test_version_mismatch_fails_closed_for_order_and_cancel():
    service = _bare_service()
    service.server_bridge_version = "0.3.24"
    service.bridge_version_match = False
    service.write_ready = False
    service.write_block_reason = "client/server bridge identity mismatch"

    class NoTradeTrader:
        def order_stock(self, *_args):  # pragma: no cover - should not execute
            raise AssertionError("order_stock must be blocked")

        def cancel_order_stock(self, *_args):  # pragma: no cover - should not execute
            raise AssertionError("cancel_order_stock must be blocked")

    service.trader = NoTradeTrader()

    from qmt_bridge.app.schemas.models import Direction, OrderRequest

    with pytest.raises(RuntimeError, match="write path is not ready"):
        service.submit_order(
            OrderRequest(stock_code="600036.SH", volume=100, price=40.0,
                         direction=Direction.BUY)
        )
    with pytest.raises(RuntimeError, match="write path is not ready"):
        service.cancel_order("123")


def test_refresh_deployment_info_records_match(tmp_path):
    service = _bare_service()

    manifest_dir = tmp_path / "bigqmt_signal_trader"
    manifest_dir.mkdir()
    (manifest_dir / qmt_handler.DEPLOYMENT_MANIFEST_NAME).write_text(
        json.dumps({
            "source_commit": qmt_handler.EXPECTED_BRIDGE_SOURCE_COMMIT,
            "manifest_id": qmt_handler.EXPECTED_BRIDGE_MANIFEST_ID,
        }),
        encoding="utf-8",
    )

    class Client:
        def call(self, method):
            assert method == "get_deployment_info"
            return {
                "version": "0.3.53",
                "package_dir": str(manifest_dir),
                "rpc_revision": "revision-test",
            }

    service.trader = SimpleNamespace(client=Client())
    info = service._refresh_deployment_info()

    assert info["version"] == "0.3.53"
    assert service.server_bridge_version == "0.3.53"
    assert service.server_rpc_revision == "revision-test"
    assert service.server_bridge_source_commit == qmt_handler.EXPECTED_BRIDGE_SOURCE_COMMIT
    assert service.server_manifest_id == qmt_handler.EXPECTED_BRIDGE_MANIFEST_ID
    assert service.bridge_version_match is True


def test_missing_deployment_manifest_fails_closed(tmp_path):
    service = _bare_service()

    class Client:
        def call(self, method):
            assert method == "get_deployment_info"
            return {"version": "0.3.53", "package_dir": str(tmp_path)}

    service.trader = SimpleNamespace(client=Client())
    service._refresh_deployment_info()

    assert service.bridge_version_match is False
    assert service.write_ready is False
    assert "identity mismatch" in service.write_block_reason
