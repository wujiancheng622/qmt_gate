"""Verified HK identities pass through market routes; no live QMT I/O."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from qmt_bridge.app.routers import api
from test_core_provider import make


@pytest.fixture
def market(monkeypatch):
    monkeypatch.setattr(api.settings, "QMT_ROLE", "market")
    calls = []

    async def call(fn, *args, **kwargs):
        calls.append((fn.__name__, args, kwargs))
        return {"observed": True}

    monkeypatch.setattr(api, "_call_api", call)
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1")
    return TestClient(app), calls


@pytest.mark.parametrize("code", ["03968.HK", "00939.HK", "600036.SH", "000001.SZ", "920001.BJ"])
def test_routes_preserve_market_identity_and_batch_options(market, code):
    client, calls = market
    for route in ("instrument", "tick", "market_data"):
        params = {"stock_code": code, "count": 2, "dividend_type": "none"}
        assert client.get("/api/v1/" + route, params=params).status_code == 200
        assert calls[-1][1][0] == code
    body = dict(stock_list=[code], period="1d", start_time="20201107", end_time="20261106",
                count=-1, fill_data=False, dividend_type="none", download=False, subscribe=False)
    assert client.post("/api/v1/market_data/batch", json=body).status_code == 200
    assert calls[-1][1][1] == [code]
    assert calls[-1][1][6:] == ("none", False, False)
    assert calls[-1][2] == {"subscribe": False}
    assert client.post("/api/v1/data/download", params={"stock_code": code}).status_code == 200
    assert calls[-1][1][0] == code and calls[-1][1][4] is True


@pytest.mark.parametrize("code", ["3968.HK", "003968.HK", "03968.HGT", "03968.SGT", "03968.hk",
                                       "03968.HK\n", "０３９６８.HK", "HK", "SH", "../03968.HK", ""])
def test_invalid_or_unverified_aliases_fail_before_provider(market, code):
    client, calls = market
    for route in ("instrument", "tick", "market_data"):
        assert client.get("/api/v1/" + route, params={"stock_code": code}).status_code == 422
    assert client.post("/api/v1/market_data/batch", json={"stock_list": ["03968.HK", code]}).status_code == 422
    assert client.post("/api/v1/data/download", params={"stock_code": code}).status_code == 422
    assert calls == []


def test_hk_future_window_still_fails_before_provider(market):
    client, calls = market
    assert client.get("/api/v1/market_data", params={"stock_code": "03968.HK", "start_time": "99990101"}).status_code == 422
    assert not calls


def test_provider_preserves_hk_and_resource_budgets():
    provider, transport, channel = make(secret=None, read_only=True)
    provider.start(object())
    try:
        result = provider.xtdata.get_market_data_ex(stock_list=["03968.HK", "00939.HK"],
            period="1d", start_time="20161107", end_time="20261106", count=-1,
            dividend_type="none", fill_data=False, subscribe=False)
        assert set(result) == {"03968.HK", "00939.HK"}
        sent = provider.xtdata._data.calls[-1]
        assert sent["stock_list"] == ["03968.HK", "00939.HK"] and sent["fill_data"] is False
        assert {"沪港通", "深港通"} <= set(provider.xtdata.get_sector_list())
        with pytest.raises(ValueError, match="count"):
            provider.xtdata.get_market_data_ex(stock_list=["03968.HK"], count=5001)
        with pytest.raises(ValueError, match="budget"):
            provider.xtdata.get_market_data_ex(stock_list=["03968.HK"] * 21, count=1)
    finally:
        provider.stop()


def test_hk_trading_calendar_is_not_served(market):
    # The terminal's HK calendar misses 2022-05-03/04 and is not the southbound calendar either.
    client, calls = market
    for route in ("trading_calendar", "trading_dates"):
        r = client.get("/api/v1/" + route, params={"market": "HK", "start_time": "20261001", "end_time": "20261109"})
        assert r.status_code == 422
    assert calls == []


@pytest.mark.parametrize("role", ["market", "full"])
def test_hk_bars_are_unadjusted_only(market, monkeypatch, role):
    client, calls = market
    monkeypatch.setattr(api.settings, "QMT_ROLE", role)
    for adjusted in ("front", "back", "front_ratio", "back_ratio"):
        r = client.get("/api/v1/market_data", params={"stock_code": "01093.HK", "count": 2, "dividend_type": adjusted})
        assert r.status_code == 422 and "dividend_type=none" in r.json()["detail"]
    # The route default is front, so an HK caller has to ask for none explicitly.
    assert client.get("/api/v1/market_data", params={"stock_code": "01093.HK", "count": 2}).status_code == 422
    body = dict(stock_list=["600036.SH", "01093.HK"], period="1d", count=2, dividend_type="front")
    assert client.post("/api/v1/market_data/batch", json=body).status_code == 422
    assert calls == []
    assert client.get("/api/v1/market_data", params={"stock_code": "01093.HK", "count": 2, "dividend_type": "none"}).status_code == 200
    assert client.post("/api/v1/market_data/batch", json=dict(body, dividend_type="none")).status_code == 200
    # A shares keep every adjustment mode.
    assert client.get("/api/v1/market_data", params={"stock_code": "600036.SH", "count": 2}).status_code == 200
    assert client.post("/api/v1/market_data/batch", json=dict(body, stock_list=["600036.SH"])).status_code == 200
