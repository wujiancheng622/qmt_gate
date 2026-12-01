from decimal import Decimal
"""Exercise the real shared dispatch path with a synthetic broker adapter."""

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from pathlib import Path
from threading import Event
from datetime import datetime
import tempfile
import time
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from qmt_bridge.app.services.shared_account import (
    AccountBlocked, AdmissionRejected, OpeningHolding, SharedAccountLedger,
)
from qmt_bridge.app.services.shared_execution import SharedOrderCoordinator, StrategyOrder


class FakeBroker:
    def __init__(self, *, raises=False, waits=None):
        self.calls = []
        self.raises = raises
        self.waits = waits
        self.orders = []
        self.trades = []
        self.cancels = []

    def get_assets(self):
        return SimpleNamespace(cash=9126098.2)

    def get_positions(self):
        shares = {"600036.SH": 1000}
        for trade in self.trades:
            code = trade["stock_code"]
            delta = trade["traded_volume"] * (1 if trade["side"] == "BUY" else -1)
            shares[code] = shares.get(code, 0) + delta
        return [{"account_id": "broker-mock", "stock_code": code, "volume": qty,
                 "can_use_volume": max(0, qty), "market_value": max(0, qty*4)}
                for code, qty in shares.items()]

    def get_instrument_detail(self, security):
        return {"IsTrading": True, "InstrumentStatus": 0, "VolumeMultiple": 1, "UpStopPrice": 4.828, "DownStopPrice": 0.01}

    def get_tick_data(self, security):
        return {"time": int(time.time() * 1000), "lastPrice": 4.385, "openInt": 13, "stockStatus": 3}

    def submit_order(self, request):
        self.calls.append(request)
        if self.waits is not None:
            self.waits.wait(timeout=2)
        if self.raises:
            raise TimeoutError("RPC uncertain; broker may execute later")
        return 713

    def query_orders(self, cancelable_only=False):
        return list(self.orders)

    def query_trades(self):
        return list(self.trades)

    def cancel_order(self, order_id):
        self.cancels.append(str(order_id))
        return 0


@pytest.fixture()
def make_coordinator():
    with tempfile.TemporaryDirectory() as folder:
        ledger = SharedAccountLedger(Path(folder) / "shared.sqlite", "broker-mock")
        ledger.initialize(
            {"policy": 50_000_000, "etf_probe": 50_000_000},
            912_609_820,
            (OpeningHolding("600036.SH", "policy", 1000, 1000),),
            observed_at=time.time(),
        )
        ledger.register_security("510300.SH", "ETF", "etf_probe")
        ledger.set_trading(True)

        def make(broker=None):
            b = broker or FakeBroker()
            # Offline tests are deliberately allowed to run on weekends.
            return ledger, b, SharedOrderCoordinator(ledger, broker=b,
                                                      require_market_session=False)

        yield make


def buy(req="a", price="4.00", shares=100):
    return StrategyOrder(req, "510300.SH", shares, 23, price, "5")


def test_one_order_ack_still_unknown_until_complete_broker_reconciliation(make_coordinator):
    ledger, broker, sender = make_coordinator()
    status = sender.submit("etf_probe", buy())
    assert status["status"] == "UNKNOWN"
    assert status["provisional_order_id"] == "713"
    assert len(broker.calls) == 1
    assert broker.calls[0].direction.value == 23
    assert broker.calls[0].strategy_id == "etf_probe"
    assert ledger.intent_view(status["intent_id"])["provisional_ack"] == "713"
    with pytest.raises(AccountBlocked):
        ledger.settle(status["intent_id"], 0)


def test_repeated_identical_request_never_reaches_broker_twice(make_coordinator):
    ledger, broker, sender = make_coordinator()
    first = sender.submit("etf_probe", buy())
    second = sender.submit("etf_probe", buy())
    assert second["intent_id"] == first["intent_id"]
    assert second["sent_again"] is False
    assert len(broker.calls) == 1


def test_different_request_for_same_security_is_blocked_while_unknown(make_coordinator):
    ledger, broker, sender = make_coordinator()
    sender.submit("etf_probe", buy("first"))
    with pytest.raises(AccountBlocked):
        sender.submit("etf_probe", buy("second"))
    assert len(broker.calls) == 1


def test_different_security_and_strategy_can_trade_without_double_spend(make_coordinator):
    ledger, broker, sender = make_coordinator()
    ledger.register_security("510500.SH", "ETF", "etf_probe")
    first = sender.submit("etf_probe", buy("one"))
    second = sender.submit("etf_probe", StrategyOrder(
        "two", "510500.SH", 100, 23, "4.00", "5"))
    third = sender.submit("policy", StrategyOrder(
        "three", "600036.SH", 100, 24, "40.00", "5"))
    assert len({first["intent_id"], second["intent_id"], third["intent_id"]}) == 3
    assert len(broker.calls) == 3
    assert ledger.view("etf_probe")["reserved_cash"] == "810"
    assert ledger.view("policy")["reserved_cash"] == "0"


def test_exception_or_transport_timeout_does_not_release_reservation(make_coordinator):
    ledger, broker, sender = make_coordinator(FakeBroker(raises=True))
    result = sender.submit("etf_probe", buy())
    assert result["status"] == "UNKNOWN"
    assert ledger.view("etf_probe")["reserved_cash"] == "405"
    assert sender.submit("etf_probe", buy())["sent_again"] is False
    assert len(broker.calls) == 1


def test_http_wait_timeout_thread_continues_but_cannot_duplicate(make_coordinator):
    unblock = Event()
    ledger, broker, sender = make_coordinator(FakeBroker(waits=unblock))
    with ThreadPoolExecutor(max_workers=2) as pool:
        slow = pool.submit(sender.submit, "etf_probe", buy())
        with pytest.raises(FutureTimeout):
            slow.result(timeout=0.08)
        # The first submission may still be executing on the broker side.
        next_response = sender.submit("etf_probe", buy())
        assert next_response["sent_again"] is False
        unblock.set()
        slow.result(timeout=2)
    assert len(broker.calls) == 1


