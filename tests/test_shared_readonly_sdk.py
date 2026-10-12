"""Read-only mode boundaries and SDK identity/rejection compatibility."""
import asyncio

import pytest

from qmt_bridge.sdk import QMTClient, QMTClientConfig, OrderNotSubmittedError
from test_shared_execution_offline import make_coordinator as _coordinator_fixture, buy


@pytest.mark.parametrize("identity", ["intent.good", ".", ".."])
def test_sdk_reads_final_intent_without_refresh_or_path_escape(identity):
    client = QMTClient(QMTClientConfig())
    calls = []
    async def response(method, path, **kwargs):
        calls.append((method, path))
        return 200, {"intent_id":identity, "strategy_id":"etf_probe", "state":"DONE"}
    client._request_json_with_retry = response
    if identity in (".", ".."):
        with pytest.raises(ValueError):
            asyncio.run(client.get_strategy_order("etf_probe", "x"*32, identity))
        assert not calls
    else:
        assert asyncio.run(client.get_strategy_order("etf_probe", "x"*32, identity))["state"] == "DONE"
        assert calls == [("GET", "/strategy-accounts/etf_probe/orders/intent.good")]

make_coordinator = _coordinator_fixture


@pytest.mark.parametrize("mode",["shadow","enforced"])
def test_all_scoped_get_routes_replay_without_broker_or_ledger_mutation(make_coordinator,monkeypatch,mode):
    from qmt_bridge.app.routers import api
    ledger, broker, sender = make_coordinator()
    intent = sender.submit("etf_probe",buy("readonly"))["intent_id"]
    before = ledger.intent_view(intent),ledger.view("etf_probe")
    broker.query_orders = broker.query_trades = lambda *args: (_ for _ in ()).throw(AssertionError("GET queried broker"))
    monkeypatch.setattr(api,"_authorized_ledger",lambda *args:ledger)
    monkeypatch.setattr(api,"SharedOrderCoordinator",lambda *args,**kwargs:sender)
    monkeypatch.setattr(api.settings,"SHARED_ACCOUNT_MODE",mode)
    monkeypatch.setattr(api.settings,"TRADING_ENABLED",False)
    assert asyncio.run(api.get_strategy_events("etf_probe","x"*32)) == {"orders":[],"trades":[]}
    assert asyncio.run(api.get_strategy_orders("etf_probe","x"*32)) == {"orders":[]}
    assert asyncio.run(api.get_strategy_trades("etf_probe","x"*32)) == {"trades":[]}
    assert (ledger.intent_view(intent),ledger.view("etf_probe")) == before
    if mode == "shadow":
        with pytest.raises(api.HTTPException) as error:
            asyncio.run(api.refresh_strategy_order("etf_probe",intent,"x"*32))
        assert error.value.status_code == 403


@pytest.mark.parametrize("segment",[".",".."])
@pytest.mark.parametrize("method",["strategy","refresh_strategy_order","cancel_strategy_order"])
def test_dot_segments_are_rejected_before_http(segment,method):
    client = QMTClient(QMTClientConfig())
    async def forbidden(*args,**kwargs):
        raise AssertionError("invalid identity reached HTTP")
    client._request_json_with_retry = forbidden
    with pytest.raises(ValueError):
        if method == "strategy":
            asyncio.run(client.submit_strategy_order(segment,"x"*32,{"request_id":"same-request"}))
        else:
            asyncio.run(getattr(client,method)("policy","x"*32,segment))


@pytest.mark.parametrize("status",[409,202])
def test_sdk_preserves_matching_typed_rejection_for_first_response_and_replay(status):
    client = QMTClient(QMTClientConfig())
    evidence = {"submission_outcome":"NOT_SUBMITTED","request_id":"same-request",
                "intent_id":"refused","status":"REJECTED"}
    calls = []
    async def response(method,path,**kwargs):
        calls.append((method,path))
        return status,{"detail":evidence} if status == 409 else evidence
    client._request_json_with_retry = response
    with pytest.raises(OrderNotSubmittedError):
        asyncio.run(client.submit_strategy_order("policy.v1","x"*32,{"request_id":"same-request"}))
    assert calls == [("POST","/strategy-accounts/policy.v1/orders")]
