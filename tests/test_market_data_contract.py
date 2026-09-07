"""Market-data contract after the Big QMT migration.

The shape the service parses changed with the backend, so these tests pin the
new one:

    MiniQMT   get_market_data    -> {字段: 表(行=股票, 列=时间)}
    Big QMT   get_market_data_ex -> {代码: 表(行=时间, 列=字段)}

`get_market_data` itself is not used any more: on Big QMT it returns an empty
frame for every argument combination.
"""

import asyncio

import pandas as pd
import pytest
from qmt_bridge import QMTClient, QMTClientConfig
from qmt_bridge.app.routers import api
from qmt_bridge.app.services.qmt_handler import QMTService, _bridge


def service():
    return object.__new__(QMTService)


def frame(**columns):
    """一只标的的行情表：行=时间标签，列=字段。"""

    return pd.DataFrame(columns, index=["20260904"])


def test_sdk_passes_none_no_fill_download_and_unlimited_count(monkeypatch):
    client = QMTClient(QMTClientConfig())
    calls = []

    async def request(method, path, **kwargs):
        calls.append(kwargs["params"])
        return 200, {"bars": []}

    monkeypatch.setattr(client, "_request_json_with_retry", request)
    asyncio.run(client.get_kline("510300.SH", count=-1, dividend_type="none", fill_data=False, download=True))
    assert calls[0]["fill_data"] == "false" and calls[0]["download"] == "true"
    assert calls[0]["dividend_type"] == "none" and calls[0]["count"] == -1


def test_router_forwards_fill_flag(monkeypatch):
    args = []

    async def call(fn, *values):
        args.extend(values)
        return {}

    monkeypatch.setattr(api, "_call_api", call)
    asyncio.run(api.get_market_data("510300.SH", dividend_type="none", fill_data=False))
    assert args[-2:] == ["none", False]


def test_service_exposes_preclose_suspend_and_never_fills(monkeypatch):
    """Bars carry preClose/suspendFlag, and fill_data/dividend_type pass through."""

    def get_data_ex(**kwargs):
        assert kwargs["fill_data"] is False and kwargs["dividend_type"] == "none"
        return {"510300.SH": frame(time=[1788451200000], open=[4.6], high=[4.7], low=[4.5],
                                   close=[4.6], volume=[12.5], amount=[5700],
                                   preClose=[4.5], suspendFlag=[0])}

    monkeypatch.setattr(_bridge.xtdata, "get_market_data_ex", get_data_ex, raising=False)
    result = service().get_market_data("510300.SH", dividend_type="none", fill_data=False)
    assert result["fill_data"] is False
    bar = result["bars"][0]
    assert bar["preClose"] == 4.5
    assert bar["suspendFlag"] == 0
    assert bar["volume"] == 12.5
    # 终端没给的字段是 None，不是补 0 —— 「没有这个数」不等于「这个数是 0」。
    assert bar["settle"] is None


def test_nan_never_reaches_the_client(monkeypatch):
    """NaN 必须变成 None：json.dumps 会写出裸 NaN，那不是合法 JSON。"""

    import json
    import math

    def get_data_ex(**kwargs):
        return {"510300.SH": frame(time=[1788451200000], open=[4.6], high=[4.7], low=[4.5],
                                   close=[4.6], volume=[12.5], amount=[5700],
                                   preClose=[4.5], suspendFlag=[0],
                                   settle=[math.nan], openInterest=[0])}

    monkeypatch.setattr(_bridge.xtdata, "get_market_data_ex", get_data_ex, raising=False)
    result = service().get_market_data("510300.SH")
    assert result["bars"][0]["settle"] is None
    json.dumps(result, allow_nan=False)  # 会抛就说明还有 NaN 漏出去


def test_time_is_an_int_in_both_market_data_endpoints(monkeypatch):
    """两个行情接口的 time 口径必须一致；Big QMT 按取数路径可能给 float64。"""

    def get_data_ex(**kwargs):
        return {"510300.SH": frame(time=[1788451200000.0], close=[4.6])}

    monkeypatch.setattr(_bridge.xtdata, "get_market_data_ex", get_data_ex, raising=False)
    single = service().get_market_data("510300.SH")
    batch = service().get_market_data_ex(field_list=["time", "close"], stock_list=["510300.SH"])
    assert isinstance(single["bars"][0]["time"], int)
    assert isinstance(batch["510300.SH"][0]["time"], int)