def test_market_buy_admitted_only_with_broker_max_exposure(make_coordinator):
    ledger, broker, sender = make_coordinator()
    result = sender.submit("etf_probe", buy(price="0"))
    assert result["status"] == "UNKNOWN"
    assert broker.calls[0].price == 0.0
    assert ledger.view("etf_probe")["reserved_cash"] == "488"


@pytest.mark.parametrize("offset_seconds", (-121, 20))
def test_peer_price_rejects_stale_or_future_exchange_tick(make_coordinator, offset_seconds):
    class BadTimestamp(FakeBroker):
        def get_tick_data(self, security):
            return {"time": int((time.time() + offset_seconds) * 1000),
                    "lastPrice": 4.385, "openInt": 13, "stockStatus": 3}

    ledger, broker, sender = make_coordinator(BadTimestamp())
    with pytest.raises(AccountBlocked, match="stale tick"):
        sender.submit("etf_probe", buy(price="0"))
    assert not broker.calls
    assert ledger.view("etf_probe")["reserved_cash"] == "0"


def test_quote_arriving_after_initial_session_clock_is_valid(make_coordinator):
    class LaterTick(FakeBroker):
        def get_tick_data(self, security):
            time.sleep(.03)
            return {"time": int(time.time() * 1000), "lastPrice": 4.385, "openInt": 13, "stockStatus": 3}

    ledger, broker, sender = make_coordinator(LaterTick())
    result = sender.submit("etf_probe", buy(price="0"))
    assert result["status"] == "UNKNOWN"
    assert len(broker.calls) == 1


def test_broker_response_is_not_permissions_for_cross_owned_stock(make_coordinator):
    ledger, broker, sender = make_coordinator()
    bad = StrategyOrder("q", "600036.SH", 100, 24, "40.00", "5")
    with pytest.raises(AccountBlocked):
        sender.submit("etf_probe", bad)
    assert not broker.calls


def test_cannot_submit_more_than_50_wan_with_much_more_physical_cash(make_coordinator):
    ledger, broker, sender = make_coordinator()
    with pytest.raises(AccountBlocked):
        sender.submit("etf_probe", buy(shares=200000))
    assert not broker.calls


def test_transport_broker_cash_query_failure_never_reserves_or_submits(make_coordinator):
    class BrokenBroker(FakeBroker):
        def get_assets(self):
            raise TimeoutError("asset query down")
    ledger, broker, sender = make_coordinator(BrokenBroker())
    from qmt_bridge.app.services.shared_account import AdmissionRejected
    with pytest.raises(AdmissionRejected) as rejected:
        sender.submit("etf_probe", buy())
    assert ledger.view("etf_probe")["reserved_cash"] == "0"
    assert ledger.intent_view(rejected.value.intent_id)["local_rejection"]
    assert not broker.calls


def test_broker_asset_observation_does_not_rebase_after_unknown(make_coordinator):
    ledger, broker, sender = make_coordinator()
    sender.submit("etf_probe", buy())
    with pytest.raises(AccountBlocked):
        ledger.broker_observation(912_609_820, observed_at=time.time()+1, reconciled=True)


def test_broker_identity_missing_refuses_before_order_submission(make_coordinator):
    class UnidentifiedBroker(FakeBroker):
        def get_positions(self):
            return [{"stock_code":"600036.SH","volume":1000,"can_use_volume":1000}]
    ledger, broker, sender = make_coordinator(UnidentifiedBroker())
    with pytest.raises(AccountBlocked, match="identity"):
        sender.submit("etf_probe", buy())
    assert not broker.calls


def test_external_working_order_keeps_cash_observation_conservative_but_does_not_block(make_coordinator):
    ledger, broker, sender = make_coordinator()
    ledger.broker_observation(100_000, observed_at=time.time())     # headroom lowered to 1,000 yuan
    time.sleep(.015)
    broker.orders = [{"order_id":"outside-1", "order_status":50,
                      "order_remark":"manual-direct"}]
    assert sender.submit("etf_probe", buy())["status"] == "UNKNOWN"
    assert len(broker.calls) == 1
    with ledger._transaction() as db:                                # not rebased to the broker's 9.1 million
        assert db.execute("SELECT headroom FROM control").fetchone()[0] <= 100_000


@pytest.mark.parametrize("book", [None, [{"order_id": "outside-1"}], ["not a row"]])
def test_unreadable_or_malformed_order_book_still_refuses_at_an_idle_boundary(make_coordinator, book):
    ledger, broker, sender = make_coordinator()
    broker.query_orders = lambda cancelable_only=False: book
    with pytest.raises(AccountBlocked, match="order book"):
        sender.submit("etf_probe", buy())
    assert not broker.calls


def test_idle_broker_can_rebase_only_after_reconciliation(make_coordinator):
    ledger, broker, sender = make_coordinator()
    ledger.broker_observation(100, observed_at=time.time())
    time.sleep(.015)
    # Fresh broker still has abundant unused cash, no local or external orders.
    result = sender.submit("etf_probe", buy())
    assert result["status"] == "UNKNOWN"
    assert len(broker.calls) == 1


def test_unsafe_broker_reply_stays_unknown(make_coordinator):
    class NoIdBroker(FakeBroker):
        def submit_order(self, order):
            self.calls.append(order)
            return -1
    ledger, broker, sender = make_coordinator(NoIdBroker())
    x = sender.submit("etf_probe", buy())
    assert x["status"] == "UNKNOWN"
    assert "provisional_order_id" not in x
    assert ledger.view("etf_probe")["reserved_cash"] == "405"


def _broker_order(broker, *, volume=100, filled=0, status=50, side="BUY", security="510300.SH"):
    stamp = int(time.time())
    row = {
        "order_id": "713", "stock_code": security,
        "order_remark": broker.calls[0].order_remark,
        "side": side, "order_type": 23 if side == "BUY" else 24,
        "order_volume": volume, "traded_volume": filled,
        "order_status": status, "order_time": stamp,
    }
    broker.orders = [row]
    return row


