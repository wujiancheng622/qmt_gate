"""Isolated core service selection; no live transport or normal service start."""
from types import SimpleNamespace

import pandas as pd
import pytest

from qmt_bridge.app.services import qmt_handler
from qmt_bridge.app.services.qmt_handler import QMTService
from qmt_bridge.app.schemas.models import Direction, OrderRequest
from qmt_bridge.core_provider import SOURCE_COMMIT
from qmt_bridge.bar_queries import BarReadLimits, validate_bar_read

ACCOUNT = "12345678"


def info():
    return dict(version="0.3.71", source_commit=SOURCE_COMMIT,
                bridge_family="qmt-gate-core-pipe-v1", core_protocol=1,
                account_id=ACCOUNT, native_sdk_enabled=False, business_in_qmt=False,
                execution_authorization=dict(account_id=ACCOUNT, auth_scheme="hmac-sha256-v1",
                    auth_enabled=True, max_ttl=120, session_id="offline-session-123456789"))


class Trader:
    def __init__(self, provider):
        self.provider, self.client = provider, self
        self.calls = []

    def call(self, method):
        assert self.provider.started, "provider.start must precede SDK access"
        self.calls.append(method)
        return self.provider.info if method == "get_deployment_info" else {"pong": self.provider.alive}

    def start(self):
        raise AssertionError("legacy SDK lifecycle must not run")

    connect = start
    stop = start
    subscribe = start

    def query_stock_asset(self, account):
        return SimpleNamespace(account_id=ACCOUNT, cash=1000, market_value=200, total_asset=1200)

    def query_stock_positions(self, account):
        return []

    def query_stock_orders(self, account, cancelable_only=False):
        return []

    def query_stock_trades(self, account):
        return []

    def order_stock(self, *args):
        raise AssertionError("financial trader dispatch forbidden")

    cancel_order_stock = order_stock


class Daily:
    def __init__(self):
        self.calls = []

    def get_market_data_ex(self, **kwargs):
        self.calls.append(kwargs)
        return {"600875.SH": pd.DataFrame([dict(time=1792115433000, open=21, high=23,
                    low=20, close=22, volume=1000, amount=22000)])}

    def get_instrument_detail(self, code):
        return {"InstrumentName": "offline", "InstrumentID": code}

    def get_trading_dates(self, market, start, end, count):
        return ["20261015"]

    def get_stock_list_in_sector(self, sector):
        return ["600875.SH"]

    def get_sector_list(self):
        raise NotImplementedError("native enumeration unavailable")


class Provider:
    def __init__(self, account_id, trade_day):
        self.account_id, self.trade_day = account_id, trade_day
        self._has_key = self._armed = False
        self.query_limits = BarReadLimits()
        self.started = False
        self.alive = True
        self.info = info()
        self.stops = 0
        self.account = SimpleNamespace(account_id=account_id)
        self.trader, self.xtdata = Trader(self), Daily()
        self.start_error = None

    def start(self, callback):
        if self.start_error:
            raise self.start_error
        self.started, self.callback = True, callback

    def _check_deployment(self):
        if not self.alive:
            raise RuntimeError("changed boot or disconnected")

    def validate_bar_request(self, params):
        return validate_bar_read(params, self.query_limits)

    def stop(self):
        self.stops += 1
        self.started = False