def test_download_endpoint_does_not_require_query_result(monkeypatch):
    calls = []
    monkeypatch.setattr(_bridge.xtdata, "download_history_data",
                        lambda **kwargs: calls.append(kwargs), raising=False)
    result = service().get_market_data("510300.SH", count=0, download=True)
    assert len(calls) == 1 and result["bars"] == []
    # 下载的复权口径必须和随后的查询一致，否则复权缓存不命中。
    assert calls[0]["dividend_type"] == "front"


@pytest.mark.parametrize(
    ("method", "patched"),
    [
        ("get_market_data", "get_market_data_ex"),
        ("get_divid_factors", "get_divid_factors"),
    ],
)
def test_none_is_not_a_successful_empty_response(monkeypatch, method, patched):
    """行情/分红回 None 意味着这一路取数坏了，不能当成「没有数据」放过去。"""

    monkeypatch.setattr(_bridge.xtdata, patched, lambda *a, **k: None, raising=False)
    with pytest.raises(RuntimeError, match="unavailable"):
        getattr(service(), method)("510300.SH")


def test_an_unknown_instrument_is_not_a_service_failure(monkeypatch):
    """合约详情是上面那条的例外：查不到是「这个代码不存在」，不是服务坏了。

    这里原本也抛含 "unavailable" 的 RuntimeError，被路由层映射成 503，于是
    SDK 的 5xx 重试会把同一个不存在的代码重试三遍 —— 每遍都白占桥的主线程，
    而结果永远不会变。现在返回 None，路由层翻成 404。
    """

    monkeypatch.setattr(_bridge.xtdata, "get_instrument_detail",
                        lambda *a, **k: None, raising=False)
    assert service().get_instrument_detail("999999.SZ") is None


def test_historical_dates_accept_both_backends(monkeypatch):
    """日历归一同时认毫秒时间戳（MiniQMT）和 YYYYMMDD 字符串（Big QMT）。"""

    monkeypatch.setattr(_bridge.xtdata, "get_trading_dates",
                        lambda *args: [1788451200000], raising=False)
    assert service().get_trading_dates("SH", "20260901", "20260904") == ["20260904"]

    monkeypatch.setattr(_bridge.xtdata, "get_trading_dates",
                        lambda *args: ["20260903", "20260904"], raising=False)
    assert service().get_trading_dates("SH", "20260901", "20260904") == ["20260903", "20260904"]


def test_future_calendar_failure_stays_explicit(monkeypatch):
    def fail(*args):
        raise RuntimeError("function not realize")

    monkeypatch.setattr(_bridge.xtdata, "get_trading_calendar", fail, raising=False)
    with pytest.raises(RuntimeError, match="holiday calendar unavailable"):
        service().get_trading_calendar("SH", "20260901", "20260910")


def test_divid_factors_rebuilt_from_the_bridge_dict(monkeypatch):
    """Big QMT 回 {毫秒串: [7 因子]}，对外仍是 {columns, rows, index, count}。"""

    monkeypatch.setattr(
        _bridge.xtdata, "get_divid_factors",
        lambda *a, **k: {"1421683200000": [0.1, 0, 0, 0, 0, 1.0, 1.0],
                         "1355760000000": [0.033, 0, 0, 0, 0, 1.0, 1.0]},
        raising=False,
    )
    result = service().get_divid_factors("510300.SH")
    assert result["columns"][:3] == ["interest", "stockBonus", "stockGift"]
    assert result["count"] == 2
    # 按时间升序，不是按字典插入序。
    assert result["index"] == ["20121218", "20150120"]
    assert result["rows"][0][0] == 0.033


@pytest.mark.parametrize("value", [None, {}, {"calendar": None}])
def test_sdk_does_not_turn_failed_calendar_into_empty_sessions(monkeypatch, value):
    client = QMTClient(QMTClientConfig())

    async def request(*args, **kwargs):
        return 200, value

    monkeypatch.setattr(client, "_request_json_with_retry", request)
    with pytest.raises(RuntimeError, match="unavailable"):
        asyncio.run(client.get_trading_calendar("SH", "20260901", "20260904"))