def _broker_trade(broker, *, quantity=100, price=4, side="BUY", fee=5,
                  trade_id="deal1", security="510300.SH"):
    trade = {
        "order_id": "713", "stock_code": security,
        "side": side, "order_type": 23 if side == "BUY" else 24,
        "order_remark": broker.calls[0].order_remark,
        "traded_volume": quantity, "traded_price": price,
        "traded_amount": quantity * price,
        "commission": fee, "traded_id": trade_id,
        "traded_time": int(time.time()),
    }
    broker.trades.append(trade)
    return trade


def test_refresh_full_fill_books_provisional_broker_fee_without_finalizing(make_coordinator):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit("etf_probe", buy())["intent_id"]
    _broker_order(broker, status=56, filled=100)
    _broker_trade(broker)
    result = sender.refresh("etf_probe", intent)
    assert result["state"] == "DONE"
    assert result["reconciled"] is False
    assert result['fees_confirmed'] is False
    view = ledger.view("etf_probe")
    assert view["accounting_cash"] == "499595"
    assert view["reserved_cash"] == "0"
    assert view["positions"][0]["quantity"] == 100
    # State is stable and accounting must not apply a completed fill twice.
    assert ledger.intent_view(intent)["filled"] == 100


def test_native_qmt_subcent_commissions_are_aggregated_before_rounding(make_coordinator):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit("etf_probe", buy())["intent_id"]
    _broker_order(broker, status=56, filled=100)
    _broker_trade(broker, quantity=40, price=4,
                  fee=2.28018, trade_id="native-deal-A")
    _broker_trade(broker, quantity=60, price=4,
                  fee=1.14030, trade_id="native-deal-B")
    assert sender.refresh("etf_probe", intent)["state"] == "DONE"
    # QMT native sum 2.28018 + 1.14030 = 3.42048, posted as 3.42.
    # Rounding each fill upward would incorrectly post 3.44.
    assert ledger.view("etf_probe")["accounting_cash"] == "499596.58"


def test_refresh_ignores_a_standin_row_whose_id_is_the_remark_until_the_real_order_appears(make_coordinator):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit("etf_probe", buy())["intent_id"]
    row = _broker_order(broker, status=50)
    real_id = row["order_id"]
    row["order_id"] = row["order_remark"]
    pending = sender.refresh("etf_probe", intent)
    assert pending["reason"] == "NO_AUTHORITATIVE_ORDER" and not pending["children"]
    row["order_id"] = real_id
    row["order_status"], row["traded_volume"] = 56, 100
    _broker_trade(broker, quantity=100, fee=5)
    final = sender.refresh("etf_probe", intent)
    assert [c["broker_order_id"] for c in final["children"]] == [real_id]


def test_refresh_partial_working_does_not_release_reserve(make_coordinator):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit("etf_probe", buy())["intent_id"]
    order = _broker_order(broker, status=55, filled=40)
    _broker_trade(broker, quantity=40, fee=2.5)
    partial = sender.refresh("etf_probe", intent)
    assert partial["reason"] == "BROKER_ORDER_STILL_WORKING"
    assert ledger.view("etf_probe")["reserved_cash"] == "245"
    _broker_trade(broker, quantity=60, fee=2.5, trade_id="deal2")
    order["order_status"] = 56
    order["traded_volume"] = 100
    final = sender.refresh("etf_probe", intent)
    assert final["state"] == "DONE"
    assert ledger.view("etf_probe")["accounting_cash"] == "499595"


def test_refresh_order_terminal_but_trade_missing_does_not_settle(make_coordinator):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit("etf_probe", buy())["intent_id"]
    _broker_order(broker, status=56, filled=100)
    result = sender.refresh("etf_probe", intent)
    assert result["reason"] == "FRESH_ORDER_TRADE_MISMATCH"
    assert ledger.view("etf_probe")["reserved_cash"] == "405"


def test_refresh_missing_commission_keeps_order_and_money_reserved(make_coordinator):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit("etf_probe", buy())["intent_id"]
    _broker_order(broker, status=56, filled=100)
    trade = _broker_trade(broker)
    trade["commission"] = None
    result = sender.refresh("etf_probe", intent)
    assert result["reason"] == "BROKER_FEE_UNKNOWN"
    assert ledger.intent_view(intent)["state"] == "ACTIVE"


def test_cancel_is_strategy_owned_and_not_a_settlement(make_coordinator):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit("etf_probe", buy())["intent_id"]
    _broker_order(broker)
    sender.refresh("etf_probe", intent)
    with pytest.raises(AccountBlocked):
        sender.cancel("policy", intent)
    request = sender.cancel("etf_probe", intent)
    assert request["confirmed"] is False
    assert broker.cancels == ["713"]
    assert ledger.view("etf_probe")["reserved_cash"] == "405"
    with pytest.raises(AccountBlocked):
        sender.cancel("etf_probe", intent)
    broker.orders[0]["order_status"] = 54
    result = sender.refresh("etf_probe", intent)
    assert result["state"] == "DONE"
    assert ledger.view("etf_probe")["reserved_cash"] == "0"


def test_other_instrument_with_own_remark_causes_identity_conflict(make_coordinator):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit("etf_probe", buy())["intent_id"]
    _broker_order(broker, security="600036.SH")
    with pytest.raises(AccountBlocked):
        sender.refresh("etf_probe", intent)
    assert ledger.view("etf_probe")["reserved_cash"] == "405"


def test_fee_budget_shortfall_retains_reservation(make_coordinator):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit("etf_probe", buy())["intent_id"]
    _broker_order(broker, status=56, filled=100)
    _broker_trade(broker, fee=10)
    with pytest.raises(AccountBlocked):
        sender.refresh("etf_probe", intent)
    assert ledger.view("etf_probe")["reserved_cash"] == "5"


