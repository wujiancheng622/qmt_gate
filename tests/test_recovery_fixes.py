"""Reconnect payload and idle WebSocket cleanup regressions, fully offline."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from types import SimpleNamespace

import pytest
from starlette.websockets import WebSocket

from qmt_bridge.app.routers import api
from qmt_bridge.app.services import qmt_handler as handler
from qmt_bridge.app.services.event_hub import EventHub


def order(status=50, filled=0):
    return SimpleNamespace(
        order_id="801", stock_code="600036.SH", order_status=status,
        order_volume=300, traded_volume=filled, price=40.0,
        direction=48, offset_flag=49, order_type=24, order_time=1789005662,
        strategy_name="policy_strategy", order_remark="SELL:600036|tid=repair|n=1",
    )


def trade():
    return SimpleNamespace(
        order_id="801", stock_code="600036.SH", traded_id="fill-1",
        traded_time=1789005662, traded_price=40.0, traded_volume=100,
        traded_amount=4000.0, offset_flag=49, direction=48, order_type=24,
        strategy_name="policy_strategy", order_remark="SELL:600036|tid=repair|n=1",
    )


@pytest.fixture
def service():
    instance = object.__new__(handler.QMTService)
    instance.account = object()
    instance.connected = True
    instance._dedup_day = handler._today()
    instance._pushed_order_ids = set()
    instance._pushed_trade_keys = set()
    events = []
    instance.events = SimpleNamespace(publish=events.append)
    instance.trader = SimpleNamespace(
        query_stock_orders=lambda *args: [order()],
        query_stock_trades=lambda *args: [trade()],
    )
    instance.recorded = events
    return instance


def test_backfill_has_the_complete_identity_direction_and_legacy_aliases(service):
    assert service._sync_missed_orders() is True
    sent_order, sent_trade = [event["data"] for event in service.recorded]
    assert sent_order["order_status"] == sent_order["status"] == 50
    assert sent_order["order_volume"] == sent_order["volume"] == 300
    for data in (sent_order, sent_trade):
        assert data["order_id"] == "801"
        assert data["side"] == "SELL" and data["offset_flag"] == 49
        assert data["order_remark"] == "SELL:600036|tid=repair|n=1"
    assert sent_order["order_time"] == 1789005662
    assert sent_trade["traded_id"] == "fill-1"
    assert sent_trade["traded_time"] == 1789005662
    assert sent_trade["traded_amount"] == 4000.0
    assert service._sync_missed_orders() is True
    assert len(service.recorded) == 2


@pytest.mark.parametrize("updated_status,updated_fill", [(55, 200), (56, 300)])
def test_backfill_replays_changes_to_a_previously_seen_order(service, updated_status, updated_fill):
    service.on_stock_order(order(55, 100))
    service.trader.query_stock_orders = lambda *args: [order(updated_status, updated_fill)]
    service.trader.query_stock_trades = lambda *args: []
    assert service._sync_missed_orders() is True
    assert service.recorded[-1]["data"]["order_status"] == updated_status
    assert service.recorded[-1]["data"]["traded_volume"] == updated_fill
    assert len(service.recorded) == 2
    service._sync_missed_orders()
    assert len(service.recorded) == 2


def test_replay_dedup_does_not_suppress_subsequent_live_callbacks(service):
    for status, filled in [(50, 0), (50, 0), (55, 100), (55, 200), (56, 300)]:
        service.on_stock_order(order(status, filled))
    assert [(e["data"]["order_status"], e["data"]["traded_volume"])
            for e in service.recorded] == [(50, 0), (50, 0), (55, 100), (55, 200), (56, 300)]


def test_stale_query_racing_terminal_callback_cannot_reopen_the_order(service):
    def concurrent_query(*args):
        service.on_stock_order(order(56, 300))
        return [order(50, 0)]
    service.trader.query_stock_orders = concurrent_query
    service.trader.query_stock_trades = lambda *args: []
    assert service._sync_missed_orders() is True
    assert [e["data"]["order_status"] for e in service.recorded] == [56]


def test_replay_state_is_reset_when_order_ids_are_reused_on_a_new_day(service, monkeypatch):
    service.on_stock_order(order(56, 300))
    monkeypatch.setattr(handler, "_today", lambda: "20991231")
    service.trader.query_stock_trades = lambda *args: []
    service._sync_missed_orders()
    assert [e["data"]["order_status"] for e in service.recorded] == [56, 50]


@pytest.mark.parametrize("query", ["query_stock_orders", "query_stock_trades"])
def test_unavailable_backfill_never_acknowledges_an_empty_history(service, query, caplog):
    setattr(service.trader, query, lambda *args: None)
    assert service._sync_missed_orders() is False
    assert service._pushed_order_ids == set()
    assert service._pushed_trade_keys == set()
    assert [event["type"] for event in service.recorded] == ["ERROR"]
    assert "incomplete" in service.recorded[0]["data"]["message"]
    assert "unavailable" in caplog.text


@pytest.mark.parametrize("query,method", [("query_stock_orders", "query_orders"),
                                         ("query_stock_trades", "query_trades")])
def test_normal_queries_also_distinguish_unavailable_from_empty(service, query, method):
    setattr(service.trader, query, lambda *args: None)
    with pytest.raises(RuntimeError, match="unavailable"):
        getattr(service, method)()
    setattr(service.trader, query, lambda *args: [])
    assert getattr(service, method)() == []


@pytest.mark.parametrize("blocked_send", [False, True])
def test_ws_disconnect_cleans_idle_or_blocked_sender_and_all_private_tasks(monkeypatch, blocked_send):
    async def scenario():
        hub = EventHub()
        monkeypatch.setattr(api.qmt_service, "events", hub)
        incoming = asyncio.Queue()
        incoming.put_nowait({"type": "websocket.connect"})
        accepted, sending = asyncio.Event(), asyncio.Event()
        forever = asyncio.Event()

        async def send(message):
            if message["type"] == "websocket.accept":
                accepted.set()
            if message["type"] == "websocket.send":
                sending.set()
                if blocked_send:
                    await forever.wait()

        websocket = WebSocket({"type": "websocket", "asgi": {"spec_version": "2.4"}},
                              incoming.get, send)
        before = set(asyncio.all_tasks())
        task = asyncio.create_task(api.websocket_endpoint(websocket))
        try:
            await asyncio.wait_for(accepted.wait(), 1)
            assert hub.subscriber_count == 1
            if blocked_send:
                hub.publish({"type": "INFO", "data": {"message": "one"}})
                await asyncio.wait_for(sending.wait(), 1)
            incoming.put_nowait({"type": "websocket.disconnect", "code": 1000})
            await asyncio.wait_for(asyncio.shield(task), 1)
            assert hub.subscriber_count == 0
            assert not (set(asyncio.all_tasks()) - before), "WS receiver/sender task leaked"
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
    asyncio.run(asyncio.wait_for(scenario(), 3))