@pytest.fixture
def make_service(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("legacy construction/market fallback forbidden")
    monkeypatch.setattr(qmt_handler, "XtQuantTrader", forbidden)
    monkeypatch.setattr(qmt_handler._bridge, "xtdata", SimpleNamespace(
        get_market_data_ex=forbidden, get_full_tick=forbidden,
        get_trading_dates=forbidden, get_sector_list=forbidden))
    made = []
    def factory(**kwargs):
        p = Provider(**kwargs)
        made.append(p)
        return p
    s = QMTService.for_core_readonly(provider_factory=factory, account_id=ACCOUNT)
    s._start_heartbeat = lambda: None
    s._start_reconnect = lambda: None
    return s, made


def test_explicit_instance_preserves_default_singleton_and_constructs_without_start(make_service):
    s, made = make_service
    assert s is not qmt_handler.qmt_service and QMTService() is qmt_handler.qmt_service
    assert len(made) == 1 and not made[0].started and not made[0].trader.calls
    assert s.connected is False
    s.start()
    assert s.connected and s.bridge_version_match
    assert s.server_bridge_version == "0.3.71" and s.client_bridge_version == "0.3.71"
    assert s.write_ready is False and made[0].callback is s
    assert s.get_assets().cash == 1000 and s.get_positions() == []
    assert s.query_orders() == [] and s.query_trades() == []
    s.stop()
    assert made[0].stops == 1 and not s.connected


def test_financial_methods_cannot_be_enabled_by_settings_or_stale_ready(make_service, monkeypatch):
    s, made = make_service
    s.start()
    monkeypatch.setattr(qmt_handler.settings, "TRADING_ENABLED", True)
    s.write_ready = True
    order = OrderRequest(stock_code="600875.SH", volume=100, price=22,
                         direction=Direction.BUY)
    for call in (lambda: s.submit_order(order), lambda: s.cancel_order("offline")):
        with pytest.raises(RuntimeError, match="read-only"):
            call()
    assert s._update_write_ready() is False
    s.stop()


def test_daily_query_and_supported_metadata_use_same_provider(make_service):
    s, made = make_service
    with pytest.raises(RuntimeError, match="not connected"):
        s.get_instrument_detail("600875.SH")
    s.start()
    out = s.get_market_data("600875.SH", count=1, period="1d", dividend_type="back", fill_data=False)
    assert out["bars"][0]["close"] == 22
    out = s.get_market_data_ex(stock_list=["600875.SH"], period="1d", count=1)
    assert out["600875.SH"][0]["close"] == 22
    assert len(made[0].xtdata.calls) == 2
    assert s.get_instrument_detail("600875.SH")["InstrumentName"] == "offline"
    made[0].xtdata.get_instrument_detail = lambda code: {"InstrumentName": None, "ExchangeID": None}
    assert s.get_instrument_detail("08083.HK") is None
    assert s.get_trading_dates("SH", "20261015", "20261015") == ["20261015"]
    assert s.get_stock_list_in_sector("沪深A股") == ["600875.SH"]
    s.stop()


@pytest.mark.parametrize("call", [
    lambda s: s.get_tick_data("600875.SH"),
    lambda s: s.get_trading_calendar("SH", "20261015", "20261015"),
    lambda s: s.get_divid_factors("600875.SH"),
    lambda s: s.get_sector_list(),
    lambda s: s.get_market_data("600875.SH", download=True),
    lambda s: s.get_market_data_ex(stock_list=["600875.SH"], download=True),
])
def test_unsupported_never_falls_back_or_swallows_download_error(make_service, call):
    s, made = make_service
    s.start()
    with pytest.raises(NotImplementedError):
        call(s)
    assert not made[0].xtdata.calls
    s.stop()


def test_core_bars_preserve_caller_flags_dates_and_exact_count(make_service):
    s, made = make_service; s.start()
    s.get_market_data("600875.SH", period="15m", count=11,fill_data=True,subscribe=True)
    s.get_market_data_ex(stock_list=["600875.SH"], period="1d", count=5000,
                         start_time="20000101",fill_data=False,subscribe=False)
    first, second = made[0].xtdata.calls
    assert first["start_time"] == "" and first["count"] == 11 and first["fill_data"] is True
    assert first["subscribe"] is True and first["period"]=="15m"
    assert second["start_time"] == "20000101" and second["count"] == 5000
    assert second["fill_data"] is False
    assert second["subscribe"] is False
    s.stop()


@pytest.mark.parametrize("kwargs", [
    {"count": 5001}, {"count": 0}, {"count": -1}, {"count": True},
    {"count": 3, "start_time": "20260230"},
    {"count": 3, "start_time":"20260102","end_time":"20260101"},
    {"count": 3, "start_time": False}, {"count": 3, "end_time": 0},
])
def test_core_invalid_resource_or_date_is_rejected_before_data(make_service, kwargs):
    s, made = make_service; s.start()
    with pytest.raises(RuntimeError):
        s.get_market_data_ex(stock_list=["600875.SH"], period="1m", **kwargs)
    assert not made[0].xtdata.calls
    s.stop()


def test_service_factors_single_day_or_full_list(make_service):
    s, made = make_service; s.start()
    calls = []
    def factors(code, start, end):
        calls.append((code, start, end))
        return pd.DataFrame([[2.,0,0,0,0,0,1.043252]], columns=["interest","stockBonus","stockGift","allotNum","allotPrice","gugai","dr"], index=pd.to_datetime(["2025-07-11"]))
    made[0].xtdata.get_divid_factors = factors
    s.get_divid_factors("600036.SH")
    data = s.get_divid_factors("600036.SH", date="20250711")
    assert calls == [("600036.SH","",""), ("600036.SH","20250711","20250711")]
    assert data["count"] == 1 and data["index"] == ["20250711"] and data["rows"][0][0] == 2.
    s.stop()


def test_start_failure_stops_owned_provider_and_requests_reconnect_only(make_service):
    s, made = make_service
    made[0].start_error = RuntimeError("bad source")
    reconnects, heartbeats = [], []
    s._start_reconnect = lambda: reconnects.append(True)
    s._start_heartbeat = lambda: heartbeats.append(True)
    s.start()
    assert not s.connected and made[0].stops == 1
    assert reconnects == heartbeats == [True]


def test_same_factory_reconnect_replaces_all_three_paths_and_cleans_old(make_service):
    s, made = make_service
    s.start()
    s._reconnect_stop = SimpleNamespace(wait=lambda seconds: False, is_set=lambda: False)
    s._reconnect_loop()
    assert len(made) == 2 and made[0].stops == 1 and made[1].stops == 0
    assert s._core_provider is made[1] and s.trader is made[1].trader
    assert s._market_data_source("get_market_data_ex") is made[1].xtdata
    assert s.account is made[1].account and s.connected and not s.write_ready
    made[1].stop()


def test_failed_reconnect_candidate_stopped_without_legacy_fallback(make_service):
    s, made = make_service
    original = s._core_provider_factory
    def failing(**kwargs):
        p = original(**kwargs)
        p.start_error = RuntimeError("source mismatch")
        return p
    s._core_provider_factory = failing
    waits = iter([False, True])
    s._reconnect_stop = SimpleNamespace(wait=lambda seconds: next(waits), is_set=lambda: False)
    s._reconnect_loop()
    assert len(made) == 2 and made[-1].stops == 1
    assert s.trader is made[0].trader and not s.connected and not s.write_ready


@pytest.mark.parametrize("field,value", [("_has_key", True), ("_armed", True),
                                         ("account_id", "87654321"), ("trade_day", "20261015")])
def test_factory_rejects_key_or_wrong_identity_before_start(field, value):
    made = []
    def factory(**kwargs):
        p = Provider(**kwargs); setattr(p, field, value); made.append(p); return p
    with pytest.raises(RuntimeError, match="keyless matching"):
        QMTService.for_core_readonly(provider_factory=factory, account_id=ACCOUNT)
    assert made[0].stops == 1 and not made[0].started


def test_provider_callbacks_are_hints_not_normal_business_receipts(make_service):
    s, made = make_service
    s.start()
    received = []
    s.events = SimpleNamespace(publish=received.append)
    s.on_stock_order(SimpleNamespace(order_id="sample", stock_code="600875.SH", order_status=54, order_volume=100))
    s.on_stock_trade(SimpleNamespace(order_id="sample", stock_code="600875.SH", traded_id="trade",
                                    traded_time=1792115433, traded_volume=100, traded_price=22.01))
    assert len(received) == 2
    assert all(e["type"] == "CORE_EXEC_HINT" and e["evidence"] == "hint_only" for e in received)
    assert {e["source_event"] for e in received} == {"order", "trade"}
    s.stop()


@pytest.mark.parametrize("stage", ["start", "ping"])
def test_late_reconnect_candidate_after_stop_is_never_adopted(make_service, stage):
    import threading
    s, made = make_service
    s.start()
    original = s._core_provider_factory
    stopped = threading.Event()
    class Stop:
        def wait(self, seconds):
            return stopped.is_set()
        def is_set(self):
            return stopped.is_set()
    s._reconnect_stop = Stop()
    def factory(**kwargs):
        p = original(**kwargs)
        if stage == "start":
            start = p.start
            def late_start(callback):
                start(callback); stopped.set()
            p.start = late_start
        else:
            call = p.trader.call
            def late_call(method):
                result = call(method)
                if method == "ping":
                    stopped.set()
                return result
            p.trader.call = late_call
        return p
    s._core_provider_factory = factory
    s.connected = False
    s._reconnect_loop()
    assert len(made) == 2 and made[-1].stops == 1
    assert s._core_provider is made[0] and not s.connected
    made[0].stop()


@pytest.mark.parametrize("kind", ["order_error", "cancel_error"])
def test_error_callbacks_are_hints_not_authoritative_rejections(make_service, kind):
    s, made = make_service
    s.start()
    events = []
    s.events = SimpleNamespace(publish=events.append)
    getattr(s, "on_" + kind)(SimpleNamespace(order_id="sample", error_id=1,
                                            error_msg="offline unconfirmed error"))
    assert len(events) == 1 and events[0]["type"] == "CORE_EXEC_HINT"
    assert events[0]["source_event"] == kind and events[0]["evidence"] == "hint_only"
    assert events[0]["data"]["error_msg"] == "offline unconfirmed error"
    s.stop()