def test_broker_query_failure_cannot_release_reserve(make_coordinator):
    class BrokenQuery(FakeBroker):
        fail_query = False

        def query_orders(self, cancelable_only=False):
            if self.fail_query:
                raise TimeoutError("broker query unavailable")
            return super().query_orders(cancelable_only)
    ledger, broker, sender = make_coordinator(BrokenQuery())
    intent = sender.submit("etf_probe", buy())["intent_id"]
    broker.fail_query = True
    with pytest.raises(TimeoutError):
        sender.refresh("etf_probe", intent)
    assert ledger.intent_view(intent)["state"] == "UNKNOWN"


def test_policy_sell_proceeds_are_owned_but_not_spendable_before_fee_tax_close(make_coordinator):
    ledger, broker, sender = make_coordinator()
    result = sender.submit("policy", StrategyOrder(
        "policy-sell-1", "600036.SH", 100, 24, "41.00", "30",
        order_remark="POLICY:SELL:600036.SH|tid=policy-sell-1",
    ))
    intent = result["intent_id"]
    _broker_order(broker, side="SELL", security="600036.SH",
                  status=56, filled=100)
    _broker_trade(broker, price=41, side="SELL", security="600036.SH",
                  quantity=100, fee=5)
    progress = sender.refresh("policy", intent)
    assert progress["reason"] == "STOCK_SELL_FEE_RESERVED"
    account = ledger.view("policy")
    assert account["accounting_cash"] == "504100"
    assert account["unsettled_sale_proceeds"] == "0"
    assert account["reserved_sale_fees"] == "30"
    assert account["available_cash"] == "504070"
    assert account["positions"][0]["quantity"] == 900
    ledger.register_security("601888.SH", "STOCK", "policy")
    with pytest.raises(AccountBlocked):
        ledger.reserve("policy", "must-not-use-fee-budget", "601888.SH", "BUY",
                       1000, 50400, 8000, intent_id="must-not-use-fee-budget",
                       trade_day=ledger.intent_view(intent)["trade_day"])


def test_policy_sell_terminal_zero_fills_cancel_releases_shares_without_tax(make_coordinator):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit("policy", StrategyOrder(
        "no-sale-cancel", "600036.SH", 100, 24, "41.00", "30",
        order_remark="POLICY:SELL:600036.SH|tid=no-sale-cancel",
    ))["intent_id"]
    order = _broker_order(broker, side="SELL", security="600036.SH",
                          status=50, filled=0)
    assert sender.refresh("policy", intent)["reason"] == "BROKER_ORDER_STILL_WORKING"
    assert ledger.view("policy")["positions"][0]["sellable"] == 900
    assert sender.cancel("policy", intent)["confirmed"] is False
    assert ledger.view("policy")["positions"][0]["sellable"] == 900
    order["order_status"] = 54  # authentic terminal cancellation, zero executed
    result = sender.refresh("policy", intent)
    assert result["state"] == "DONE"
    assert result["reconciled"] is True
    view = ledger.view("policy")
    assert view["accounting_cash"] == "500000"
    assert view["unsettled_sale_proceeds"] == "0"
    assert view["positions"][0]["quantity"] == 1000
    assert view["positions"][0]["sellable"] == 1000
    assert ledger.has_pending_intents() is False
    assert sender.refresh("policy", intent)["reason"] == "ALREADY_SETTLED"


def test_policy_partially_filled_then_cancelled_still_requires_full_stock_sell_fee(make_coordinator):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit("policy", StrategyOrder(
        "partial-sale-cancel", "600036.SH", 100, 24, "41.00", "30",
        order_remark="POLICY:SELL:600036.SH|tid=partial-sale-cancel",
    ))["intent_id"]
    _broker_order(broker, side="SELL", security="600036.SH",
                  status=53, filled=40)
    _broker_trade(broker, price=41, side="SELL", security="600036.SH",
                  quantity=40, fee=5, trade_id="partial-sale")
    current = sender.refresh("policy", intent)
    assert current["reason"] == "STOCK_SELL_FEE_RESERVED"
    assert current["state"] != "DONE"
    view = ledger.view("policy")
    assert view["accounting_cash"] == "501640"
    assert view["unsettled_sale_proceeds"] == "0"
    assert view["reserved_sale_fees"] == "30"
    assert view["available_cash"] == "501610"
    assert view["positions"][0]["quantity"] == 960
    # Confirmed finality releases proceeds after a separate full fee budget.
    # That budget remains until actual full sell fee evidence arrives.
    assert view["positions"][0]["sellable"] == 960
    assert ledger.has_pending_intents() is True


def test_market_peer_order_preserves_price_zero_with_verified_price_cap(make_coordinator):
    ledger, broker, sender = make_coordinator()
    order = StrategyOrder("peer", "510300.SH", 100, 23, "0", "5", send_price="0")
    result = sender.submit("etf_probe", order)
    assert result["status"] == "UNKNOWN"
    assert broker.calls[0].price == 0.0
    # 4.828 upper price is rounded *up* to 4.83 for the reservation,
    # without silently changing the QMT peer-price order.
    assert ledger.view("etf_probe")["reserved_cash"] == "488"


def test_peer_price_refuses_stale_tick_or_absent_exchange_cap(make_coordinator):
    class StaleBroker(FakeBroker):
        def get_tick_data(self, security):
            return {"time": (time.time()-600)*1000, "lastPrice": 4.385}
    ledger, broker, sender = make_coordinator(StaleBroker())
    with pytest.raises(AccountBlocked):
        sender.submit("etf_probe", StrategyOrder("stale", "510300.SH", 100, 23, "0", "5"))
    assert not broker.calls

    class NoBand(FakeBroker):
        def get_instrument_detail(self, security):
            return {"IsTrading": True, "UpStopPrice": 0.0}
    ledger, broker, sender = make_coordinator(NoBand())
    with pytest.raises(AccountBlocked):
        sender.submit("etf_probe", StrategyOrder("no-band", "510300.SH", 100, 23, "0", "5"))
    assert not broker.calls


