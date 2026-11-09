"""Production-contract tests for the QMT bridge.

These tests never connect to QMT and never submit a real order.
"""

from __future__ import annotations

import asyncio

import threading

import pytest
from fastapi import HTTPException
from bigqmt_signal_trader import xtquant_compat as xtconstant

from qmt_bridge import QMTClient, QMTClientConfig
from qmt_bridge import sdk as sdk_module
from qmt_bridge.app.routers import api
from qmt_bridge.app.schemas.models import Direction, OrderRequest
from qmt_bridge.app.services.qmt_handler import QMTService


class FakeTrader:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def order_stock(self, *args):
        self.calls.append(args)
        return 12345


def make_service(*, connected: bool = True) -> QMTService:
    service = object.__new__(QMTService)
    service.connected = connected
    service.write_ready = connected
    service.write_block_reason = "" if connected else "QMT not connected"
    service.account = object()
    service.trader = FakeTrader()
    return service


@pytest.mark.parametrize(
    ("price", "expected_type"),
    [
        (1.234, xtconstant.FIX_PRICE),
        (0.0, 14),
    ],
)
def test_submit_order_uses_documented_price_type(price: float, expected_type: int):
    service = make_service()
    request = OrderRequest(
        stock_code="510300.SH",
        volume=100,
        price=price,
        strategy_id="strategy",
        order_remark="signal-1",
        direction=Direction.BUY,
    )

    assert service.submit_order(request) == 12345
    assert service.trader.calls[0][4] == expected_type
    assert service.trader.calls[0][7] == "signal-1"


def test_market_order_on_shenzhen_keeps_peer_price_first():
    service = make_service()
    request = OrderRequest(stock_code="000037.SZ", volume=100, price=0.0, strategy_id="strategy",
                           order_remark="signal-2", direction=Direction.BUY)
    service.submit_order(request)
    assert service.trader.calls[0][4] == xtconstant.MARKET_PEER_PRICE_FIRST


@pytest.mark.parametrize(
    "method_name",
    ["get_assets", "get_positions", "query_orders", "query_trades"],
)
def test_account_queries_fail_closed_when_disconnected(method_name: str):
    service = make_service(connected=False)
    method = getattr(service, method_name)

    with pytest.raises(RuntimeError, match="not connected"):
        method()


def test_router_maps_disconnected_to_503():
    def disconnected():
        raise RuntimeError("QMT not connected")

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(api._call_api(disconnected))

    assert exc_info.value.status_code == 503


@pytest.mark.parametrize(
    ("method_name", "trader_method"),
    [
        ("get_assets", "query_stock_asset"),
        ("get_positions", "query_stock_positions"),
        ("query_orders", "query_stock_orders"),
        ("query_trades", "query_stock_trades"),
    ],
)
def test_account_queries_fail_closed_when_qmt_returns_none(
    method_name: str,
    trader_method: str,
):
    class NoneTrader:
        def __getattr__(self, name):
            if name == trader_method:
                return lambda *_, **__: None
            raise AttributeError(name)

    service = make_service()
    service.trader = NoneTrader()

    with pytest.raises(RuntimeError, match="unavailable"):
        getattr(service, method_name)()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"market": "BJ"},
        {"start_time": "2026-01-01"},
        {"start_time": "20260730", "end_time": "20260729"},
    ],
)
def test_calendar_router_rejects_invalid_parameters(kwargs: dict[str, str]):
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(api.get_trading_calendar(**kwargs))

    assert exc_info.value.status_code == 422


def test_sdk_calendar_and_order_remark_contract(monkeypatch: pytest.MonkeyPatch):
    client = QMTClient(QMTClientConfig())
    calls: list[tuple[str, str, dict]] = []

    async def fake_request(method: str, path: str, **kwargs):
        calls.append((method, path, kwargs))
        if path == "/trading_calendar":
            return 200, {"calendar": ["20260728", "20260729"]}
        return 200, {"order_id": "42"}

    monkeypatch.setattr(client, "_request_json_with_retry", fake_request)

    dates = asyncio.run(
        client.get_trading_calendar("sh", "20260728", "20260729")
    )
    order = asyncio.run(
        client.buy(
            "510300.SH",
            100,
            strategy_id="strategy",
            order_remark="strategy:20260729:signal",
        )
    )

    assert dates == ["20260728", "20260729"]
    assert order.order_id == "42"
    assert calls[0][2]["params"]["market"] == "SH"
    assert calls[1][2]["json"]["order_remark"] == "strategy:20260729:signal"


