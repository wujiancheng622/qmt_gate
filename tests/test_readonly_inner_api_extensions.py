"""Offline tests for the 11 read-only innerApi RPC extensions and 8002 HTTP routes."""
from __future__ import annotations

import ast
import contextlib
import io
import json
import math
from pathlib import Path
import sys
import threading
import tokenize
from types import SimpleNamespace

from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
import time
import pandas as pd
import pytest

from qmt_bridge import main as bridge_main
from qmt_bridge.app.routers import api as api_router
from qmt_bridge.core_provider import _CoreClient, _CoreMarketData
from qmt_bridge.pipe_control import PipeControl, READ_METHODS

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "core" / "QMT_CORE_BASE_071_settle15.py"
TOOLS = ROOT / "data" / "upstream_0.3.71" / "tools"

NEW_RPC_METHODS = (
    "get_etf_info_ext",
    "get_industry_info",
    "get_sector_tree",
    "get_index_weight",
    "get_turnover_rate",
    "get_holders",
    "get_option_info",
    "get_future_info",
    "get_quote_extended",
    "get_history_meta",
    "get_ipo_info_ext",
)

NEW_HTTP_PATHS = {
    "/etf/info",
    "/industry/stock",
    "/industry/members",
    "/sectors/tree",
    "/index/weight",
    "/turnover_rate",
    "/holders/count",
    "/holders/top10",
    "/options/chain",
    "/options/detail",
    "/options/bsm",
    "/futures/main",
    "/quote/extended",
    "/history/st",
    "/history/index_weight",
    "/history/contracts",
    "/history/sector_stocks",
    "/ipo",
}


def test_read_methods_and_market_paths_registered():
    assert set(NEW_RPC_METHODS) <= READ_METHODS
    assert NEW_HTTP_PATHS == bridge_main._EXTENDED_MARKET_PATHS
    assert len(bridge_main._MARKET_PATHS) == 13


def test_pipe_control_allows_new_reads_without_signing():
    seen = []

    def sender(req, timeout):
        seen.append(req)
        return {
            "schema_version": 1,
            "request_id": req["request_id"],
            "account_id": req["account_id"],
            "method": req["method"],
            "ok": True,
            "data": {"echo": req["method"]},
        }

    ctl = PipeControl(sender, secret=None, account_id="12345678")
    for method in NEW_RPC_METHODS:
        res = ctl.call(method, {"sample": 1})
        assert res == {"echo": method}
    assert len(seen) == len(NEW_RPC_METHODS)


@pytest.fixture(scope="module")
def built_core():
    if not (BASE.is_file() and TOOLS.is_dir()):
        pytest.skip("core base or builder tools absent")
    sys.path.insert(0, str(ROOT / "scripts"))
    import build_qmt_core as builder

    ast.parse(builder.CORE_METHODS, feature_version=(3, 6))
    with tokenize.open(BASE) as f:
        base_source = f.read()
    output, _ = builder.build(base_source, "12345678", "offline_ext_pipe", None, TOOLS, encode_config=True)

    df_turnover = pd.DataFrame(
        {"000001.SZ": [0.012, float("nan")], "600000.SH": [None, None], "600519.SH": [None, 0.0]},
        index=["20261207", "20261208"],
    )
    df_holder = pd.DataFrame([{"stockCode": "000001.SZ", "timetag": "2026-03-31 00:00:00",
                              "holdNum": 420000, "AHoldNum": 0}])
    raw_top10 = {
        "600519.SH": {"20260930": [["B"], [], [], [], [], [], [10], [], [], []]},
        "000001.SZ": {
            "2026-09-30T00:00:00": [["A1", None, "A3"], ["Fund", "Other", "Individual"],
                                    [123, 2, 1], ["Buy"], [49.56, 0.2], [], [7, 4, 7], [], [], []],
            pd.Timestamp("2025-11-19"): [["Old"], [], [0], [], [], [], [1], [], [], []],
        },
        "600000.SH": {},
    }
    bsm_calls = []
    iopv_calls = []

    class FakeContext:
        request_id = "offline-ext-ctx"

        def set_account(self, *args):
            pass

        def run_time(self, *args, **kwargs):
            pass

        def get_industry(self, industry):
            return ["600000.SH", "000001.SZ"] if industry == "SW1银行" else []

        def get_weight_in_index(self, index_code, stock_code):
            return 5.801

        def get_turnover_rate(self, codes, start_time, end_time):
            return df_turnover

        def get_holder_num(self, codes, start_time, end_time, report_type):
            assert report_type == "report_time"
            return df_holder

        def get_option_list(self, undl, month, opt_type, is_his):
            assert (undl, month, opt_type, is_his) == ("510050.SH", "202612", "PUT", False)
            return ["10011426.SHO"]

        def get_option_undl_data(self, undl):
            return ["10011425.SHO", "10011426.SHO"]

        def get_option_detail_data(self, code):
            if code == "99999999.SHO":
                return {}
            return {"InstrumentID": "10011425", "ExchangeID": "SHO"}

        def get_option_undl(self, code):
            return {"10011425.SHO": "510050.SH", "10011426.SHO": ".", "10011427.SHO": ""}[code]

        def get_option_iv(self, code):
            return 0.21

        def bsm_price(self, *args):
            bsm_calls.append(args)
            return 0.0576

        def bsm_iv(self, opt_type, target_price, strike_price, opt_price, risk_free, days):
            bsm_calls.append((opt_type, target_price, strike_price, opt_price, risk_free, days))
            return 0.3514

        def get_main_contract(self, code):
            return {
                "IF00.IF": "IF2612", "sc00.INE": "SC00", "ZZ00.IF": "zz00.IF", "ZZ00.GF": "zz00.GF",
                "MA00.ZF": "  ", "rb00.SF": "rb2612.SF",
                "ag00.SF": "ag2612.SF", "au00.SF": "au2612.SF",
            }[code]

        def get_contract_multiplier(self, code):
            return 300

        def get_contract_expire_date(self, code):
            return {"IF2612.IF": "20261218", "rb2612.SF": "0",
                    "ag2612.SF": 99999999, "au2612.SF": None}[code]

        def get_instrumentdetail(self, code):
            if code == "999999.SZ":
                return {}
            if code == "08083.HK":
                return {"InstrumentID": None}
            symbol, market = code.split(".")
            return {"InstrumentID": symbol, "ExchangeID": market}

        def get_svol(self, code):
            assert code == "000001.SZ"
            return 414142

        def get_bvol(self, code):
            return 377479

        def is_suspended_stock(self, code):
            return False

        def get_float_caps(self, code):
            return 17170246773

        def get_total_share(self, code):
            return 17170411366

        def get_last_close(self, code):
            return 12.19

        def get_open_date(self, code):
            return 19910403

        def is_stock(self, code):
            return True

        def is_fund(self, code):
            return False

        def get_risk_free_rate(self, idx):
            return 3.5

        def get_his_st_data(self, code):
            return {"000004.SZ": []}

        def get_his_index_data(self, index_code):
            return {}

        def get_his_contract_list(self, market):
            return []

        def get_stock_list_in_sector(self, sector, date=""):
            return ["000001.SZ"] if sector == "沪深300" else []

    ns = {
        "__file__": str(ROOT / "offline_ext_core.py"),
        "__name__": "offline_ext_core",
        "get_etf_info": lambda code: {
            "510050.SH": {"etfCode": "510050", "cashBalance": 123.45},
            "920002.BJ": {}, "600519.SH": None,
        }[code],
        "get_etf_iopv": lambda code: iopv_calls.append(code) or 2.8915,
        "get_industry_name_of_stock": lambda std, code: "SW1银行",
        "get_sector_list": lambda sec: (["沪深京A股"], ["沪深板块", "指数板块"]),
        "get_market_time": lambda market: 102930,
        "get_ipo_data": lambda *args: {},
    }
    def top10(codes, holder_type, start, end, report_type):
        assert holder_type in ("holder", "flow_holder") and report_type == "report_time"
        return {code: value for code, value in raw_top10.items() if code in codes}

    ns["get_top10_holder"] = top10
    started = []
    saved_modules = {k: v for k, v in sys.modules.items() if k.startswith("bigqmt_signal_trader")}
    for k in list(saved_modules):
        sys.modules.pop(k, None)
    try:
        log = io.StringIO()
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            exec(compile(output, "offline-ext-QMT_CORE", "exec"), ns)
            load = ns["_load_local_module"]
            rpc = load("bigqmt_signal_trader.redis_rpc")
            push = load("bigqmt_signal_trader.transports.pipe_push_channel")
            rpc.RedisPubSubRpcService.start = lambda self: started.append(self)
            push.PipeQuotePushChannel.start_publisher = lambda self: None
            context = FakeContext()
            ns["init"](context)
        assert started
        yield started[-1], context, bsm_calls, iopv_calls
    finally:
        for k in list(sys.modules):
            if k.startswith("bigqmt_signal_trader"):
                sys.modules.pop(k, None)
        sys.modules.update(saved_modules)