def test_etf_three_decimal_limit_price_is_not_modified(make_coordinator):
    ledger, broker, sender = make_coordinator()
    result = sender.submit("etf_probe", buy("mils", price="4.385"))
    assert result["status"] == "UNKNOWN"
    assert broker.calls[0].price == 4.385
    assert ledger.view("etf_probe")["reserved_cash"] == "444"


def test_concurrent_local_change_during_cash_observation_is_retried(make_coordinator):
    calls = {"n": 0}

    class RacingBroker(FakeBroker):
        def get_assets(self):
            calls["n"] += 1
            if calls["n"] == 1:
                # Another strategy's order lands while this one observes cash.
                ledger.reserve("policy", "other-order", "600036.SH", "BUY", 100, 4400, 500,
                               intent_id="other", trade_day=datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d"),
                               order_remark="POLICY:BUY:600036.SH|tid=other", submission={})
            return super().get_assets()
    ledger, broker, sender = make_coordinator(RacingBroker())
    sender.submit("etf_probe", buy())
    assert calls["n"] >= 2 and len(broker.calls) == 1


def test_concurrent_local_change_during_position_observation_is_retried(make_coordinator):
    calls = {"n": 0}

    class RacingBroker(FakeBroker):
        def get_positions(self):
            calls["n"] += 1
            if calls["n"] == 1:
                ledger.reserve("policy", "other-order", "600036.SH", "BUY", 100, 4400, 500,
                               intent_id="other", trade_day=datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d"),
                               order_remark="POLICY:BUY:600036.SH|tid=other", submission={})
            return super().get_positions()
    ledger, broker, sender = make_coordinator(RacingBroker())
    sender.submit("etf_probe", buy())
    assert calls["n"] >= 2 and len(broker.calls) == 1


def test_operator_can_close_an_unsent_unknown_order_and_release_its_reserve(make_coordinator):
    ledger, broker, sender = make_coordinator(FakeBroker(raises=True))
    reply = sender.submit("etf_probe", buy())
    assert reply["status"] == "UNKNOWN"
    held = ledger.view("etf_probe")["reserved_cash"]
    assert held != "0"
    with pytest.raises(ValueError):
        ledger.resolve_unsent(reply["intent_id"], "short")
    out = ledger.resolve_unsent(reply["intent_id"], "broker order list and positions show it never arrived (test)")
    assert out["state"] == "DONE" and out["released_cents"] > 0
    view = ledger.intent_view(reply["intent_id"])
    assert view["state"] == "DONE" and view["local_rejection"].startswith("operator closed unsent order")
    assert ledger.view("etf_probe")["reserved_cash"] == "0"
    with pytest.raises(AccountBlocked):
        ledger.resolve_unsent(reply["intent_id"], "second attempt should be refused, already done")


def test_add_strategy_allocates_from_unallocated_broker_cash_and_is_audited(make_coordinator):
    ledger, broker, sender = make_coordinator()
    assert ledger.add_strategy("sim_grid", "STOCK", 5_000_000, "offline test") is True
    assert ledger.add_strategy("sim_grid", "STOCK", 5_000_000, "offline test") is False
    assert ledger.view("sim_grid")["position_mode"] == "shared"
    assert ledger.register_shared_security("601288.SH", 0, "offline test")
    assert ledger.view("sim_grid")["available_cash"] == "50000"
    assert not ledger.add_strategy("etf_probe", "ETF", 1, "replay existing strategy")
    assert ledger.view("etf_probe")["position_mode"] == "exclusive"
    with pytest.raises(AccountBlocked, match="another position mode"):
        ledger.add_strategy("sim_grid", "STOCK", 1, "explicit mode conflict", position_mode="exclusive")
    with pytest.raises(AccountBlocked):
        ledger.add_strategy("sim_grid", "ETF", 1, "wrong asset class")
    with pytest.raises(AccountBlocked):
        ledger.add_strategy("huge", "STOCK", 10 ** 15, "more than the broker has")
    with pytest.raises(ValueError):
        ledger.add_strategy("x", "STOCK", 100, "")


def test_duplicate_order_remark_is_a_clear_refusal_not_a_server_error(make_coordinator):
    from qmt_bridge.app.services.shared_account import AdmissionRejected
    ledger, broker, sender = make_coordinator()
    from dataclasses import replace
    first = replace(buy("r-one"), order_remark="SAME:REMARK")
    ledger.register_security("510500.SH", "ETF", "etf_probe")
    second = replace(buy("r-two"), stock_code="510500.SH", order_remark="SAME:REMARK")
    sender.submit("etf_probe", first)
    with pytest.raises(AdmissionRejected) as rejected:
        sender.submit("etf_probe", second)
    assert "already used today" in str(rejected.value)
    assert ledger.view("etf_probe")["reserved_cash"] != "0"  # first order's reserve unaffected
    assert len(broker.calls) == 1


def test_account_snapshot_rereads_after_a_concurrent_change_but_not_an_unreconciled_fill(make_coordinator, monkeypatch):
    ledger, broker, sender = make_coordinator()
    real = sender._account_snapshot_once
    calls = []

    def flaky(strategy):
        calls.append(1)
        if len(calls) < 3:
            raise AccountBlocked("local account changed during broker position observation; retry query")
        return real(strategy)

    monkeypatch.setattr(sender, "_account_snapshot_once", flaky)
    monkeypatch.setattr("qmt_bridge.app.services.shared_execution.time.sleep", lambda s: None)
    assert sender.account_snapshot("etf_probe")["valuation_source"] == "BROKER_POSITIONS_CURRENT" and len(calls) == 3

    calls.clear()
    monkeypatch.setattr(sender, "_account_snapshot_once",
                        lambda s: calls.append(1) or (_ for _ in ()).throw(AccountBlocked("pending snapshot quantity requires execution reconciliation before valuation")))
    with pytest.raises(AccountBlocked):
        sender.account_snapshot("etf_probe")
    assert len(calls) == 3                                 # re-read, then refused

    calls.clear()
    monkeypatch.setattr(sender, "_account_snapshot_once",
                        lambda s: calls.append(1) or (_ for _ in ()).throw(AccountBlocked("broker position account identity mismatch")))
    with pytest.raises(AccountBlocked):
        sender.account_snapshot("etf_probe")
    assert len(calls) == 1                                 # a real inconsistency is not retried


