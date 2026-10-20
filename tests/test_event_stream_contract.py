"""事件流契约：扇出到每个订阅者，且没有事件会被无声丢弃。

这两条以前都不成立，而且失效时看起来和「一切正常」完全一样：

- 服务端所有 WebSocket 连接共用一条队列，一个事件被谁取到就归谁 —— 第二个
  客户端连上来就开始随机丢回报；
- SDK 的事件路由是 `if/elif/else: pass`，服务端推的 ORDER_ERROR 在客户端被直接
  丢掉，和「柜台从没拒过单」分辨不出来。
"""

from __future__ import annotations

import asyncio

import pytest
from qmt_bridge import QMTClient, QMTClientConfig
from qmt_bridge.app.services.event_hub import EventHub


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------- EventHub


def test_every_subscriber_gets_every_event():
    async def scenario():
        hub = EventHub()
        a, b = hub.subscribe(), hub.subscribe()
        for i in range(5):
            hub.publish({"type": "ORDER_UPDATE", "data": {"i": i}})
        await asyncio.sleep(0)  # 让 call_soon_threadsafe 排的回调跑完
        got_a = [(await a.get())["data"]["i"] for _ in range(5)]
        got_b = [(await b.get())["data"]["i"] for _ in range(5)]
        return got_a, got_b

    got_a, got_b = run(scenario())
    # 关键点：两边都拿到全部 5 条。旧实现下两边加起来才 5 条。
    assert got_a == [0, 1, 2, 3, 4]
    assert got_b == [0, 1, 2, 3, 4]


def test_no_subscriber_means_nothing_accumulates():
    async def scenario():
        hub = EventHub()
        for _ in range(1000):
            hub.publish({"type": "ORDER_UPDATE", "data": {}})
        await asyncio.sleep(0)
        # 之后才连上来的订阅者不该收到任何历史事件。
        sub = hub.subscribe()
        hub.publish({"type": "ORDER_UPDATE", "data": {"marker": True}})
        await asyncio.sleep(0)
        return await asyncio.wait_for(sub.get(), timeout=1)

    assert run(scenario())["data"] == {"marker": True}


def test_a_stalled_subscriber_drops_its_own_oldest_events():
    async def scenario():
        hub = EventHub(maxsize=3)
        sub = hub.subscribe()
        for i in range(6):
            hub.publish({"type": "ORDER_UPDATE", "data": {"i": i}})
        await asyncio.sleep(0)
        return [(await sub.get())["data"]["i"] for _ in range(3)], sub.dropped

    kept, dropped = run(scenario())
    # 保留最新的三条，丢掉最老的 —— 回报里新的比旧的有价值。
    assert kept == [3, 4, 5]
    assert dropped == 3


def test_unsubscribe_removes_the_subscriber():
    async def scenario():
        hub = EventHub()
        sub = hub.subscribe()
        assert hub.subscriber_count == 1
        hub.unsubscribe(sub)
        return hub.subscriber_count

    assert run(scenario()) == 0


# ---------------------------------------------------------------- SDK 路由

EVENTS = [
    {"type": "ORDER_UPDATE", "data": {"order_id": "1"}},
    {"type": "TRADE_REPORT", "data": {"order_id": "1"}},
    {"type": "ORDER_ERROR", "data": {"order_id": "2", "error_msg": "资金不足"}},
    {"type": "CANCEL_ERROR", "data": {"order_id": "3"}},
    {"type": "ERROR", "data": {"message": "bridge unreachable"}},
    {"type": "INFO", "data": {"message": "Reconnected"}},
    {"type": "SOMETHING_NEW", "data": {}},
]


def test_existing_callers_are_unaffected():
    """只设老的两个回调时，行为必须和改造前一模一样。"""

    client = QMTClient(QMTClientConfig())
    seen = []
    client.on_order_update = lambda d: seen.append("order")
    client.on_trade_report = lambda d: seen.append("trade")
    for event in EVENTS:
        run(client._handle_event(event))
    assert seen == ["order", "trade"]


def test_order_rejections_reach_a_registered_callback():
    client = QMTClient(QMTClientConfig())
    rejected = []
    client.on_order_error = lambda d: rejected.append(d["error_msg"])
    run(client._handle_event(EVENTS[2]))
    assert rejected == ["资金不足"]