def test_built_core_handles_all_11_readonly_extensions(built_core):
    service, _, bsm_calls, iopv_calls = built_core
    h = service.handlers

    etf = h.handle("get_etf_info_ext", {"code": "510050.SH"})
    assert etf["found"] and etf["iopv"] == 2.8915 and etf["info"]["etfCode"] == "510050"
    for code in ("920002.BJ", "600519.SH"):
        assert h.handle("get_etf_info_ext", {"code": code}) == {
            "code": code, "found": False, "info": {}, "iopv": None,
        }
    assert iopv_calls == ["510050.SH"]

    ind_s = h.handle("get_industry_info", {"mode": "stock", "code": "000001.SZ", "standard": " sw "})
    assert ind_s["industry"] == "SW1银行" and ind_s["standard"] == "SW"
    ind_m = h.handle("get_industry_info", {"mode": "members", "industry": "SW1银行"})
    assert ind_m["stocks"] == ["600000.SH", "000001.SZ"]

    tree = h.handle("get_sector_tree", {"sector": ""})
    assert tree == {"sector": "", "leaf_sectors": ["沪深京A股"], "sub_sectors": ["沪深板块", "指数板块"]}

    wt = h.handle("get_index_weight", {"index_code": "000300.SH", "stock_code": "600519.SH"})
    assert wt["weight"] == 5.801

    codes = ["600519.SH", "000001.SZ", "600000.SH", "999999.SZ"]
    tr = h.handle("get_turnover_rate", {"stock_list": codes, "start_time": "20261207", "end_time": "20261208"})
    assert tr["data"]["000001.SZ"]["20261207"] == 0.012
    assert tr["data"]["000001.SZ"]["20261208"] is None
    assert tr["missing_codes"] == ["600000.SH", "999999.SZ"] and tr["unit"] == "decimal"

    hc = h.handle("get_holders", {"mode": "count", "stock_list": ["000001.SZ"], "start_time": "20240101", "end_time": "20261208"})
    assert hc["records"][0]["holdNum"] == 420000
    ht = h.handle("get_holders", {"mode": "top10", "holder_type": "holder", "stock_list": codes, "start_time": "20240101", "end_time": "20261208"})
    assert ht["missing_codes"] == ["600000.SH", "999999.SZ"]
    old, first, third, other = ht["records"]
    assert (old["report_date"], first["report_date"]) == ("2025-11-19", "2026-09-30")
    assert first == {
        "stock_code": "000001.SZ", "report_date": "2026-09-30", "rank": 7,
        "hold_name": "A1", "holder_type": "Fund", "hold_num": 123,
        "hold_ratio": 49.56, "change_reason": "Buy",
    }
    assert third["rank"] == 7 and third["hold_ratio"] is None
    assert other["stock_code"] == "600519.SH" and other["change_reason"] is None

    with pytest.raises(ValueError, match="holder_type"):
        h.handle("get_holders", {"mode": "top10", "holder_type": "top10holder", "stock_list": ["000001.SZ"], "start_time": "20240101", "end_time": "20261208"})

    chain = {"mode": "chain", "undl_code": "510050.SH"}
    oc = h.handle("get_option_info", dict(chain, month="202612", opt_type=" put ", is_his=False))
    assert oc["contracts"] == ["10011426.SHO"]
    assert h.handle("get_option_info", chain)["contracts"] == ["10011425.SHO", "10011426.SHO"]
    for filters in ({"opt_type": "PUT"}, {"is_his": True}, {"month": "202613"}):
        with pytest.raises(ValueError, match="month|is_his"):
            h.handle("get_option_info", dict(chain, **filters))
    od = h.handle("get_option_info", {"mode": "detail", "code": "10011425.SHO"})
    assert od["undl_code"] == "510050.SH" and od["detail"]["ExchangeID"] == "SHO"
    for code in ("10011426.SHO", "10011427.SHO", "99999999.SHO"):
        assert h.handle("get_option_info", {"mode": "detail", "code": code})["undl_code"] is None
    op = h.handle("get_option_info", {"mode": "bsm_price", "opt_type": "C", "target_price": 3.0, "strike_price": 3.0, "risk_free": 0.02, "sigma": 0.2, "days": 20})
    assert math.isclose(op["value"], 0.0576)
    oi = h.handle("get_option_info", {"mode": "bsm_iv", "opt_type": "C", "target_price": 3.0, "strike_price": 3.0, "opt_price": 0.1, "risk_free": 0.02, "days": 20})
    assert math.isclose(oi["value"], 0.3514)
    price_args = {"mode": "bsm_price", "opt_type": "C", "target_price": 3.0, "strike_price": 3.0,
                  "risk_free": 0.02, "sigma": 0.2, "days": 20, "dividend": 0.15}
    with pytest.raises(ValueError, match="zero dividend"):
        h.handle("get_option_info", price_args)
    assert bsm_calls == [
        ("C", 3.0, 3.0, 0.02, 0.2, 20), ("C", 3.0, 3.0, 0.1, 0.02, 20),
    ]
    with pytest.raises(ValueError, match="dividend"):
        h.handle("get_option_info", dict(price_args, mode="bsm_iv", opt_price=0.1))

    fu = h.handle("get_future_info", {"code": "IF00.IF"})
    assert fu["found"] and fu["contract_code"] == "IF2612.IF"
    assert fu["main_contract"] == "IF2612" and fu["multiplier"] == 300 and fu["expire_date"] == "20261218"
    for code in ("sc00.INE", "ZZ00.GF", "MA00.ZF", "rb00.SF", "ag00.SF", "au00.SF"):
        assert h.handle("get_future_info", {"code": code}) == {"code": code, "found": False}

    qe = h.handle("get_quote_extended", {"code": "000001.SZ"})
    assert qe["svol"] == 414142 and qe["bvol"] == 377479 and qe["market_time"] == 102930 and qe["risk_free_rate"] == 3.5
    assert qe["units"] == {"svol_bvol": "lots_100_shares_or_10_cb_bonds",
                           "risk_free_rate": "percent", "market_time": "HHMMSS", "float_caps_total_share": "shares"}
    for code in ("999999.SZ", "08083.HK"):
        assert h.handle("get_quote_extended", {"code": code}) == {"code": code, "found": False}

    hs = h.handle("get_history_meta", {"mode": "sector", "sector": "沪深300", "date": "20240102"})
    assert hs["stocks"] == ["000001.SZ"]

    ipo = h.handle("get_ipo_info_ext", {"ipo_type": ""})
    assert ipo["data"] == {}

    json.dumps([etf, ind_s, ind_m, tree, wt, tr, hc, ht, oc, od, op, oi, fu, qe, hs, ipo], allow_nan=False)