def _settled_buy(ledger, strategy, security, request, qty=100, price_cents=400, fee=500):
    day = time.strftime("%Y%m%d")
    intent = ledger.reserve(strategy, request, security, "BUY", qty, price_cents, 500, intent_id=request, trade_day=day)
    assert ledger.claim_dispatch(intent)
    ledger.bind_child(intent, day, "SH", "o-" + request, qty)
    ledger.fill(day, "SH", "o-" + request, "t-" + request, qty, qty * price_cents, fee / 100)
    ledger.observe_child(day, "SH", "o-" + request, 56, qty)
    ledger.mark_send_complete(intent, full_child_set_verified=True)
    ledger.settle(intent, fee)
    return intent


def test_void_lost_orders_restores_cash_and_shares_and_unblocks_only_when_it_matches_the_broker(make_coordinator):
    ledger, broker, sender = make_coordinator()
    cash0 = Decimal(ledger.view("etf_probe")["accounting_cash"])
    lost = _settled_buy(ledger, "etf_probe", "510300.SH", "lost-1")
    _settled_buy(ledger, "etf_probe", "510300.SH", "kept-1")
    spent = Decimal(2 * (100 * 400 + 500)) / 100
    assert Decimal(ledger.view("etf_probe")["accounting_cash"]) == cash0 - spent
    ledger.set_blocked("510300.SH")
    holdings = [{"stock_code": "600036.SH", "volume": 1000}]            # policy's opening holding
    surviving = holdings + [{"stock_code": "510300.SH", "volume": 100}]
    with pytest.raises(ValueError):
        ledger.void_lost_orders([lost], "too short", surviving)
    # The broker shows no 510300 at all but only one order is voided: 100 != 0, so nothing changes.
    with pytest.raises(AccountBlocked):
        ledger.void_lost_orders([lost], "counter restored an earlier state on 2026-10-21", holdings)
    assert ledger.view("etf_probe")["positions"][0]["quantity"] == 200
    # The broker holds exactly the surviving 100: the void goes through and the ledger unblocks.
    result = ledger.void_lost_orders([lost], "counter restored an earlier state on 2026-10-21", surviving)
    assert result["voided"][0]["cash_delta_cents"] == 100 * 400 + 500
    view = ledger.view("etf_probe")
    assert view["positions"][0]["quantity"] == 100
    assert Decimal(view["accounting_cash"]) == cash0 - spent / 2
    with pytest.raises(AccountBlocked):                                  # one order cannot be voided twice
        ledger.void_lost_orders([lost], "counter restored an earlier state on 2026-10-21", surviving)
    ledger.reconcile_positions([{"stock_code": "600036.SH", "volume": 1000, "can_use_volume": 1000},
                                {"stock_code": "510300.SH", "volume": 100, "can_use_volume": 0}])


class HoldingBroker(FakeBroker):
    """A broker that also holds what `held` says, as hand-bought shares would appear."""

    def __init__(self, held):
        super().__init__()
        self.held = held

    def get_positions(self):
        return super().get_positions() + [{"account_id": "broker-mock", "stock_code": code, "volume": qty,
                                           "can_use_volume": qty, "market_value": qty * 4}
                                          for code, qty in self.held.items()]


def _owner(ledger, security):
    with ledger._transaction() as db:
        row = db.execute("SELECT owner FROM instruments WHERE security=?", (security,)).fetchone()
    return row[0] if row else None


def _finish_unfilled(ledger, status):
    intent = status["intent_id"]
    ledger.bind_child(intent, time.strftime("%Y%m%d"), "SZ", "9", 100)
    ledger.observe_child(time.strftime("%Y%m%d"), "SZ", "9", 54, 0)
    ledger.mark_send_complete(intent, full_child_set_verified=True)
    ledger.settle(intent, 0)


def test_adopt_holding_hands_hand_bought_shares_to_a_strategy_without_cash(make_coordinator):
    ledger, _, sender = make_coordinator(HoldingBroker({"159915.SZ": 20000, "000001.SZ": 500, "513300.SH": 300}))
    cash = ledger.view("policy")["accounting_cash"]
    with ledger._transaction() as db:
        SharedAccountLedger._put_exclusive(db, "159915.SZ", "ETF", "UNASSIGNED", 19000, 0)  # stale after hand trades
        SharedAccountLedger._put_exclusive(db, "513300.SH", "ETF", "UNASSIGNED", 300, 300)
        db.execute("UPDATE instruments SET blocked=1 WHERE security=?", ("513300.SH",))
    with pytest.raises(AccountBlocked, match="differ"):
        sender.adopt_holding("policy", "159915.SZ", 19000)
    with pytest.raises(AccountBlocked):
        sender.adopt_holding("policy", "513300.SH", 300)
    with pytest.raises(AccountBlocked):
        sender.adopt_holding("etf_probe", "600036.SH", 1000)
    with pytest.raises(AccountBlocked):
        sender.adopt_holding("etf_probe", "000001.SZ", 500)                  # an ETF strategy cannot hold a stock
    assert sender.adopt_holding("policy", "159915.SZ", 20000) is True
    assert sender.adopt_holding("policy", "159915.SZ", 20000) is False
    assert sender.adopt_holding("policy", "000001.SZ", 500) is True          # no ledger row before
    view = ledger.view("policy")
    assert view["accounting_cash"] == cash
    held = {p["security"]: p["quantity"] for p in view["positions"]}
    assert held["159915.SZ"] == 20000 and held["000001.SZ"] == 500
    sender._check_broker_identity_and_positions()                            # the next reconcile does not lock