def test_remaining_sdk_write_and_download_wrappers(monkeypatch: pytest.MonkeyPatch):
    """Pin public SDK request mappings without sending any order to the broker."""

    client = QMTClient(QMTClientConfig())
    calls: list[tuple[str, str, dict]] = []

    async def fake_request(method: str, path: str, **kwargs):
        calls.append((method, path, kwargs))
        if path == "/data/download":
            return 200, {"status": "download_initiated", "stock_code": "510300.SH"}
        if method == "DELETE":
            return 200, {"status": "cancelled", "order_status": 54}
        return 200, {"order_id": "42"}

    monkeypatch.setattr(client, "_request_json_with_retry", fake_request)

    request = OrderRequest(
        stock_code="510300.SH",
        volume=100,
        price=4.6,
        strategy_id="sdk-contract-test",
        order_remark="SDK_CONTRACT_TEST",
        direction=Direction.BUY,
    )
    submitted = asyncio.run(client.submit_order(request))
    cancelled = asyncio.run(client.cancel_order("xt1090521403"))
    sold = asyncio.run(client.sell(
        "510300.SH", 100, price=4.6, strategy_id="sdk-contract-test",
        order_remark="SDK_CONTRACT_SELL",
    ))
    downloaded = asyncio.run(client.download_history_data(
        "510300.SH", "1d", "20260918", "20260922",
    ))
    client.running = True
    client.stop()

    assert submitted.order_id == "42"
    assert cancelled["status"] == "cancelled"
    assert sold.order_id == "42"
    assert downloaded["status"] == "download_initiated"
    assert calls[0][0:2] == ("POST", "/orders")
    assert calls[0][2]["json"] == request.model_dump(mode="json")
    assert calls[1][0:2] == ("DELETE", "/orders/xt1090521403")
    assert calls[2][0:2] == ("POST", "/orders")
    assert calls[2][2]["json"]["direction"] == int(Direction.SELL)
    assert calls[2][2]["json"]["order_remark"] == "SDK_CONTRACT_SELL"
    assert calls[3][0:2] == ("POST", "/data/download")
    assert calls[3][2]["params"] == {
        "stock_code": "510300.SH",
        "period": "1d",
        "start_time": "20260918",
        "end_time": "20260922",
    }
    assert client.running is False


def test_sdk_does_not_retry_order_post(monkeypatch: pytest.MonkeyPatch):
    calls = 0

    class FakeResponse:
        status = 500

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def text(self):
            return '{"detail":"temporary"}'

    class FakeSession:
        def __init__(self, *_, **__):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        def request(self, method, url, **kwargs):
            nonlocal calls
            calls += 1
            return FakeResponse()

    monkeypatch.setattr(sdk_module.aiohttp, "ClientSession", FakeSession)
    client = QMTClient(QMTClientConfig(max_retries=3, retry_delay=0))

    with pytest.raises(Exception, match="Server error"):
        asyncio.run(client._request_json_with_retry("POST", "/orders", json={}))

    assert calls == 1


def test_calendar_service_passes_through_the_bridge(monkeypatch: pytest.MonkeyPatch):
    """日历值原样透传；只有能识别成日期的才归一，识别不了的不改写。"""

    from qmt_bridge.app.services.qmt_handler import _bridge

    monkeypatch.setattr(
        _bridge.xtdata,
        "get_trading_calendar",
        lambda market, start, end: [f"{market}:{start}:{end}"],
        raising=False,
    )
    service = make_service(connected=False)

    assert service.get_trading_calendar("SH", "20260728", "20260729") == [
        "SH:20260728:20260729"
    ]


# ------------------------------------------------- 桥私有配置的加载路径


def test_the_repo_root_is_importable():
    """仓库根目录必须在 sys.path 上。

    桥的 Redis 凭据在根目录的 `bigqmt_signal_trader_client_config.py` 里，由
    `load_client_config()` **按模块名 import**。根目录不在 sys.path 上时它静默
    返回空配置 —— 没有密码，Redis 回 `NOAUTH Authentication required`，而服务
    照常启动、进重连循环、`/health` 报 connected:false，日志里没有任何东西
    指向真正的原因。

    实测 2026-09-07：`uv run qmt-bridge`（就是仓库自带的 `run.ps1 start`）走
    console script，sys.path[0] 是 venv 的 Scripts 目录，正是坏的那一种；
    而 `python -m uvicorn` 会把 CWD 放进 sys.path，恰好能用。
    """

    import sys
    from pathlib import Path

    from qmt_bridge.app.core import config

    root = Path(config.__file__).parent.parent.parent.parent.parent
    assert str(root) in sys.path, (
        f"仓库根目录 {root} 不在 sys.path 上，桥的私有配置会 import 不到"
    )


def test_a_missing_client_config_is_reported_loudly(monkeypatch, caplog):
    """配置模块找不到时，必须直接说出来，而不是让人从 NOAUTH 一路倒推。"""

    import logging

    from qmt_bridge.app.services import qmt_handler

    monkeypatch.setattr(qmt_handler._bridge, "load_client_config",
                        lambda *a, **k: {}, raising=False)
    with caplog.at_level(logging.ERROR):
        qmt_handler._warn_if_no_client_config()

    assert "NOAUTH" in caplog.text
    assert "bigqmt_signal_trader_client_config" in caplog.text


