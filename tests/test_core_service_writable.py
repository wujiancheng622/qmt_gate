"""Writable core service: arming, readiness and dispatch with an offline provider."""
import pytest

from qmt_bridge.app.services import qmt_handler
from qmt_bridge.app.services.qmt_handler import QMTService
from qmt_bridge.app.schemas.models import Direction, OrderRequest

from test_core_service_readonly import ACCOUNT, Provider


class KeyedProvider(Provider):
    def __init__(self, account_id, trade_day):
        super().__init__(account_id, trade_day)
        self._has_key, self.read_only, self._latched = True, False, False
        self.arm_error = None
        self.prepared = []
        self.trader.order_stock = self._order
        self.orders = []

    def prepare_history(self, code, period, start, end):
        self.prepared.append((code, period, start, end))
        if code in self.prepare_fail:
            raise RuntimeError("native download refused")

    prepared = None
    prepare_fail = ()

    def events_ready(self):
        return self.started

    def arm_writes(self):
        if self.arm_error:
            raise self.arm_error
        self._armed = True

    def _order(self, *args):
        self.orders.append(args)
        return 3061


@pytest.fixture
def writable(monkeypatch):
    monkeypatch.setattr(qmt_handler.settings, "TRADING_ENABLED", True)
    made = []

    def factory(**kwargs):
        made.append(KeyedProvider(**kwargs))
        return made[-1]

    s = QMTService.for_core_writable(provider_factory=factory, account_id=ACCOUNT)
    s._start_heartbeat = lambda: None
    s._start_reconnect = lambda: None
    return s, made


ORDER = OrderRequest(stock_code="600875.SH", volume=100, price=22.01,
                     direction=Direction.BUY, order_remark="POLICY:BUY:600875.SH|tid=x")


def test_start_arms_and_dispatches_once_through_provider(writable):
    s, made = writable
    s.start()
    assert made[0]._armed and s.write_ready, s.write_block_reason
    assert s.submit_order(ORDER) == 3061
    assert len(made[0].orders) == 1 and made[0].orders[0][1] == "600875.SH"
    s.stop()
    assert not s.write_ready


def test_trading_switch_off_never_arms(writable, monkeypatch):
    monkeypatch.setattr(qmt_handler.settings, "TRADING_ENABLED", False)
    s, made = writable
    s.start()
    assert s.connected and not made[0]._armed and not s.write_ready
    with pytest.raises(RuntimeError, match="not ready"):
        s.submit_order(ORDER)
    assert made[0].orders == []


def test_arm_failure_keeps_reads_and_closes_writes(writable):
    s, made = writable
    made[0].arm_error = RuntimeError("no live event pipe")
    s.start()
    assert s.connected and not s.write_ready and "not armed" in s.write_block_reason
    assert s.get_assets().cash == 1000
    with pytest.raises(RuntimeError, match="not armed"):
        s.cancel_order("3037")


def test_disarmed_provider_is_seen_before_the_next_heartbeat(writable):
    s, made = writable
    s.start()
    assert s.write_ready
    made[0]._armed = False  # e.g. a financial RPC raised, or a boot change latched
    with pytest.raises(RuntimeError, match="not armed"):
        s.submit_order(ORDER)
    assert made[0].orders == []


def test_reconnect_arms_the_replacement_provider(writable, monkeypatch):
    s, made = writable
    s.start()
    made[0].alive = False
    stops = iter([False, True])
    monkeypatch.setattr(s._reconnect_stop, "wait", lambda _t: next(stops))
    s._reconnect_core_readonly()
    assert len(made) == 2 and s._core_provider is made[1]
    assert made[1]._armed and s.write_ready and made[0].stops >= 1


@pytest.mark.parametrize("builder,keyed", [
    (QMTService.for_core_writable, False),
    (QMTService.for_core_readonly, True),
])
def test_provider_key_must_match_service_mode(builder, keyed):
    def factory(**kwargs):
        p = KeyedProvider(**kwargs)
        p._has_key, p.read_only = keyed, not keyed
        return p
    with pytest.raises(RuntimeError, match="matching account/day provider"):
        builder(provider_factory=factory, account_id=ACCOUNT)


def test_explicit_download_prepares_then_reads(writable, monkeypatch):
    monkeypatch.setattr(qmt_handler, "_today", lambda: "20261016")
    s, made = writable
    s.start()
    out = s.get_market_data_ex(stock_list=["600875.SH"], period="1d", count=65, download=True)
    assert made[0].prepared == [("600875.SH", "1d", "20260702", "20261016")]
    assert out["600875.SH"] and len(made[0].xtdata.calls) == 1
    s.get_market_data_ex(stock_list=["600875.SH"], period="1m", count=1, download=True)
    assert made[0].prepared[-1] == ("600875.SH", "1m", "20261016", "20261016")


def test_download_route_shape_prepares_only(writable):
    s, made = writable
    s.start()
    out = s.get_market_data("600875.SH", 0, "20250101", "20250630", True, "1d")
    assert out["bars"] == [] and made[0].prepared == [("600875.SH", "1d", "20250101", "20250630")]
    assert made[0].xtdata.calls == []


def test_one_failed_preparation_does_not_sink_the_batch(writable):
    s, made = writable
    s.start()
    made[0].prepare_fail = ("002236.SZ",)
    s.get_market_data_ex(stock_list=["600875.SH", "002236.SZ"], period="1d", count=5, download=True)
    assert len(made[0].prepared) == 2 and len(made[0].xtdata.calls) == 1
    made[0].prepare_fail = ("600875.SH",)
    with pytest.raises(RuntimeError, match="refused"):
        s.get_market_data("600875.SH", 0, "20250101", "20250630", True, "1d")