@pytest.fixture
def market_client(monkeypatch):
    monkeypatch.setattr(api_router.settings, "QMT_ROLE", "market")
    app, router = FastAPI(), APIRouter()
    paths = bridge_main._MARKET_PATHS | bridge_main._EXTENDED_MARKET_PATHS
    router.routes.extend(route for route in api_router.router.routes if route.path in paths)
    app.include_router(router, prefix="/api/v1")
    return TestClient(app)


def test_http_routes_validation_and_dispatch(monkeypatch, market_client):
    monkeypatch.setattr(api_router.qmt_service, "get_etf_info_ext", lambda code, **_: {"code": code, "iopv": 2.89, "found": code == "510050.SH"})
    monkeypatch.setattr(api_router.qmt_service, "get_holders", lambda mode, codes, s, e, holder_type="holder", **_: {"mode": mode, "holder_type": holder_type, "records": []})
    monkeypatch.setattr(api_router.qmt_service, "get_future_info", lambda code, **_: {"code": code, "found": code == "IF00.IF", "multiplier": 300})
    monkeypatch.setattr(api_router.qmt_service, "get_stock_list_in_sector", lambda sector, **_: ["600519.SH"])
    monkeypatch.setattr(api_router.qmt_service, "get_history_meta", lambda mode, **kw: {"mode": mode, **kw, "stocks": ["000001.SZ"]})
    monkeypatch.setattr(api_router.qmt_service, "get_industry_of_stock", lambda code, standard, **_: {"standard": standard})
    monkeypatch.setattr(api_router.qmt_service, "get_sector_tree", lambda sector, **_: {"sector": sector, "leaf_sectors": ["A"], "sub_sectors": []})
    monkeypatch.setattr(api_router.qmt_service, "get_turnover_rate", lambda codes, s, e, **_: {"unit": "decimal", "missing_codes": []})
    monkeypatch.setattr(api_router.qmt_service, "get_quote_extended", lambda code, **_: {"found": code == "600519.SH", "units": {"market_time": "HHMMSS"}})

    def sender(req, timeout):
        return {
            "schema_version": 1, "request_id": req["request_id"], "account_id": req["account_id"],
            "method": req["method"], "ok": True,
            "data": req["params"],
        }

    control = PipeControl(sender, secret=None, account_id="12345678")

    def option(mode, *, deadline_mono, **params):
        if mode == "detail":
            return {"detail": {"InstrumentID": "10011425"} if params["code"] == "10011425.SHO" else {},
                    "undl_code": None}
        return control.call("get_option_info", {"mode": mode, **params})

    monkeypatch.setattr(api_router.qmt_service, "get_option_info", option)

    client = market_client

    def get(path, status=200, **params):
        response = client.get("/api/v1" + path, params=params)
        assert response.status_code == status, (path, params, response.text)
        return response.json()

    assert get("/sector_stocks", sector_name="沪深300", date="20260230") == {
        "sector": "沪深300", "stocks": ["600519.SH"],
    }
    assert get("/history/sector_stocks", sector_name=" 沪深300 ", date="20240229") == {
        "sector": "沪深300", "date": "20240229", "stocks": ["000001.SZ"],
    }
    for date in ("20260230", "20991231", "2024-02-29", ""):
        assert "date" in get("/history/sector_stocks", 422, sector_name="沪深300", date=date)["detail"]
    assert "sector_name" in get("/history/sector_stocks", 422, sector_name=" ", date="20240229")["detail"]
    get("/history/sector_stocks", 422, sector_name="沪深300")

    assert get("/etf/info", code="510050.SH")["iopv"] == 2.89
    assert get("/etf/info", 404, code="600519.SH")["detail"] == "ETF not found: 600519.SH"
    assert get("/futures/main", code="IF00.IF")["multiplier"] == 300
    assert get("/futures/main", 404, code="sc00.INE")["detail"] == "Futures main contract not available: sc00.INE"
    for code in ("bad", "600519.SH", "rb2612.SF", "MA00.ZCE"):
        get("/futures/main", 422, code=code)

    assert get("/industry/stock", code="000001.SZ", standard=" csrc ")["standard"] == "CSRC"
    assert get("/industry/stock", code="000001.SZ")["standard"] == "SW"
    for standard in ("", "CITIC", "SW1"):
        get("/industry/stock", 422, code="000001.SZ", standard=standard)
    assert get("/sectors/tree") == {"sector": "", "leaf_sectors": ["A"], "sub_sectors": []}
    assert get("/history/contracts", market=" szo ")["market"] == "SZO"
    for market in ("", "BAD", "ZCE"):
        get("/history/contracts", 422, market=market)

    dates = {"codes": "000001.SZ", "start_time": "20240101", "end_time": "20240229"}
    assert get("/turnover_rate", **dates) == {"unit": "decimal", "missing_codes": []}
    assert get("/holders/count", **dates)["mode"] == "count"
    assert get("/holders/top10", holder_type="flow_holder", **dates)["holder_type"] == "flow_holder"
    get("/holders/top10", 422, holder_type="top10holder", **dates)
    for path in ("/turnover_rate", "/holders/count", "/holders/top10"):
        for end_time in ("20991231", "20240230", "20231231"):
            assert "end_time" in get(path, 422, **dict(dates, end_time=end_time))["detail"]

    assert get("/options/chain", undl_code="510050.SH")["month"] == ""
    chain = get("/options/chain", undl_code="510050.SH", month="202612", opt_type=" put ", is_his="false")
    assert chain["opt_type"] == "PUT" and not chain["is_his"]
    for filters in ({"month": "202600"}, {"month": "202613"}, {"month": "20261201"},
                    {"opt_type": "CALL"}, {"is_his": "true"}, {"month": "202612", "is_his": "true"}):
        assert "month" in get("/options/chain", 422, undl_code="510050.SH", **filters)["detail"]
    assert get("/options/chain", undl_code="510050.SH", opt_type=" ")["month"] == ""
    for code in ("bad", "510050.SH", "10011425.SH", "100114255.SHO"):
        get("/options/detail", 422, code=code)
    assert get("/options/detail", code="10011425.SHO")["undl_code"] is None
    assert get("/options/detail", 404, code="99999999.SHO")["detail"] == "Option not found: 99999999.SHO"
    assert get("/quote/extended", code="600519.SH")["units"]["market_time"] == "HHMMSS"
    assert get("/quote/extended", 404, code="999999.SZ")["detail"] == "Instrument not found: 999999.SZ"

    bsm = {"target_price": 3, "strike_price": 4, "sigma": 0.2}
    assert get("/options/bsm", **bsm)["dividend"] == 0.0
    assert "dividend" in get("/options/bsm", 422, dividend=-0.1, **bsm)["detail"]
    for param in ("target_price", "strike_price", "risk_free", "sigma", "opt_price", "dividend"):
        for value in ("NaN", "inf", "-inf"):
            assert get("/options/bsm", 422, **{**bsm, param: value})["detail"] == "BSM numeric parameters must be finite real numbers"
    iv = {"mode": "iv", "target_price": 3, "strike_price": 4}
    assert get("/options/bsm", opt_type="P", opt_price=3.5, **iv)["dividend"] == 0.0
    assert "rounded price" in get("/options/bsm", 422, opt_type="C", opt_price=3, **iv)["detail"]
    assert "no-arbitrage" in get("/options/bsm", 422, opt_type="P", opt_price=4, **iv)["detail"]