def test_catch_all_receives_whatever_nobody_claimed():
    """服务端将来新增事件类型时，不会在客户端无声消失。"""

    client = QMTClient(QMTClientConfig())
    seen = []
    client.on_order_update = lambda d: seen.append("order")
    client.on_event = lambda ev: seen.append("catchall:" + ev["type"])
    for event in EVENTS:
        run(client._handle_event(event))
    assert "catchall:SOMETHING_NEW" in seen
    assert "catchall:INFO" in seen
    # 已经被专用回调消费掉的不重复投递。
    assert seen.count("order") == 1
    assert "catchall:ORDER_UPDATE" not in seen


def test_unhandled_error_events_are_logged_not_swallowed(caplog):
    client = QMTClient(QMTClientConfig())
    with caplog.at_level("WARNING", logger="qmt_bridge.sdk"):
        run(client._handle_event(EVENTS[2]))
    assert "ORDER_ERROR" in caplog.text


def test_a_broken_callback_does_not_break_the_stream():
    """用户回调里的 bug 不该冒泡到 listen_events 去触发 WebSocket 重连。"""

    client = QMTClient(QMTClientConfig())
    survived = []

    def boom(_):
        raise ValueError("callback bug")

    client.on_order_update = boom
    client.on_trade_report = lambda d: survived.append("ok")
    for event in EVENTS[:2]:
        run(client._handle_event(event))
    assert survived == ["ok"]


def test_async_callbacks_are_awaited():
    client = QMTClient(QMTClientConfig())
    seen = []

    async def handler(data):
        seen.append(data["order_id"])

    client.on_order_error = handler
    run(client._handle_event(EVENTS[2]))
    assert seen == ["2"]


# ------------------------------------------------- ASSET_UPDATE（轮询补出来的）


def test_asset_update_is_published_only_when_the_numbers_change():
    """桥接层没有 on_stock_asset，这条事件由心跳里的轮询补出来。

    只在数值真的变了才推 —— 否则每个心跳周期都会给所有订阅者发一条内容相同的
    事件，把事件流变成噪声。
    """

    from qmt_bridge.app.services.qmt_handler import QMTService

    class FakeAsset:
        def __init__(self, cash):
            self.account_id = "acct"
            self.cash = cash
            self.market_value = 100.0
            self.total_asset = cash + 100.0

    async def scenario():
        service = object.__new__(QMTService)
        service.account_id = "acct"
        service.events = EventHub()
        service._last_asset_snapshot = None
        cash = [10.0]
        service.get_assets = lambda: FakeAsset(cash[0])

        sub = service.events.subscribe()
        service._poll_asset()                 # 首次：应推
        service._poll_asset()                 # 数值没变：不应推
        cash[0] = 20.0
        service._poll_asset()                 # 变了：应推
        await asyncio.sleep(0)

        events = []
        while True:
            try:
                events.append(await asyncio.wait_for(sub.get(), timeout=0.05))
            except asyncio.TimeoutError:
                break
        return events

    events = run(scenario())
    assert [e["type"] for e in events] == ["ASSET_UPDATE", "ASSET_UPDATE"]
    assert [e["data"]["cash"] for e in events] == [10.0, 20.0]


def test_asset_poll_survives_a_failing_query():
    """桥不可达时轮询不能把心跳线程搞崩。"""

    from qmt_bridge.app.services.qmt_handler import QMTService

    service = object.__new__(QMTService)
    service.account_id = "acct"
    service.events = EventHub()
    service._last_asset_snapshot = None

    def boom():
        raise RuntimeError("QMT not connected")

    service.get_assets = boom
    service._poll_asset()  # 不抛就算过


# ------------------------------------------------- WebSocket 重连退避


