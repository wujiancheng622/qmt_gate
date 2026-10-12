"""Temporary-ledger safety checks required before enabling shared order writes."""

from types import SimpleNamespace
import time

import pytest

from qmt_bridge.app.services.shared_account import OpeningHolding, SharedAccountLedger
from qmt_bridge.app.services.shared_execution import SharedOrderCoordinator, StrategyOrder


@pytest.fixture
def sale(tmp_path):
    ledger = SharedAccountLedger(tmp_path / "shared.sqlite3", "offline-test")
    ledger.initialize({"policy": 50_000_000, "etf_probe": 50_000_000}, 100_000_000,
                      (OpeningHolding("600036.SH", "policy", 1000, 1000),),
                      observed_at=time.time())
    ledger.set_trading(True)
    orders, trades, calls = [], [], []
    broker = SimpleNamespace(
        get_assets=lambda: SimpleNamespace(cash=1_000_000),
        get_positions=lambda: [{"account_id": "offline-test", "stock_code": "600036.SH",
                               "volume": 1000 - sum(t["traded_volume"] for t in trades),
                               "can_use_volume": 1000 - sum(t["traded_volume"] for t in trades),
                               "market_value": 41000}],
        query_orders=lambda *args: list(orders), query_trades=lambda: list(trades),
        submit_order=lambda request: calls.append(request) or 713,
        cancel_order=lambda order_id: 0,
    )
    coordinator = SharedOrderCoordinator(ledger, broker=broker, require_market_session=False)
    intent = coordinator.submit("policy", StrategyOrder("sale", "600036.SH", 100, 24, "41", "30"))["intent_id"]
    stamp = time.time()
    orders.append({"order_id": "713", "stock_code": "600036.SH", "side": "SELL",
                   "order_type": 24, "order_volume": 100, "traded_volume": 0,
                   "order_status": 50, "order_time": stamp,
                   "order_remark": calls[0].order_remark})
    return ledger, coordinator, intent, orders[0], trades, stamp


def test_zero_fill_terminal_cancel_releases_sellable_without_waiting_for_tax(sale):
    ledger, coordinator, intent, order, _, _ = sale
    coordinator.refresh("policy", intent)
    coordinator.cancel("policy", intent)
    assert ledger.view("policy")["positions"][0]["sellable"] == 900
    order["order_status"] = 54
    result = coordinator.refresh("policy", intent)
    assert result["state"] == "DONE"
    assert ledger.view("policy")["positions"][0]["sellable"] == 1000
    assert not ledger.has_pending_intents()


def test_partial_sell_terminal_cancel_releases_unsold_shares_and_keeps_cash_unsettled(sale):
    ledger, coordinator, intent, order, trades, stamp = sale
    order.update(order_status=53, traded_volume=40)
    trades.append({"order_id": "713", "traded_id": "fill-1", "stock_code": "600036.SH",
                   "side": "SELL", "order_type": 24, "traded_volume": 40,
                   "traded_price": 41, "traded_amount": 1640, "traded_time": stamp, "commission": 5,
                   "order_remark": order["order_remark"]})
    result = coordinator.refresh("policy", intent)
    assert result["reason"] == "STOCK_SELL_FEE_RESERVED"
    view = ledger.view("policy")
    assert view["accounting_cash"] == "501640"
    assert view["available_cash"] == "501610"
    assert view["reserved_sale_fees"] == "30"
    assert view["unsettled_sale_proceeds"] == "0"
    assert view["positions"][0]["quantity"] == 960
    assert view["positions"][0]["sellable"] == 960