def test_a_present_client_config_is_silent(monkeypatch, caplog):
    """配置正常时不要出声 —— 每次启动都报警的警告等于没有警告。"""

    import logging

    from qmt_bridge.app.services import qmt_handler

    monkeypatch.setattr(
        qmt_handler._bridge, "load_client_config",
        lambda *a, **k: {"redis_config": {"host": "127.0.0.1", "password": "x"}},
        raising=False)
    with caplog.at_level(logging.ERROR):
        qmt_handler._warn_if_no_client_config()

    assert caplog.text == ""


# --------------------------------------------- 重连不能漏 trader


def _reconnect_once(monkeypatch, ping_behaviour, connect_behaviour=None):
    """跑一轮 _reconnect_loop，返回 (创建的 trader 列表, 被 stop 的集合)。

    `connect_behaviour` 用来让 `connect()` 抛异常 —— 那才是生产上真正走到的
    路径（异常从 connect 里出来，落在最外层 except，而不是 ping 的内层兜底）。
    """

    from qmt_bridge.app.services import qmt_handler

    created = []
    stopped = []

    class FakeTrader:
        def __init__(self, path, session_id):
            self.session_id = session_id
            created.append(self)
            self.client = self

        def register_callback(self, cb):
            pass

        def start(self):
            pass

        def connect(self):
            if connect_behaviour is not None:
                connect_behaviour()

        def subscribe(self, account):
            pass

        def stop(self):
            stopped.append(self)

        def call(self, method, *a, **k):
            return ping_behaviour()

    monkeypatch.setattr(qmt_handler, "XtQuantTrader", FakeTrader)

    svc = qmt_handler.QMTService.__new__(qmt_handler.QMTService)
    svc.mini_qmt_path = "x"
    svc.account = object()
    svc.session_id = 0
    svc.connected = False
    svc.trader = FakeTrader("x", -1)
    svc.events = type("H", (), {"publish": staticmethod(lambda e: None)})()
    svc._reconnect_stop = threading.Event()
    svc._pushed_order_ids = set()
    svc._pushed_trade_keys = set()
    svc._roll_dedup_day = lambda: None
    svc._sync_missed_orders = lambda: None

    # 一次失败就停，够看清那一轮有没有清理
    calls = {"n": 0}
    real_wait = svc._reconnect_stop.wait

    def wait(timeout=None):
        calls["n"] += 1
        if calls["n"] >= 2:
            svc._reconnect_stop.set()
        return real_wait(0)

    svc._reconnect_stop.wait = wait
    svc._reconnect_loop()
    # 去掉构造 svc 时那个占位 trader
    return created[1:], stopped


def test_a_failed_reconnect_does_not_leak_its_trader(monkeypatch):
    """ping 抛异常时，那一轮新建的 trader 必须被停掉。

    原来只有「ping 返回假」那条分支停 trader，而桥死掉时 ping 抛的是异常
    (`redis rpc timeout`)，走的正是不停的那条。每次尝试漏一个：回调还注册着，
    Redis 消费线程还活着。

    实测 2026-09-08：桥断 42 分钟、530 次重连里 278 次走异常分支，泄漏 278 个
    trader。桥恢复后每条委托/成交事件被推 **279 遍**（278 + 1），下游 policy 的
    事件队列瞬间 1100+，真实成交几分钟写不进库；进程 308 线程、551 条 Redis 连接。
    """

    def boom():
        raise RuntimeError("redis rpc timeout: ping account_id=8880656477")

    # 异常从 connect() 出来，落在最外层 except —— 生产上就是这条
    created, stopped = _reconnect_once(
        monkeypatch, lambda: {"pong": True}, connect_behaviour=boom)
    assert created, "这一轮应该建了 trader"
    assert set(created) == set(stopped), (
        f"{len(created)} 个 trader 里只停了 {len(stopped)} 个 —— 剩下的会一直消费事件"
    )


def test_a_reconnect_whose_ping_says_no_does_not_leak_either(monkeypatch):
    """ping 正常返回但答「没活」—— 同样不能留下 trader。"""

    created, stopped = _reconnect_once(monkeypatch, lambda: {"pong": False})
    assert created
    assert set(created) == set(stopped)


def test_a_successful_reconnect_keeps_the_trader_it_adopted(monkeypatch):
    """接管成功的那个**不能**被停 —— 停了就等于刚连上又断开。"""

    created, stopped = _reconnect_once(monkeypatch, lambda: {"pong": True})
    assert len(created) == 1
    assert stopped == [] or created[0] not in stopped, "接管的 trader 被误停了"