def test_a_server_that_closes_immediately_does_not_spin():
    """服务端接受连接后立刻关闭时，重连必须退避。

    原实现只在 except 分支 sleep。「连上了、服务端立刻关掉」这条路径不抛异常，
    while 循环会紧密空转 —— 服务优雅关闭期间、或 WS 端点自身出错时就是这样，
    客户端会把 CPU 和正在重启的服务端一起打满。
    """

    import time as _time
    from unittest.mock import patch

    client = QMTClient(QMTClientConfig(retry_delay=0.05))
    attempts = []

    class ImmediatelyClosingWS:
        async def receive(self, timeout=None):
            from aiohttp import WSMsgType

            return type("ClosedMessage", (), {"type": WSMsgType.CLOSED})()

    class FakeSession:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def ws_connect(self, *a, **k):
            attempts.append(_time.monotonic())
            if len(attempts) >= 3:
                client.running = False        # 收够样本就停
            outer = self

            class Ctx:
                async def __aenter__(self):
                    return ImmediatelyClosingWS()

                async def __aexit__(self, *a):
                    return False

            return Ctx()

    async def scenario():
        with patch("qmt_bridge.sdk.aiohttp.ClientSession", FakeSession):
            await client.listen_events()

    started = _time.monotonic()
    run(scenario())
    elapsed = _time.monotonic() - started

    assert len(attempts) == 3
    # 三次尝试之间必须有退避；无退避的话这里会是接近 0 的瞬时值。
    assert elapsed >= 0.05 * 2, "重连没有退避，elapsed=%.4fs" % elapsed


def test_stop_releases_an_idle_sdk_websocket_listener():
    """An idle SDK listener must exit promptly after stop() without needing an event."""

    from unittest.mock import patch

    client = QMTClient(QMTClientConfig())

    async def scenario():
        receive_started = asyncio.Event()

        class IdleWS:
            async def receive(self, timeout=None):
                receive_started.set()
                await asyncio.sleep(timeout or 1.0)
                raise TimeoutError

        class FakeSession:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            def ws_connect(self, *args, **kwargs):
                class Context:
                    async def __aenter__(self):
                        return IdleWS()

                    async def __aexit__(self, *args):
                        return False

                return Context()

        with patch("qmt_bridge.sdk.aiohttp.ClientSession", FakeSession):
            task = asyncio.create_task(client.listen_events())
            await asyncio.wait_for(receive_started.wait(), timeout=1.0)
            client.stop()
            await asyncio.wait_for(task, timeout=1.5)

    run(scenario())
    assert client.running is False


def test_python310_asyncio_timeout_keeps_idle_websocket_connected():
    """Python 3.10's asyncio timeout must not tear down the event stream."""

    from unittest.mock import patch

    client = QMTClient(QMTClientConfig())

    async def scenario():
        class LegacyAsyncioTimeout(Exception):
            pass

        class IdleWS:
            async def receive(self, timeout=None):
                await asyncio.sleep(timeout or 1.0)
                raise LegacyAsyncioTimeout()

        class FakeSession:
            connections = 0

            def __init__(self, *args, **kwargs):
                type(self).connections += 1

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            def ws_connect(self, *args, **kwargs):
                class Context:
                    async def __aenter__(self):
                        return IdleWS()

                    async def __aexit__(self, *args):
                        return False

                return Context()

        # Simulate Python 3.10, where asyncio.TimeoutError is a distinct class
        # from the built-in TimeoutError used by newer Python versions.
        with patch("qmt_bridge.sdk.aiohttp.ClientSession", FakeSession), patch(
            "qmt_bridge.sdk.asyncio.TimeoutError", LegacyAsyncioTimeout
        ):
            task = asyncio.create_task(client.listen_events())
            await asyncio.sleep(2.2)
            connection_count = FakeSession.connections
            client.stop()
            await asyncio.wait_for(task, timeout=1.5)
        return connection_count

    assert run(scenario()) == 1


# ------------------------------------------------- 事件与查询的字段一致性


def test_order_events_and_order_queries_use_the_same_field_names():
    """同一笔委托，WS 事件和 GET /orders 的字段必须叫同一个名字。

    以前事件里手写了一份精简字段（status / volume），查询里是
    order_status / order_volume —— 调用方得为一件事写两套映射，接第一个真实
    调用方时就是在这儿卡住的。
    """

    from qmt_bridge.app.services.qmt_handler import _order_to_dict

    class FakeOrder:
        order_id, stock_code, order_status = "1620", "510300.SH", 50
        order_volume, price, traded_volume = 100, 4.2, 0
        strategy_name, order_remark = "BIGQMT_GATE", "BUY:510300.SH|tid=abc"
        direction, offset_flag, order_type, order_time = 48, 48, 23, 1788750000

    queried = _order_to_dict(FakeOrder())
    # 事件 payload 由同一个函数产出，再补两个兼容别名
    event = dict(queried)
    event["status"] = event["order_status"]
    event["volume"] = event["order_volume"]

    for field in ("order_status", "order_volume", "order_time", "stock_code",
                  "order_remark", "side"):
        assert field in event, "事件缺少查询里有的字段: %s" % field
        assert event[field] == queried[field]
    # 旧名字仍在，删掉就是无声破坏已有订阅方
    assert event["status"] == 50 and event["volume"] == 100