@pytest.fixture
def offline_rpc(built_core, monkeypatch, market_client):
    service, context, _, _ = built_core
    sent = []

    def send(request, deadline):
        sent.append(request["method"])
        now = time.time()
        remaining = deadline - time.monotonic()
        return service.process_request(dict(request, _received_at=now, deadline_at=now + remaining,
                                            timeout_seconds=remaining))

    monkeypatch.setattr(service, "_publish_response", lambda *args: None)
    control = PipeControl(send, secret=None, account_id=service.account_id)
    provider = SimpleNamespace(
        _control=control, account_id=service.account_id, trade_day="20261208",
        pipe_name="offline_ext_pipe", _sdk=SimpleNamespace(_restore_jsonable=lambda value: value),
        _lock=threading.RLock(), _started=True, _closed=False, _assert_open=lambda: None,
        _extended_state_lock=threading.Lock(), _extended_retry_at=0, _extended_probe=False,
        _extended_pipe=SimpleNamespace(send=send, close=lambda: None),
    )
    market_data = _CoreMarketData(None, provider, client=_CoreClient(provider, readonly=True))
    monkeypatch.setattr(api_router.qmt_service, "_market_data_source", lambda _: market_data)
    return market_client, sent, service.handlers, context


@pytest.mark.parametrize("path,code,field,global_fn", [
    ("/etf/info", "510050.SH", "get_etf_info", True),
    ("/etf/info", "510050.SH", "get_etf_iopv", True),
    ("/futures/main", "IF00.IF", "get_main_contract", False),
    ("/futures/main", "IF00.IF", "get_contract_multiplier", False),
    ("/futures/main", "IF00.IF", "get_contract_expire_date", False),
    ("/options/detail", "10011425.SHO", "get_option_detail_data", False),
    ("/options/detail", "10011425.SHO", "get_option_undl", False),
    ("/options/detail", "10011425.SHO", "get_option_iv", False),
    ("/quote/extended", "000001.SZ", "get_instrumentdetail", False),
    ("/quote/extended", "000001.SZ", "get_svol", False),
    ("/quote/extended", "000001.SZ", "get_risk_free_rate", False),
    ("/quote/extended", "000001.SZ", "get_market_time", True),
])
def test_v3_004_native_fault_is_http_500(offline_rpc, monkeypatch, path, code, field, global_fn):
    client, sent, handlers, context = offline_rpc

    def fail(*args):
        raise RuntimeError("injected native failure")

    if global_fn:
        monkeypatch.setitem(handlers.qmt_api, field, fail)
    else:
        monkeypatch.setattr(context, field, fail)
    response = client.get("/api/v1" + path, params={"code": code})
    assert len(sent) == 1
    assert response.status_code == 500
    assert response.json() == {"detail": "pipe request rejected; do not infer a safe resend"}


@pytest.mark.parametrize("path,code", [
    ("/etf/info", "920002.BJ"), ("/etf/info", "600519.SH"),
    ("/futures/main", "ZZ00.IF"), ("/futures/main", "sc00.INE"),
    ("/options/detail", "99999999.SHO"), ("/quote/extended", "999999.SZ"),
])
def test_v3_004_native_missing_is_http_404(offline_rpc, path, code):
    client, sent, _, _ = offline_rpc
    assert client.get("/api/v1" + path, params={"code": code}).status_code == 404
    assert len(sent) == 1


@pytest.mark.parametrize("error_type,status,detail", [
    (None, 501, "QMT read capability is not supported"),
    (ValueError, 500, "pipe request rejected; do not infer a safe resend"),
    (TypeError, 500, "pipe request rejected; do not infer a safe resend"),
    (KeyError, 500, "pipe request rejected; do not infer a safe resend"),
    (NotImplementedError, 500, "pipe request rejected; do not infer a safe resend"),
])
def test_v3_005_rpc_error_class_reaches_http(offline_rpc, monkeypatch, error_type, status, detail):
    client, sent, handlers, _ = offline_rpc

    def fail(*args):
        raise error_type("injected native diagnostic")

    monkeypatch.setitem(handlers.qmt_api, "get_sector_list", fail if error_type else None)
    response = client.get("/api/v1/sectors/tree", params={"sector": "沪深板块"})
    assert sent == ["get_sector_tree"]
    assert response.status_code == status
    assert response.json() == {"detail": detail}


def test_v3_001_and_002_bsm_rejects_before_rpc(offline_rpc):
    client, sent, _, _ = offline_rpc
    path = "/api/v1/options/bsm"
    iv = {"mode": "iv", "target_price": 3, "strike_price": 3, "days": 365, "risk_free": 0.1, "opt_type": "P"}
    for query in ({**iv, "dividend": 0.1, "opt_price": 0.5},
                  {**iv, "mode": "price", "dividend": 0.1, "sigma": 0.2}):
        response = client.get(path, params=query)
        assert response.status_code == 422
        assert "zero dividend" in response.json()["detail"]
    put_bound = 3 * math.exp(-math.log1p(0.1))
    for query in ({**iv, "opt_price": put_bound}, {**iv, "opt_price": 2.95},
                  {**iv, "opt_type": "C", "opt_price": 3}):
        response = client.get(path, params=query)
        assert response.status_code == 422
        assert response.json()["detail"] in {"option price outside no-arbitrage bounds",
                                               "rounded price does not identify a finite positive IV"}
    assert sent == []
    for query in ({**iv, "opt_price": math.nextafter(put_bound, 0)},
                  {**iv, "risk_free": -0.1, "opt_price": 3.1},
                  {**iv, "opt_type": "C", "opt_price": math.nextafter(3.0, 0)}):
        assert client.get(path, params=query).status_code == 200
    assert sent == ["get_option_info"] * 3