def test_first_buy_claims_a_new_security_and_a_refused_buy_leaves_no_trace(make_coordinator):
    ledger, broker, sender = make_coordinator()
    sender.submit("policy", StrategyOrder("new", "000001.SZ", 100, 23, "4.00", "5"))
    assert _owner(ledger, "000001.SZ") == "policy"
    with pytest.raises(AdmissionRejected, match="belongs to another"):       # an ETF strategy cannot claim a stock
        sender.submit("etf_probe", StrategyOrder("stock", "000002.SZ", 100, 23, "4.00", "5"))
    assert _owner(ledger, "000002.SZ") is None
    with pytest.raises(AdmissionRejected, match="belongs to another"):       # not a stock, a fund or a convertible bond
        sender.submit("policy", StrategyOrder("bshare", "900901.SH", 100, 23, "4.00", "5"))
    assert _owner(ledger, "900901.SH") is None
    sender.submit("policy", StrategyOrder("bond", "113001.SH", 100, 23, "100.00", "5"))   # a convertible bond is claimable
    assert _owner(ledger, "113001.SH") == "policy"
    with pytest.raises(AdmissionRejected, match="cash"):                     # the claim rolls back with the reservation
        sender.submit("policy", StrategyOrder("big", "000003.SZ", 900000, 23, "4.00", "5"))
    assert _owner(ledger, "000003.SZ") is None


def test_a_held_security_refuses_the_other_strategy_until_sold_out(make_coordinator):
    ledger, broker, sender = make_coordinator()
    ledger.add_strategy("etf_r5", "ETF", 10_000_000, "test", position_mode="exclusive")
    first = sender.submit("etf_probe", buy("first"))
    with pytest.raises(AdmissionRejected, match="belongs to another"):       # in flight, not yet filled
        sender.submit("etf_r5", buy("r5-1"))
    assert len(broker.calls) == 1
    _finish_unfilled(ledger, first)                                          # nothing filled: released at once
    second = sender.submit("etf_r5", buy("r5-2"))
    assert _owner(ledger, "510300.SH") == "etf_r5"
    assert second["intent_id"] and len(broker.calls) == 2


def test_shares_the_ledger_does_not_know_block_a_claim(make_coordinator):
    ledger, broker, sender = make_coordinator(HoldingBroker({"000001.SZ": 500, "513300.SH": 300}))
    with ledger._transaction() as db:
        SharedAccountLedger._put_exclusive(db, "513300.SH", "ETF", "UNASSIGNED", 300, 300)
    for code in ("000001.SZ", "513300.SH"):
        with pytest.raises(AdmissionRejected, match="belongs to another"):
            sender.submit("policy", StrategyOrder("hand-" + code, code, 100, 23, "4.00", "5"))
    assert broker.calls == [] and _owner(ledger, "000001.SZ") is None


def test_claim_waits_for_bonus_shares_due_to_the_seller(make_coordinator):
    ledger, broker, sender = make_coordinator()
    with ledger._transaction() as db:
        db.execute("INSERT INTO corporate_actions(event_id,security,ex_date,record_date,owner,entitled_qty,cash_per_share,"
                   "bonus_per_share,gift_per_share,cash_cents,cash_state,shares_expected,state,source,evidence,created_at,"
                   "updated_at) VALUES('e','510300.SH','20261101','20261031','etf_probe',100,'0','1','0',0,'NONE','100',"
                   "'OPEN','QMT_FACTOR','x',1,1)")
    ledger.add_strategy("etf_r5", "ETF", 10_000_000, "test", position_mode="exclusive")
    with pytest.raises(AdmissionRejected, match="belongs to another"):
        sender.submit("etf_r5", buy("r5"))


def test_reassign_security_moves_only_an_empty_idle_security_within_its_asset_class(make_coordinator):
    ledger, broker, sender = make_coordinator()
    ledger.add_strategy("etf_r5", "ETF", 1_000_000, "step 3", position_mode="exclusive")
    ledger.register_security("510500.SH", "ETF", "etf_probe")
    ledger.register_security("000001.SZ", "STOCK", "policy")
    with pytest.raises(AccountBlocked):
        ledger.reassign_security("000001.SZ", "etf_r5", "an ETF strategy cannot own a stock")
    assert ledger.reassign_security("510500.SH", "etf_r5", "test leftover to R5") is True
    assert ledger.reassign_security("510500.SH", "etf_r5", "test leftover to R5") is False
    assert [p["security"] for p in ledger.view("etf_r5")["positions"]] == ["510500.SH"]
    _settled_buy(ledger, "etf_probe", "510300.SH", "held-1")                 # shares held: refused
    with pytest.raises(AccountBlocked):
        ledger.reassign_security("510300.SH", "etf_r5", "still held")
    day = time.strftime("%Y%m%d")
    ledger.register_security("512880.SH", "ETF", "etf_probe")
    ledger.reserve("etf_probe", "w-1", "512880.SH", "BUY", 100, 100, 500, intent_id="w-1", trade_day=day)
    with pytest.raises(AccountBlocked):                                      # an order in flight: refused
        ledger.reassign_security("512880.SH", "etf_r5", "in flight")