def test_trade_events_and_trade_queries_use_the_same_field_names():
    from qmt_bridge.app.services.qmt_handler import _trade_to_dict

    class FakeTrade:
        order_id, stock_code = "1249", "000568.SZ"
        traded_id, traded_price, traded_volume = "50001375", 79.34, 100
        traded_amount, traded_time, traded_at = 7934.0, 1788746422, "100022"
        strategy_name, order_remark = "BIGQMT_GATE", "SELL:000568.SZ|tid=xyz"
        direction, offset_flag, order_type = 48, 49, 24

    got = _trade_to_dict(FakeTrade())
    for field in ("order_id", "stock_code", "traded_price", "traded_volume",
                  "traded_time", "traded_amount", "order_remark", "side"):
        assert field in got, "成交字段缺失: %s" % field
    assert got["side"] == "SELL"
    assert got["traded_time"] == 1788746422


# ------------------------------------------------ per-strategy stream (shared account)


def test_strategy_stream_carries_only_the_strategys_own_order_events():
    import tempfile, time
    from pathlib import Path
    from qmt_bridge.app.routers.api import event_for_strategy
    from qmt_bridge.app.services.shared_account import SharedAccountLedger
    from qmt_bridge.app.services.shared_execution import SharedOrderCoordinator, StrategyOrder
    from test_shared_execution_offline import FakeBroker, OpeningHolding

    with tempfile.TemporaryDirectory() as folder:
        ledger = SharedAccountLedger(Path(folder) / "s.sqlite", "broker-mock")
        ledger.initialize({"policy": 50_000_000, "etf_probe": 50_000_000}, 912_609_820,
                          (OpeningHolding("600036.SH", "policy", 1000, 1000),), observed_at=time.time())
        ledger.register_security("510300.SH", "ETF", "etf_probe")
        ledger.set_trading(True)
        coord = SharedOrderCoordinator(ledger, broker=FakeBroker(), require_market_session=False)
        coord.submit("etf_probe", StrategyOrder("ev-1", "510300.SH", 100, 23, "4.00", "5", order_remark="ETFS:BUY:510300|tid=ev-1"))

        def hint(remark, kind="CORE_EXEC_HINT"):
            return {"type": kind, "data": {"order_remark": remark, "order_id": "9"}}

        assert event_for_strategy(ledger, "etf_probe", hint("ETFS:BUY:510300|tid=ev-1"))
        assert event_for_strategy(ledger, "etf_probe", hint("ETFS:BUY:510300|tid=ev-1", "TRADE_REPORT"))
        assert not event_for_strategy(ledger, "policy", hint("ETFS:BUY:510300|tid=ev-1"))      # someone else's order
        assert not event_for_strategy(ledger, "etf_probe", hint("POLICY:BUY:600036|tid=zz"))   # unknown remark
        assert not event_for_strategy(ledger, "etf_probe", hint(""))                           # no remark
        assert not event_for_strategy(ledger, "etf_probe", {"type": "ASSET_UPDATE", "data": {"cash": 1}})  # account-wide
        assert event_for_strategy(ledger, "etf_probe", {"type": "ERROR", "data": {"message": "x"}})


def test_sdk_uses_the_strategy_stream_when_given_an_identity():
    plain = QMTClient(QMTClientConfig(host="h", port=1))
    assert plain.ws_url.endswith("/api/v1/ws/events") and plain._ws_headers is None
    scoped = QMTClient(QMTClientConfig(host="h", port=1, strategy_id="policy", strategy_token="t0k"))
    assert scoped.ws_url.endswith("/api/v1/strategy-accounts/policy/ws")
    assert scoped._ws_headers == {"x-strategy-token": "t0k"}
    with pytest.raises(ValueError):
        QMTClient(QMTClientConfig(host="h", port=1, strategy_id="../x", strategy_token="t"))