@pytest.mark.parametrize("path,method,extra,max_codes,native", [
    ("/turnover_rate", "get_turnover_rate", {}, 50, "get_turnover_rate"),
    ("/holders/top10", "get_holders", {"mode": "top10"}, 20, "get_top10_holder"),
    ("/holders/count", "get_holders", {"mode": "count"}, 20, "get_holder_num"),
])
def test_v3_003_history_budget_at_http_and_core(offline_rpc, monkeypatch, path, method, extra, max_codes, native):
    from datetime import date, timedelta

    client, sent, handlers, context = offline_rpc
    native_calls = []
    def stub(*args):
        native_calls.append(args)
        return pd.DataFrame() if native == "get_holder_num" else {}

    if native == "get_top10_holder":
        monkeypatch.setitem(handlers.qmt_api, native, stub)
    else:
        monkeypatch.setattr(context, native, stub)

    def query(count, start, end, status):
        codes = [f"{i:06d}.SZ" for i in range(1, count + 1)]
        window = {"start_time": start, "end_time": end}
        response = client.get("/api/v1" + path, params={"codes": ",".join(codes), **window})
        assert response.status_code == status
        if status == 422:
            with pytest.raises(ValueError):
                handlers.handle(method, {"stock_list": codes, **window, **extra})

    start = date(1990, 1, 1)
    edge = start + timedelta(days=36500 // max_codes - 1)
    query(max_codes + 1, "19900101", "19900101", 422)
    query(max_codes, "19900101", "19891231", 422)
    query(max_codes, "19900101", (edge + timedelta(days=1)).strftime("%Y%m%d"), 422)
    if path == "/turnover_rate":
        query(1, "19800101", "20200102", 422)
    assert sent == native_calls == []
    query(max_codes, "19900101", edge.strftime("%Y%m%d"), 200)
    if path == "/turnover_rate":
        query(1, "19800101", "20200101", 200)
        query(1, "19900101", "20261208", 200)
    assert len(sent) == len(native_calls) == (3 if path == "/turnover_rate" else 1)


@pytest.mark.parametrize("path,name,method,params", [
    ("/sectors/tree", "sector", "get_sector_tree", {}),
    ("/industry/members", "industry", "get_industry_info", {"mode": "members"}),
    ("/history/sector_stocks", "sector_name", "get_history_meta", {"mode": "sector", "date": "20240101"}),
])
def test_v3_006_control_characters_never_reach_native(offline_rpc, path, name, method, params):
    client, sent, handlers, _ = offline_rpc
    for char in ("\x00", "\x1f", "\x7f", "\t", "\n"):
        query = {name: "沪深" + char, **({"date": params["date"]} if "date" in params else {})}
        response = client.get("/api/v1" + path, params=query)
        assert response.status_code == 422
        assert "ASCII control characters" in response.json()["detail"]
        core_name = "sector" if name == "sector_name" else name
        with pytest.raises(ValueError, match="ASCII control characters"):
            handlers.handle(method, {core_name: query[name], **params})
    assert sent == []


def test_role_routes_and_original_api_bytes(monkeypatch):
    import subprocess

    source = (ROOT / "src/qmt_bridge/app/routers/api.py").read_bytes().replace(b"\r\n", b"\n")
    baseline = subprocess.check_output(
        ["git", "show", "8cb0ad95d95ec5a8eb649963866e38b29a5db5a3:src/qmt_bridge/app/routers/api.py"], cwd=ROOT,
    ).replace(b"\r\n", b"\n")
    start = source.index("# --- 扩展只读".encode())
    stop = source.index("# --- 财务报表".encode(), start)
    assert source[:start] + source[stop:] == baseline
    source_main = (ROOT / "src/qmt_bridge/main.py").read_text(encoding="utf-8")
    definitions = ast.parse(baseline)
    original_paths = set()
    for node in definitions.body:
        if isinstance(node, ast.AsyncFunctionDef):
            for dec in node.decorator_list:
                if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and (
                    isinstance(dec.func.value, ast.Name) and dec.func.value.id == "router"
                ):
                    original_paths.add("/api/v1" + ast.literal_eval(dec.args[0]))
    for role in ("market", "full"):
        monkeypatch.setattr(api_router.settings, "QMT_ROLE", role)
        ns = {"__name__": "qmt_bridge.offline_main", "__package__": "qmt_bridge"}
        exec(compile(source_main, "offline_main.py", "exec"), ns)
        app = ns["app"]
        openapi = {path for path in app.openapi()["paths"] if path.startswith("/api/v1/")}
        extended = {"/api/v1" + path for path in NEW_HTTP_PATHS}
        if role == "market":
            assert openapi == extended | {"/api/v1" + path for path in ns["_MARKET_PATHS"]}
        else:
            assert openapi.isdisjoint(extended)
            assert original_paths - {"/api/v1/ws/events"} <= {route.path for route in app.routes}


@pytest.mark.parametrize("codes,periods,holder_type", [
    (1, 1, "holder"), (1, 2, "flow_holder"), (2, 1, "flow_holder"),
    (2, 2, "holder"), (0, 0, "holder"),
])
def test_v5_top10_native_positions_and_missing(offline_rpc, monkeypatch, codes, periods, holder_type):
    client, sent, handler, _ = offline_rpc
    asked = ["000001.SZ", "600519.SH", "999999.SZ", "999999.SZ"]
    days = ("20260331", "20260401")[:periods]
    positions = [["A", "", "B"], ["Fund"], [0, 3, 4], ["Buy"], [11.1], [], [9, 1, 2], [], [], []]

    def top10(*args):
        assert args == (asked, holder_type, "20260331", "20260401", "report_time")
        return {code: {day: positions for day in reversed(days)} for code in reversed(asked[:codes])}

    monkeypatch.setitem(handler.qmt_api, "get_top10_holder", top10)
    reply = client.get("/api/v1/holders/top10", params=dict(
        codes=",".join(asked), holder_type=holder_type, start_time="20260331", end_time="20260401"))
    assert reply.status_code == 200
    assert sent == ["get_holders"]
    assert reply.json()["missing_codes"] == list(dict.fromkeys(asked[codes:]))
    records = reply.json()["records"]
    assert [(row["stock_code"], row["report_date"], row["rank"]) for row in records] == [
        (code, f"{day[:4]}-{day[4:6]}-{day[6:]}", rank)
        for code in asked[:codes] for day in days for rank in (9, 2)
    ]
    if records:
        assert records[0]["hold_num"] == 0
        assert records[1]["hold_num"] == 4 and records[1]["hold_ratio"] is None


@pytest.mark.parametrize("raw", [
    "", [], {"999999.SZ": {}}, {"000001.SZ": []}, {"000001.SZ": {"20260230": []}},
    {"000001.SZ": {"20260331": [[]] * 9}},
    {"000001.SZ": {"20260331": [["A"], [], [], [], [], [], [], [], [], []]}},
    {"000001.SZ": {"20260331": [["A"], [], [], [], [], [], ["1"], [], [], []]}},
    {"000001.SZ": {"20260331": [["A"], [], [], [], ["0"], [], [1], [], [], []]}},
])
def test_v5_top10_bad_raw_is_500(offline_rpc, monkeypatch, raw):
    client, sent, handler, _ = offline_rpc
    monkeypatch.setitem(handler.qmt_api, "get_top10_holder", lambda *args: raw)
    reply = client.get("/api/v1/holders/top10", params=dict(
        codes="000001.SZ", start_time="20260331", end_time="20260401"))
    assert reply.status_code == 500 and sent == ["get_holders"]


def test_v5_count_missing_and_zero(offline_rpc, monkeypatch):
    client, sent, _, context = offline_rpc
    query = dict(codes="999999.SZ,000001.SZ,999999.SZ", start_time="20260331", end_time="20260401")
    url = "/api/v1/holders/count"
    result = client.get(url, params=query).json()
    assert result["missing_codes"] == ["999999.SZ"]
    row = result["records"][0]
    assert list(row) == ["_index", "stockCode", "timetag", "holdNum", "AHoldNum", "BHoldNum",
                         "HHoldNum", "uncirculatedHoldNum", "circulatedHoldNum"]
    assert row["AHoldNum"] == 0 and row["BHoldNum"] is None
    for bad in ([], pd.DataFrame([{"stockCode": "000001.SZ"}]),
                pd.DataFrame([{"stockCode": "600519.SH", "timetag": "20260331"}])):
        monkeypatch.setattr(context, "get_holder_num", lambda *args: bad)
        assert client.get(url, params=query).status_code == 500
    assert sent == ["get_holders"] * 4


def independent_bsm(option, spot, strike, rate, days, sigma):
    years = days / 365.0
    discounted = strike / (1 + rate) ** years
    vol = sigma * math.sqrt(years)
    d1 = (math.log(spot) - math.log(discounted)) / vol + vol / 2
    d2 = d1 - vol

    def norm(x):
        return math.erfc(-x / math.sqrt(2)) / 2

    if option == "C":
        return spot * norm(d1) - discounted * norm(d2)
    return discounted * norm(-d2) - spot * norm(-d1)


@pytest.mark.parametrize("option,spot,strike,rate,days,sigma,published,check_iv", [
    ("P", 0.1, 100, 0.1, 30, 0.2, 99.1197, False),
    ("C", 120, 100, 0.2, 90, 0.25, 24.5714, True),
    ("P", 95, 100, 0.2, 180, 0.35, 7.4281, True),
    ("P", 0.1, 100, 0.1, 365, 0.2, 90.8091, False),
    ("C", 100, 100, 0.1, 30, 0.2, 2.6896, True),
    ("P", 100, 100, -0.15, 180, 0.25, 12.203, True),
])
def test_v5_bsm_reference_vectors(offline_rpc, monkeypatch, option, spot, strike, rate, days, sigma,
                                  published, check_iv):
    client, _, _, context = offline_rpc

    def native_price(*args):
        assert args == (option, spot, strike, rate, sigma, days)
        return round(independent_bsm(option, spot, strike, rate, days, sigma), 4)

    def native_iv(kind, s, k, price, r, d):
        low, high = 0.0001, 5
        for _ in range(60):
            midpoint = (low + high) / 2
            if independent_bsm(kind, s, k, r, d, midpoint) < price:
                low = midpoint
            else:
                high = midpoint
        return round((low + high) / 2, 4)

    monkeypatch.setattr(context, "bsm_price", native_price)
    monkeypatch.setattr(context, "bsm_iv", native_iv)
    args = dict(opt_type=option, target_price=spot, strike_price=strike, risk_free=rate, days=days)
    route = "/api/v1/options/bsm"
    result = client.get(route, params=dict(args, mode="price", sigma=sigma))
    assert result.status_code == 200 and result.json()["value"] == published
    if check_iv:
        result = client.get(route, params=dict(args, mode="iv", opt_price=published))
        assert result.status_code == 200 and result.json()["value"] == sigma


@pytest.mark.parametrize("kind,spot,strike", [("C", 200, 100), ("P", 100, 200)])
def test_v5_bsm_edges_and_bad_native(offline_rpc, monkeypatch, kind, spot, strike):
    client, sent, handler, context = offline_rpc
    args = dict(opt_type=kind, target_price=spot, strike_price=strike, risk_free=0, days=30)
    low, high = 100, 200
    for price, detail in (
        (low, "rounded price"), (high, "rounded price"),
        (low - 0.00004, "rounded price"), (high + 0.00004, "rounded price"),
        (low - 0.00006, "no-arbitrage"), (high + 0.00006, "no-arbitrage"),
    ):
        reply = client.get("/api/v1/options/bsm", params=dict(args, mode="iv", opt_price=price))
        assert reply.status_code == 422 and detail in reply.json()["detail"]
        with pytest.raises(ValueError, match=detail):
            handler.handle("get_option_info", dict(args, mode="bsm_iv", opt_price=price))
    assert sent == []
    for price in (math.nextafter(low, high), math.nextafter(high, low)):
        assert client.get("/api/v1/options/bsm", params=dict(args, mode="iv", opt_price=price)).status_code == 200
    for native in (0, -1, float("inf"), float("nan"), None, True, [0.5], "0.5"):
        monkeypatch.setattr(context, "bsm_iv", lambda *a: native)
        reply = client.get("/api/v1/options/bsm", params=dict(args, mode="iv", opt_price=150))
        assert reply.status_code == 500 and reply.json()["detail"] == "QMT could not produce a positive IV"
    for native in (99.99994, 200.00006, "150", float("nan"), True):
        monkeypatch.setattr(context, "bsm_price", lambda *a: native)
        assert client.get("/api/v1/options/bsm", params=dict(args, sigma=0.2)).status_code == 500


def test_v5_bsm_days_and_deep_regressions(offline_rpc, monkeypatch):
    client, sent, handler, context = offline_rpc
    args = dict(opt_type="C", target_price=100, strike_price=100, risk_free=0, sigma=0.2)
    route = "/api/v1/options/bsm"
    for bad in (0, 36501, 20.0, "20.0", True):
        assert client.get(route, params=dict(args, days=bad)).status_code == 422
        with pytest.raises(ValueError, match="days"):
            handler.handle("get_option_info", dict(args, mode="bsm_price", days=bad))
    for bad in (dict(risk_free=-1), dict(risk_free=math.nextafter(-1, 0), days=36500),
                dict(risk_free=1e308, days=36500), dict(dividend=0.1), dict(dividend=-0.1)):
        req = {"days": 30, **args, **bad}
        assert client.get(route, params=req).status_code == 422
        with pytest.raises(ValueError):
            handler.handle("get_option_info", dict(req, mode="bsm_price"))
    assert sent == []
    for days in (1, 36500):
        assert client.get(route, params=dict(args, days=days)).status_code == 200
    deep = dict(mode="iv", opt_type="C", target_price=200, strike_price=100, risk_free=0.1, days=30)
    assert client.get(route, params=dict(deep, opt_price=100.7803)).status_code == 422
    assert client.get(route, params=dict(deep, opt_price=100.7804)).status_code == 200
    monkeypatch.setattr(context, "bsm_iv", lambda *a: 0)
    put = dict(deep, opt_type="P", target_price=0.1, days=365, opt_price=90.8091)
    assert client.get(route, params=put).status_code == 500


def test_v5_chain_normalization_and_core_zero_calls(offline_rpc, monkeypatch):
    client, sent, handler, context = offline_rpc
    calls = []
    monkeypatch.setattr(context, "get_option_list", lambda *a: calls.append(a) or [])
    monkeypatch.setattr(context, "get_option_undl_data", lambda *a: calls.append(a) or [])
    base = dict(undl_code="510050.SH")
    for invalid in (dict(is_his=True), dict(is_his=True, month="202612"), dict(opt_type="CALL"),
                    dict(opt_type="bad", month="202612"), dict(month="202613")):
        assert client.get("/api/v1/options/chain", params=dict(base, **invalid)).status_code == 422
        with pytest.raises(ValueError):
            handler.handle("get_option_info", dict(base, **invalid, mode="chain"))
    with pytest.raises(ValueError, match="boolean"):
        handler.handle("get_option_info", dict(base, mode="chain", is_his="false"))
    assert calls == sent == []
    for params in ({}, {"opt_type": " "}, dict(month="202612"), dict(month="202612", opt_type=" Call "),
                   dict(month="202612", opt_type=" put ")):
        assert client.get("/api/v1/options/chain", params=dict(base, **params)).status_code == 200
    assert calls == [("510050.SH",)] * 2 + [("510050.SH", "202612", kind, False) for kind in ("", "CALL", "PUT")]


def test_v5_index_and_industry_identity_spies(offline_rpc, monkeypatch):
    client, _, handler, context = offline_rpc
    seen = []

    def instrument(code):
        seen.append(("detail", code))
        if code.startswith("999999"):
            return {}
        if code.startswith("999998"):
            return []
        symbol, exchange = code.split(".")
        return {"InstrumentID": symbol, "ExchangeID": exchange, "IsTrading": False}

    monkeypatch.setattr(context, "get_instrumentdetail", instrument)
    monkeypatch.setattr(context, "get_weight_in_index",
                        lambda i, s: seen.append(("weight", i, s)) or (5.801 if s == "600519.SH" else 0))
    monkeypatch.setattr(context, "is_stock", lambda code: seen.append(("stock", code)) or code == "600519.SH")
    monkeypatch.setattr(context, "is_fund", lambda code: seen.append(("fund", code)) or code == "510300.SH")
    monkeypatch.setitem(handler.qmt_api, "get_industry_name_of_stock",
                        lambda standard, code: seen.append(("industry", code)) or (
                            "SW1银行" if code == "000001.SZ" else "   "))

    def index(i, s, status, calls):
        seen.clear()
        result = client.get("/api/v1/index/weight", params=dict(index_code=i, stock_code=s))
        assert result.status_code == status
        assert seen == calls
        return result.json()

    i, s = "000300.SH", "600519.SH"
    assert index(i, s, 200, [("detail", i), ("detail", s), ("weight", i, s)]) == dict(
        index_code=i, stock_code=s, weight=5.801, unit="percent", weight_status="reported")
    assert index(i, i, 200, [("detail", i), ("weight", i, i), ("stock", i), ("fund", i)])[
        "weight_status"] == "zero_unclassified"
    index(s, "000001.SZ", 422, [("detail", s), ("detail", "000001.SZ"), ("weight", s, "000001.SZ"), ("stock", s)])
    fund = "510300.SH"
    index(fund, i, 422, [("detail", fund), ("detail", i), ("weight", fund, i), ("stock", fund), ("fund", fund)])
    index("999999.SH", s, 404, [("detail", "999999.SH")])
    index(i, "999999.SZ", 404, [("detail", i), ("detail", "999999.SZ")])
    index("999998.SH", s, 500, [("detail", "999998.SH")])
    for code, status, industry in ((fund, 200, None), ("000001.SZ", 200, "SW1银行"), ("999999.SZ", 404, None)):
        seen.clear()
        result = client.get("/api/v1/industry/stock", params={"code": code})
        assert result.status_code == status and result.json().get("industry") == industry
        assert seen == [("detail", code)] + ([("industry", code)] if status == 200 else [])


@pytest.mark.parametrize("value", [None, 0, -0.01, float("nan"), float("inf"), "0.25", True, 0.25])
def test_v5_option_detail_iv_nullable(offline_rpc, monkeypatch, value):
    client, _, _, context = offline_rpc
    monkeypatch.setattr(context, "get_option_iv", lambda *a: value)
    response = client.get("/api/v1/options/detail", params={"code": "10011425.SHO"})
    assert response.status_code == 200
    assert response.json()["iv"] == (0.25 if value == 0.25 else None)


@pytest.mark.parametrize("code,listed,float_caps,total,expected", [
    ("600519.SH", 0, 1, 2, (None, 1, 2, "shares")),
    ("510300.SH", 20210505, 2, 3, (20210505, 2, 3, "shares")),
    ("110081.SH", 20210820, 0, -1, (20210820, None, None, None)),
    ("110081.SH", 0, -1, 4, (None, None, 4, None)),
    ("000300.SH", -1, 4, 0, (None, 4, None, None)),
])
def test_v5_quote_placeholders(offline_rpc, monkeypatch, code, listed, float_caps, total, expected):
    client, _, _, context = offline_rpc
    monkeypatch.setattr(context, "is_stock", lambda c: c == "600519.SH")
    monkeypatch.setattr(context, "is_fund", lambda c: c == "510300.SH")
    monkeypatch.setattr(context, "get_open_date", lambda c: listed)
    monkeypatch.setattr(context, "get_float_caps", lambda c: float_caps)
    monkeypatch.setattr(context, "get_total_share", lambda c: total)
    monkeypatch.setattr(context, "get_svol", lambda c: 1)
    result = client.get("/api/v1/quote/extended", params={"code": code})
    assert result.status_code == 200
    data = result.json()
    assert (data["open_date"], data["float_caps"], data["total_share"],
            data["units"]["float_caps_total_share"]) == expected


def test_v5_history_sector_and_forty_year_leap_day(offline_rpc, monkeypatch):
    client, sent, handler, context = offline_rpc
    calls = []
    monkeypatch.setattr(context, "get_stock_list_in_sector", lambda *a: calls.append(a) or [])
    monkeypatch.setattr(context, "get_turnover_rate", lambda *a: calls.append(a) or {})
    for date in ("", None, "20991231", "20260229"):
        with pytest.raises(ValueError):
            handler.handle("get_history_meta", dict(mode="sector", sector=" 沪深300 ", date=date))
    assert calls == []
    result = client.get("/api/v1/history/sector_stocks", params=dict(sector_name=" 沪深300 ", date="20240229"))
    assert result.status_code == 200 and calls == [("沪深300", "20240229")]
    assert client.get("/api/v1/sectors/tree", params=dict(sector=" 沪深板块 ")).json()["sector"] == "沪深板块"
    url = "/api/v1/turnover_rate"
    assert client.get(url, params=dict(codes="000001.SZ", start_time="18600229", end_time="19000228")).status_code == 200
    assert client.get(url, params=dict(codes="000001.SZ", start_time="18600229", end_time="19000301")).status_code == 422
    assert client.get(url, params=dict(codes="000001.SZ,000001.SZ", start_time="20240229",
                                       end_time="20240229")).status_code == 200
    assert len(sent) == 4


def test_v5_core_deadline_rejects_late_requests_without_dispatch(built_core, monkeypatch):
    from qmt_bridge.pipe_control import ExtendedReadTimeout

    service, _, _, _ = built_core
    globals_ = service._client_deadline.__func__.__globals__
    native = []
    monkeypatch.setitem(service.handlers.qmt_api, "get_sector_list", lambda *args: native.append(args) or [])
    monkeypatch.setattr(service, "_publish_response", lambda *a: None)
    monkeypatch.setitem(globals_, "time", SimpleNamespace(time=lambda: 101, perf_counter=lambda: 101))
    base = dict(schema_version=1, request_id="offline-clock", account_id=service.account_id, method="get_sector_tree",
                params={}, _received_at=101.0, timeout_seconds=0.5)
    for absolute in (100.5, 101.0):
        request = dict(base, deadline_at=absolute)
        assert service._client_deadline(request) == absolute
        result = service.process_request(request)
        assert result["error"].startswith("RequestExpired")
        with pytest.raises(ExtendedReadTimeout):
            PipeControl.read_result("get_sector_tree", result)
    monkeypatch.setattr(service, "expire_margin_seconds", 0.04)
    assert service._client_deadline(dict(base, deadline_at=102.0)) == 101.46
    for bad in (True, "101", 0, float("nan"), float("inf")):
        assert service.process_request(dict(base, deadline_at=bad))["error"].startswith("QmtReadInputError:")
    assert native == []
    assert service.process_request(base)["ok"]
    assert native == [("",)]


def test_v5_extended_method_whitelist_rejects_before_resolution(monkeypatch):
    from qmt_bridge.pipe_control import PipeControlError

    class Method(str):
        pass

    def unexpected(*a, **kw):
        pytest.fail("unsupported method reached sender resolution")

    monkeypatch.setattr(api_router.qmt_service, "_market_data_source", unexpected)
    market = _CoreMarketData(None, None, SimpleNamespace(call_extended=unexpected))
    ctl = PipeControl(unexpected, None, "12345678")
    for bad in ("ping", "unknown", None, [], Method("get_sector_tree")):
        with pytest.raises(ValueError):
            api_router.qmt_service.call_readonly_rpc(bad)
        with pytest.raises(PipeControlError):
            market.call_readonly_rpc(bad)
        with pytest.raises(PipeControlError):
            ctl.exchange_extended(bad, None, 100, unexpected)


def test_v5_extended_capacity_timeout_and_cancellation(monkeypatch):
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    from fastapi import HTTPException

    async def scenario():
        started, finish, queued = threading.Event(), threading.Event(), threading.Event()
        slots = threading.BoundedSemaphore(2)
        calls = []
        clock = SimpleNamespace(now=100.0)
        monkeypatch.setattr(api_router, "time", SimpleNamespace(monotonic=lambda: clock.now))
        monkeypatch.setattr(api_router, "_EXTENDED_SLOTS", slots)

        def slow(label, *, deadline_mono):
            calls.append((label, deadline_mono))
            started.set()
            assert finish.wait(2)
            return {}

        def must_not_run(*args, **kwargs):
            queued.set()
            return {}

        with ThreadPoolExecutor(max_workers=1) as executor:
            monkeypatch.setattr(api_router, "_EXTENDED_EXECUTOR", executor)
            try:
                running = asyncio.create_task(api_router._call_extended(100.06, slow, "running"))
                assert await asyncio.to_thread(started.wait, 1)
                waiting = asyncio.create_task(api_router._call_extended(100.1, must_not_run))
                await asyncio.sleep(0)
                waiting.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await waiting
                with pytest.raises(HTTPException) as full:
                    await api_router._call_extended(100.2, must_not_run)
                assert full.value.status_code == 429
                with pytest.raises(HTTPException) as timeout:
                    await running
                assert timeout.value.status_code == 504
                with pytest.raises(HTTPException) as still_full:
                    await api_router._call_extended(100.2, must_not_run)
                assert still_full.value.status_code == 429
                clock.now = 100.11
            finally:
                finish.set()
            await asyncio.wrap_future(executor.submit(lambda: None))
            assert calls == [("running", 100.06)] and not queued.is_set()
            assert await api_router._call_extended(100.2, lambda **kw: {}) == {}
            assert slots.acquire(False)
            assert slots.acquire(False)
            slots.release()
            slots.release()

    asyncio.run(scenario())


def test_v5_extended_submission_failure_returns_admission(monkeypatch):
    import asyncio
    from fastapi import HTTPException

    def broken(*a):
        raise RuntimeError("executor shutdown")

    slots = threading.BoundedSemaphore(2)
    monkeypatch.setattr(api_router, "_EXTENDED_SLOTS", slots)
    monkeypatch.setattr(api_router, "_EXTENDED_EXECUTOR", SimpleNamespace(submit=broken))
    with pytest.raises(HTTPException) as failed:
        asyncio.run(api_router._call_extended(time.monotonic() + 1, lambda **kw: {}))
    assert failed.value.status_code == 500
    assert slots.acquire(False) and slots.acquire(False)
    slots.release()
    slots.release()


def provider_fixture(send):
    def legacy(request, timeout):
        return dict(request, ok=True, data={"legacy": True})

    control = PipeControl(legacy, None, "12345678")
    provider = SimpleNamespace(
        _control=control, account_id=control.account_id, trade_day="20261209",
        pipe_name="offline-ext", _sdk=SimpleNamespace(_restore_jsonable=lambda value: value),
        _lock=threading.RLock(), _started=True, _closed=False, _assert_open=lambda: None,
        _extended_state_lock=threading.Lock(), _extended_retry_at=0, _extended_probe=False,
        _extended_pipe=SimpleNamespace(send=send, close=lambda: None),
    )
    return provider, _CoreClient(provider, readonly=True)


def test_v5_provider_lock_budget_expires_without_writing(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from qmt_bridge.pipe_control import ExtendedReadTimeout

    sent = []
    provider, client = provider_fixture(lambda *a: sent.append(a))
    with ThreadPoolExecutor(max_workers=1) as pool:
        with provider._lock:
            future = pool.submit(client.call_extended, "get_sector_tree", {}, time.monotonic() + 0.07)
            with pytest.raises(ExtendedReadTimeout) as exc:
                future.result(timeout=0.5)
            assert not exc.value.dispatched
    assert sent == [] and provider._extended_retry_at == 0


def test_v5_breaker_competing_probe_recovery_and_legacy_admission(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from qmt_bridge import core_provider
    from qmt_bridge.pipe_control import ExtendedReadTimeout, ExtendedReadUnavailable
    from qmt_bridge.readonly_bsm import QmtReadInputError

    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(core_provider, "time", SimpleNamespace(monotonic=lambda: clock.now))
    sent = []
    entered, complete = threading.Event(), threading.Event()
    outcomes = iter(("unwritten", "timeout", "unavailable", "recovery", "ok"))

    def sender(request, deadline):
        sent.append((request["method"], deadline))
        outcome = next(outcomes)
        if outcome == "unwritten":
            raise ExtendedReadTimeout()
        if outcome == "timeout":
            raise ExtendedReadTimeout(dispatched=True)
        if outcome == "unavailable":
            raise ExtendedReadUnavailable(dispatched=True)
        if outcome == "recovery":
            entered.set()
            assert complete.wait(2)
            return dict(request, ok=False, error="QmtReadInputError: fake business rejection")
        return dict(request, ok=True, data={"ready": True})

    provider, client = provider_fixture(sender)
    with pytest.raises(ExtendedReadTimeout):
        client.call_extended("get_sector_tree", {}, 101)
    assert not provider._extended_retry_at
    with pytest.raises(ExtendedReadTimeout):
        client.call_extended("get_sector_tree", {}, 102)
    assert provider._extended_retry_at == 102
    assert client.call("ping") == {"legacy": True}
    with pytest.raises(ExtendedReadUnavailable):
        client.call_extended("get_holders", {}, 110)
    clock.now = 102
    with pytest.raises(ExtendedReadUnavailable):
        client.call_extended("get_sector_tree", {}, 120)
    assert provider._extended_retry_at == 104
    clock.now = 104
    with ThreadPoolExecutor(max_workers=2) as pool:
        probe = pool.submit(client.call_extended, "get_sector_tree", {}, 110)
        try:
            assert entered.wait(1)
            second = pool.submit(client.call_extended, "get_holders", {}, 110)
            with pytest.raises(ExtendedReadUnavailable):
                second.result(timeout=0.5)
        finally:
            complete.set()
        with pytest.raises(QmtReadInputError):
            probe.result(timeout=0.5)
    assert provider._extended_retry_at == 0 and not provider._extended_probe
    assert client.call_extended("get_sector_tree", {}, 110) == {"ready": True}
    assert sent == [("get_sector_tree", d) for d in (101, 102, 106, 108, 108)]


def test_v5_http_core_expired_is_504_without_breaker(built_core, offline_rpc, monkeypatch):
    service, _, _, _ = built_core
    client, sent, _, _ = offline_rpc
    normal = service.process_request
    monkeypatch.setattr(service, "process_request", lambda req: normal(dict(req, deadline_at=time.time() - 1)))
    for _ in range(2):
        assert client.get("/api/v1/sectors/tree").status_code == 504
    assert sent == ["get_sector_tree", "get_sector_tree"]
