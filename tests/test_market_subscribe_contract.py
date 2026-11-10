"""Optional market subscription forwarding only; no QMT/network lifecycle."""
import asyncio
import copy
from types import SimpleNamespace

from fastapi import FastAPI
import httpx
import pytest

from qmt_bridge.sdk import QMTClient, QMTClientConfig
from qmt_bridge.app.routers import api


def test_invalid_bar_query_is_HTTP422_without_reaching_native_data(monkeypatch):
    from qmt_bridge.bar_queries import BarReadLimits, validate_bar_read
    def read(stock_code, count, *args, **kwargs):
        validate_bar_read(dict(stock_list=[stock_code], period="1d", count=count), BarReadLimits())
        pytest.fail("invalid count reached native data")
    monkeypatch.setattr(api, "qmt_service", SimpleNamespace(get_market_data=read))
    app = FastAPI(); app.include_router(api.router)
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://offline") as http:
            return await http.get("/market_data", params={"stock_code":"opaque", "count":5001})
    response = asyncio.run(run())
    assert response.status_code == 422
    assert "query budget" in response.json()["detail"]


def test_unsupported_backend_capability_is_HTTP501(monkeypatch):
    def tick(stock_code):
        raise NotImplementedError("core read-only provider does not support get_full_tick")
    def bars(*args, **kwargs):
        raise NotImplementedError("data preparation is a separate capability of this read-only adapter")
    monkeypatch.setattr(api, "qmt_service", SimpleNamespace(get_tick_data=tick, get_market_data=bars))
    app = FastAPI(); app.include_router(api.router)
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://offline") as http:
            return (await http.get("/tick", params={"stock_code": "opaque"}),
                    await http.get("/market_data", params={"stock_code": "opaque", "download": True}))
    for response, text in zip(asyncio.run(run()), ("get_full_tick", "data preparation")):
        assert response.status_code == 501
        assert text in response.json()["detail"]


@pytest.mark.parametrize("subscribe", [None, False, True])
@pytest.mark.parametrize("batch", [False, True])
def test_sdk_omits_none_and_preserves_explicit_subscription_without_mutation(subscribe, batch):
    client = QMTClient(QMTClientConfig())
    calls = []
    codes, fields = ["00700.HK", "IF2612.IF"], ["time", "close", "amount"]
    original = copy.deepcopy((codes, fields))

    async def request(method, path, **kwargs):
        calls.append((method, path, copy.deepcopy(kwargs)))
        return 200, {} if batch else {"bars": []}

    client._request_json_with_retry = request
    options = dict(period="15m", count=37, start_time="20240102100000",
                   end_time="20240103150000", dividend_type="back_ratio",
                   fill_data=False, download=False, subscribe=subscribe)
    if batch:
        asyncio.run(client.get_market_data_batch(codes, field_list=fields, **options))
    else:
        asyncio.run(client.get_kline(codes[0], **options))
    assert (codes, fields) == original and len(calls) == 1
    method, path, kwargs = calls[0]
    assert (method, path) == (("POST", "/market_data/batch") if batch else ("GET", "/market_data"))
    payload = kwargs["json" if batch else "params"]
    assert payload["period"] == "15m" and payload["count"] == 37
    assert payload["start_time"] == options["start_time"]
    assert payload["end_time"] == options["end_time"]
    assert payload["dividend_type"] == "back_ratio"
    if subscribe is None:
        assert "subscribe" not in payload
    elif batch:
        assert payload["subscribe"] is subscribe
    else:
        # aiohttp query parameters need textual booleans; FastAPI restores bool.
        assert payload["subscribe"] == str(subscribe).lower()
    assert payload["fill_data"] is False if batch else payload["fill_data"] == "false"
    assert payload["download"] is False if batch else payload["download"] == "false"


@pytest.mark.parametrize("subscribe", [None, False, True])
@pytest.mark.parametrize("batch", [False, True])
def test_HTTP_routes_preserve_legacy_args_and_only_forward_explicit_subscription(monkeypatch, subscribe, batch):
    calls = []
    def service(*args, **kwargs):
        calls.append((args, kwargs))
        return {} if batch else {"bars": []}
    async def call(fn, *args, **kwargs):
        return fn(*args, **kwargs)
    monkeypatch.setattr(api, "qmt_service", SimpleNamespace(get_market_data=service,
                                                          get_market_data_ex=service))
    monkeypatch.setattr(api, "_call_api", call)
    app = FastAPI(); app.include_router(api.router)
    body = dict(period="15m", count=37, start_time="20240102100000", end_time="20240103150000",
                dividend_type="back_ratio", fill_data=False, download=False)
    if batch:
        body.update(stock_list=["600036.SH", "IF2612.IF"], field_list=["close"])
    else:
        body["stock_code"] = "600036.SH"
    if subscribe is not None:
        body["subscribe"] = subscribe
    before = copy.deepcopy(body)
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://offline") as http:
            if batch:
                return await http.post("/market_data/batch", json=body)
            query = {key: str(value).lower() if type(value) is bool else value for key, value in body.items()}
            return await http.get("/market_data", params=query)
    response = asyncio.run(run())
    assert response.status_code == 200 and body == before and len(calls) == 1
    args, kwargs = calls[0]
    if batch:
        assert args == (["close"], ["600036.SH", "IF2612.IF"], "15m",
                        "20240102100000", "20240103150000", 37, "back_ratio", False, False)
    else:
        assert args == ("600036.SH", 37, "20240102100000", "20240103150000",
                        False, "15m", "back_ratio", False)
    assert kwargs == ({} if subscribe is None else {"subscribe": subscribe})
    if subscribe is not None:
        assert kwargs["subscribe"] is subscribe