def test_expire_past_day_order_closes_a_stale_unfilled_buy_and_releases_its_reserve(make_coordinator):
    ledger, broker, sender = make_coordinator()
    cash0 = Decimal(ledger.view("etf_probe")["available_cash"])
    intent = ledger.reserve("etf_probe", "old-1", "510300.SH", "BUY", 100, 400, 500, intent_id="old-1", trade_day="20261015")
    assert ledger.claim_dispatch(intent)
    ledger.bind_child(intent, "20261015", "SH", "4482", 100)
    ledger.observe_child("20261015", "SH", "4482", 50, 0)
    ledger.mark_send_complete(intent, full_child_set_verified=True)
    assert Decimal(ledger.view("etf_probe")["available_cash"]) < cash0
    why = "placed after the close on 2026-10-15; day orders expire; broker position unchanged since"
    held = [{"stock_code": "600036.SH", "volume": 1000}]
    with pytest.raises(ValueError):
        ledger.expire_past_day_order(intent, "short", held, "20261022")
    with pytest.raises(AccountBlocked):                                          # still today's order
        ledger.expire_past_day_order(intent, why, held, "20261015")
    with pytest.raises(AccountBlocked):                                          # broker shows the shares: it may have traded
        ledger.expire_past_day_order(intent, why, held + [{"stock_code": "510300.SH", "volume": 100}], "20261022")
    out = ledger.expire_past_day_order(intent, why, held, "20261022")
    assert out["released_reserve_cents"] > 0
    assert ledger.intent_view(intent)["state"] == "DONE"
    assert Decimal(ledger.view("etf_probe")["available_cash"]) == cash0
    with pytest.raises(AccountBlocked):
        ledger.expire_past_day_order(intent, why, held, "20261022")


def test_buy_volume_must_be_a_whole_lot_and_is_refused_without_reaching_the_broker(make_coordinator):
    ledger, broker, sender = make_coordinator()
    with pytest.raises(Exception) as refused:
        sender.submit("etf_probe", buy("odd", shares=150))
    assert "100-share lot" in str(getattr(refused.value, "args", refused.value)) or "100-share lot" in str(refused.value)
    assert broker.calls == []
    assert ledger.view("etf_probe")["reserved_cash"] == "0"


def test_star_board_buy_needs_at_least_200_and_allows_any_whole_share_above(make_coordinator):
    ledger, broker, sender = make_coordinator()
    ledger.register_security("688009.SH", "STOCK", "policy")

    def star(req, shares):
        return StrategyOrder(req, "688009.SH", shares, 23, "4.00", "5")

    with pytest.raises(Exception):
        sender.submit("policy", star("star100", 100))
    assert broker.calls == []
    assert sender.submit("policy", star("star250", 250))["status"] == "UNKNOWN"
    assert len(broker.calls) == 1


def test_ten_simultaneous_buys_on_different_securities_all_get_through(make_coordinator):
    class SlowAssets(FakeBroker):
        def get_assets(self):
            time.sleep(0.05)      # the broker read the optimistic observation spans
            return super().get_assets()

    ledger, broker, sender = make_coordinator(SlowAssets())
    codes = ["510%03d.SH" % n for n in range(500, 510)]
    for code in codes:
        ledger.register_security(code, "ETF", "etf_probe")

    def send(code):
        return sender.submit("etf_probe", StrategyOrder("r-" + code, code, 100, 23, "4.00", "5"))

    with ThreadPoolExecutor(10) as pool:
        results = list(pool.map(send, codes))
    assert all(r["status"] == "UNKNOWN" for r in results)
    assert len(broker.calls) == 10


def test_a_submit_that_cannot_get_the_gate_in_time_is_refused_as_not_submitted_and_unsent(make_coordinator, monkeypatch):
    import threading
    from qmt_bridge.app.services import shared_execution as se
    ledger, broker, sender = make_coordinator()
    monkeypatch.setattr(se, "SUBMIT_GATE_WAIT_SECONDS", 0.2)
    held, release = threading.Event(), threading.Event()

    def holder():
        with se._SUBMIT_GATE:
            held.set()
            release.wait(5)

    t = threading.Thread(target=holder)
    t.start()
    held.wait(5)
    try:
        with pytest.raises(AdmissionRejected) as busy:
            sender.submit("etf_probe", buy("busy"))
        assert "gateway busy" in str(busy.value)
        # Waiting that already happened before submit() (queued in the API pool) counts against the budget.
        with pytest.raises(AdmissionRejected):
            sender.submit("etf_probe", buy("late"), arrived_at=time.monotonic() - 1)
    finally:
        release.set()
        t.join()
    assert broker.calls == []
    assert ledger.view("etf_probe")["reserved_cash"] == "0"
    # The refusal is durable: the same request_id keeps answering NOT_SUBMITTED; a new one goes through.
    assert sender.submit("etf_probe", buy("busy"))["status"] == "REJECTED"
    assert sender.submit("etf_probe", buy("busy-2"))["status"] == "UNKNOWN"
    assert len(broker.calls) == 1


@pytest.mark.parametrize("hhmm,refused", [("14:56:59", False), ("14:57:00", True), ("14:59:30", True)])
def test_new_orders_are_refused_in_the_closing_auction(hhmm, refused):
    h, m, sec = (int(x) for x in hhmm.split(":"))
    when = datetime(2026, 10, 27, h, m, sec, tzinfo=ZoneInfo("Asia/Shanghai"))   # a Tuesday
    sender = SharedOrderCoordinator(None, broker=SimpleNamespace(get_trading_calendar=lambda *a: ["20261027"]),
                                    market_clock=lambda: when)
    if refused:
        with pytest.raises(AccountBlocked, match="14:57"):
            sender._require_session()
    else:
        assert sender._require_session() == when


@pytest.mark.parametrize("hhmm,refused", [("14:56:59", False), ("14:57:00", True), ("14:59:59", True)])
def test_cancels_are_refused_in_the_closing_auction_before_anything_is_sent(make_coordinator, hhmm, refused):
    ledger, broker, _ = make_coordinator()
    h, m, sec = (int(x) for x in hhmm.split(":"))
    when = datetime(2026, 10, 28, h, m, sec, tzinfo=ZoneInfo("Asia/Shanghai"))
    sender = SharedOrderCoordinator(ledger, broker=broker, require_market_session=False, market_clock=lambda: when)
    intent = sender.submit("etf_probe", buy("close"))["intent_id"]
    if refused:
        with pytest.raises(AccountBlocked, match="14:57-15:00"):
            sender.cancel("etf_probe", intent)
        assert broker.cancels == []
    else:
        with pytest.raises(AccountBlocked) as other:   # the fake broker reports no order yet: stops at identity
            sender.cancel("etf_probe", intent)
        assert "14:57" not in str(other.value)
