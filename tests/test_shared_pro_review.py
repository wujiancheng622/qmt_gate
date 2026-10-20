"""Independent counterexamples for the 2026-10-11 shared-account review.

Assertions describe economic/identity invariants, not the current implementation.
All broker rows are synthetic and all ledgers are temporary; no live calls.
"""

from contextlib import closing
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import json
from decimal import Decimal
import sqlite3
import time

import pytest

from qmt_bridge.app.services.shared_account import AdmissionRejected, AccountBlocked, SharedAccountLedger
from qmt_bridge.app.services.shared_execution import SharedOrderCoordinator, StrategyOrder
from test_shared_execution_offline import (
    FakeBroker, make_coordinator, buy, _broker_order, _broker_trade,
)


def test_review_exact_three_decimal_execution_price_is_part_of_request_identity(make_coordinator):
    ledger, broker, sender = make_coordinator()
    sender.submit("etf_probe", buy("same-request", price="4.381"))
    with pytest.raises(AccountBlocked, match="idempotency|different|identity"):
        sender.submit("etf_probe", buy("same-request", price="4.389"))
    assert len(broker.calls) == 1


def test_review_identical_retry_needs_no_new_market_or_account_query(make_coordinator):
    ledger, broker, sender = make_coordinator()
    original = sender.submit("etf_probe", buy("once"))

    def unavailable():
        raise TimeoutError("synthetic broker disconnected after initial send")

    broker.get_assets = unavailable
    replay = sender.submit("etf_probe", buy("once"))
    assert replay["intent_id"] == original["intent_id"]
    assert replay["provisional_order_id"] == original["provisional_order_id"]
    assert replay["sent_again"] is False
    assert len(broker.calls) == 1


@pytest.mark.parametrize("block", ["disable", "account", "security"])
def test_review_prepared_order_cannot_dispatch_after_safety_gate_changes(make_coordinator, block):
    ledger, _, _ = make_coordinator()
    day = time.strftime("%Y%m%d")
    intent = ledger.reserve("etf_probe", "prepared", "510300.SH", "BUY", 100, 400, 500,
                            intent_id="prepared", trade_day=day)
    if block == "disable":
        ledger.set_trading(False)
    elif block == "security":
        ledger.set_blocked("510300.SH")
    else:
        ledger.set_blocked()
    with pytest.raises(AccountBlocked):
        ledger.claim_dispatch(intent)
    assert ledger.intent_view(intent)["state"] == "PREPARED"


def test_review_wrong_broker_binding_cannot_mutate_or_read_an_intent(make_coordinator):
    ledger, _, sender = make_coordinator()
    intent = sender.submit("etf_probe", buy("bound"))["intent_id"]
    wrong = SharedAccountLedger(ledger.path, "different-physical-account")
    with pytest.raises(AccountBlocked):
        wrong.intent_view(intent)
    with pytest.raises(AccountBlocked):
        wrong.mark_unknown(intent)


def test_review_zero_commission_is_unconfirmed_and_can_later_be_completed(make_coordinator):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit("etf_probe", buy("late-fee"))["intent_id"]
    _broker_order(broker, status=56, filled=100)
    trade = _broker_trade(broker, fee=0)
    assert sender.refresh("etf_probe", intent)["reason"] == "BROKER_FEE_UNKNOWN"
    trade["commission"] = 5
    done = sender.refresh("etf_probe", intent)
    assert done["state"] == "DONE"
    assert ledger.view("etf_probe")["accounting_cash"] == "499595"
    assert ledger.intent_view(intent)["filled"] == 100


def test_review_equivalent_commission_decimal_format_is_not_changed_economics(make_coordinator):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit("etf_probe", buy("same-fee"))["intent_id"]
    order = _broker_order(broker, status=55, filled=40)
    trade = _broker_trade(broker, quantity=40, fee="2.50")
    sender.refresh("etf_probe", intent)
    trade["commission"] = "2.5"
    _broker_trade(broker, quantity=60, fee="2.50", trade_id="second")
    order["order_status"], order["traded_volume"] = 56, 100
    assert sender.refresh("etf_probe", intent)["state"] == "DONE"
    assert ledger.view("etf_probe")["accounting_cash"] == "499595"


def test_review_pending_broker_fill_cannot_create_phantom_account_equity(make_coordinator):
    ledger, broker, sender = make_coordinator()
    sender.submit("policy", StrategyOrder("pending-value", "600036.SH", 100, 23, "4", "5"))
    _broker_order(broker, security="600036.SH", filled=100, status=56)
    _broker_trade(broker, security="600036.SH", price=4)
    # Broker already has 1100 shares, but the ledger still has 1000 and has
    # not debited the purchase. Returning cash + all 1100 shares invents money.
    with pytest.raises(AccountBlocked, match="pending|valuation|quantity|snapshot"):
        sender.account_snapshot("policy")
    assert ledger.view("policy")["blocked"] is False


def test_review_old_day_order_id_cannot_cancel_new_days_reused_broker_id(make_coordinator):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit("etf_probe", buy("yesterday"))["intent_id"]
    _broker_order(broker)
    sender.refresh("etf_probe", intent)
    tomorrow = sender.market_clock() + timedelta(days=1)
    sender.market_clock = lambda: tomorrow
    broker.orders[0] = {**broker.orders[0], "order_time": int(tomorrow.timestamp()),
                        "stock_code": "600036.SH", "order_remark": "external-new-order"}
    with pytest.raises(AccountBlocked):
        sender.cancel("etf_probe", intent)
    assert broker.cancels == []


def test_review_unrelated_position_mismatch_must_not_prevent_verified_cancel(make_coordinator):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit("etf_probe", buy("cancel-risk"))["intent_id"]
    _broker_order(broker)
    sender.refresh("etf_probe", intent)
    real_positions = broker.get_positions

    def mismatch():
        return [{**row, "volume": 900, "can_use_volume": 900}
                if row["stock_code"] == "600036.SH" else row
                for row in real_positions()]

    broker.get_positions = mismatch
    result = sender.cancel("etf_probe", intent)
    assert result["confirmed"] is False
    assert broker.cancels == ["713"]


def test_review_scoped_events_reject_order_quantity_not_matching_intent(make_coordinator):
    _, broker, sender = make_coordinator()
    intent = sender.submit("etf_probe", buy("wrong-volume"))["intent_id"]
    _broker_order(broker, volume=200)
    with pytest.raises(AccountBlocked, match="quantity|volume|identity"):
        sender.refresh("etf_probe", intent)
    assert sender.scoped_events("etf_probe")["orders"] == []


def test_review_snapshot_racing_a_fill_must_not_permanently_block_account(make_coordinator):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit("policy", StrategyOrder("race", "600036.SH", 100, 23, "4", "5"))["intent_id"]
    row = ledger.intent_view(intent)
    ledger.bind_child(intent, row["trade_day"], "SH", "713", 100)
    ledger.mark_send_complete(intent, full_child_set_verified=True)
    get_positions = broker.get_positions

    def racing_positions():
        stale = get_positions()
        ledger.fill(row["trade_day"], "SH", "713", "race-fill", 100, 40000, 5)
        ledger.observe_child(row["trade_day"], "SH", "713", 56, 100)
        ledger.settle(intent, 500)
        _broker_trade(broker, security="600036.SH", price=4, trade_id="race-fill")
        broker.get_positions = get_positions
        return stale

    broker.get_positions = racing_positions
    # The first read is stale; the snapshot re-reads once and returns the settled state instead of refusing.
    assert sender.account_snapshot("policy")["positions"][0]["quantity"] == 1100
    assert ledger.view("policy")["blocked"] is False, "a locally stale snapshot is not an external inventory break"


def test_review_cash_observation_before_completed_buy_cannot_restore_spent_headroom(make_coordinator):
    ledger, broker, sender = make_coordinator()
    before = ledger.path
    broker_cash = 912_609_820

    def trade_after_asset_query(cancelable_only=False):
        intent = ledger.reserve("etf_probe", "cash-race", "510300.SH", "BUY", 100, 400, 500,
                                intent_id="cash-race", trade_day=time.strftime("%Y%m%d"))
        assert ledger.claim_dispatch(intent)
        ledger.bind_child(intent, time.strftime("%Y%m%d"), "SH", "cash-1", 100)
        ledger.fill(time.strftime("%Y%m%d"), "SH", "cash-1", "cash-fill", 100, 40000, 5)
        ledger.observe_child(time.strftime("%Y%m%d"), "SH", "cash-1", 56, 100)
        ledger.mark_send_complete(intent, full_child_set_verified=True)
        ledger.settle(intent, 500)
        return []

    broker.query_orders = trade_after_asset_query
    with pytest.raises(AccountBlocked):
        sender._observe_broker_cash()
    with closing(sqlite3.connect(before)) as db:
        assert db.execute("SELECT headroom FROM control").fetchone()[0] <= broker_cash - 40500


def test_review_fixed_price_orders_also_require_live_tradeable_instrument(make_coordinator):
    _, broker, sender = make_coordinator()
    sender.require_market_session = True
    sender._require_session = sender.market_clock  # Only the offline calendar is bypassed.
    broker.get_instrument_detail = lambda code: {"IsTrading": False, "UpStopPrice": 4.8, "DownStopPrice": 3.2}
    with pytest.raises(AccountBlocked, match="tradeable|trading|evidence"):
        sender.submit("etf_probe", buy("fixed-closed", price="4"))
    assert not broker.calls


@pytest.mark.parametrize("price", ["4.801", "3.199"])
def test_review_fixed_price_must_stay_inside_exact_exchange_price_band(make_coordinator, price):
    _, broker, sender = make_coordinator()
    sender.require_market_session = True
    sender._require_session = sender.market_clock
    broker.get_instrument_detail = lambda code: {"IsTrading": True, "InstrumentStatus": 0, "VolumeMultiple": 1, "UpStopPrice": 4.8, "DownStopPrice": 3.2}
    with pytest.raises(AccountBlocked, match="band|limit"):
        sender.submit("etf_probe", buy("fixed-band", price=price))
    assert not broker.calls


def test_review_slow_broker_query_cannot_cross_session_close_and_still_send(make_coordinator):
    ledger, broker, sender = make_coordinator()
    sender.require_market_session = True
    count = 0

    def session():
        nonlocal count
        count += 1
        if count == 2:
            raise AccountBlocked("session ended during broker reads")
        return sender.market_clock()

    sender._require_session = session
    with pytest.raises(AccountBlocked, match="session ended"):
        sender.submit("etf_probe", buy("after-close"))
    assert not broker.calls


def test_review_missing_ledger_is_not_silently_recreated(tmp_path):
    path = tmp_path / "deleted-account.sqlite3"
    missing = SharedAccountLedger(path, "account-A")
    with pytest.raises(AccountBlocked):
        missing.pending_intents("policy")
    assert not path.exists()


def test_review_weekday_is_not_a_verified_exchange_session(make_coordinator):
    _, broker, sender = make_coordinator()
    sender.require_market_session = True
    sender.market_clock = lambda: datetime(2026, 10, 12, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    broker.get_trading_calendar = lambda *_: []
    with pytest.raises(AccountBlocked, match="calendar|trading day|session"):
        sender._require_session()


def test_review_independent_strategies_cannot_share_the_same_credential(monkeypatch):
    from qmt_bridge.app.core.config import Settings
    monkeypatch.setenv("SHARED_ACCOUNT_MODE", "shadow")
    monkeypatch.setenv("SHARED_ACCOUNT_TOKENS_JSON", json.dumps({"policy": "x"*32, "etf_probe": "x"*32}))
    with pytest.raises(ValueError, match="distinct"):
        Settings()


def test_review_terminal_partial_sell_releases_unsold_shares_but_not_unverified_cash(make_coordinator):
    ledger, broker, sender = make_coordinator()
    first = sender.submit("policy", StrategyOrder("sell-part", "600036.SH", 100, 24, "41", "30"))["intent_id"]
    _broker_order(broker, side="SELL", security="600036.SH", status=53, filled=40)
    _broker_trade(broker, side="SELL", security="600036.SH", quantity=40, price=41, fee=5)
    result = sender.refresh("policy", first)
    assert result["reason"] == "STOCK_SELL_FEE_RESERVED"
    view = ledger.view("policy")
    assert view["positions"][0]["quantity"] == 960
    assert view["positions"][0]["sellable"] == 960
    assert view["available_cash"] == "501610"
    assert view["reserved_sale_fees"] == "30"
    assert view["unsettled_sale_proceeds"] == "0"
    sender.refresh("policy", first)
    assert ledger.view("policy")["positions"][0]["sellable"] == 960
    sender.submit("policy", StrategyOrder("sell-rest", "600036.SH", 960, 24, "41", "100"))
    assert len(broker.calls) == 2
    assert ledger.view("policy")["positions"][0]["sellable"] == 0
    # A verified fee settlement must not release the same unsold shares twice.
    ledger.settle(first, 500)
    assert ledger.view("policy")["positions"][0]["sellable"] == 0


def test_review_explicit_cancel_rejection_can_retry_after_new_broker_query(make_coordinator):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit("etf_probe", buy("cancel-rejected"))["intent_id"]
    _broker_order(broker)
    sender.refresh("etf_probe", intent)
    results = iter([-1, 0])

    def cancel(order_id):
        broker.cancels.append(str(order_id))
        return next(results)

    broker.cancel_order = cancel
    assert sender.cancel("etf_probe", intent)["confirmed"] is False
    assert sender.cancel("etf_probe", intent)["confirmed"] is False
    assert broker.cancels == ["713", "713"]
    assert ledger.view("etf_probe")["reserved_cash"] == "405"


def test_review_cancel_timeout_does_not_authorize_automatic_retry(make_coordinator):
    ledger, broker, sender = make_coordinator()
    intent = sender.submit("etf_probe", buy("cancel-unknown"))["intent_id"]
    _broker_order(broker)
    sender.refresh("etf_probe", intent)

    def uncertain(order_id):
        broker.cancels.append(str(order_id))
        raise TimeoutError("counter may still execute this cancellation")

    broker.cancel_order = uncertain
    assert sender.cancel("etf_probe", intent)["confirmed"] is False
    with pytest.raises(AccountBlocked):
        sender.cancel("etf_probe", intent)
    assert broker.cancels == ["713"]


def test_review_admission_refusal_is_durable_and_cannot_later_be_reissued(make_coordinator):
    ledger, broker, sender = make_coordinator()
    huge = buy("over-budget", shares=200000)
    with pytest.raises(AdmissionRejected) as caught:
        sender.submit("etf_probe", huge)
    rejected_id = caught.value.intent_id
    assert caught.value.request_id == "over-budget"
    assert ledger.intent_view(rejected_id)["local_rejection"]
    assert ledger.view("etf_probe")["reserved_cash"] == "0"
    assert ledger.has_pending_intents() is False
    # Even if a later capital transfer would make it affordable, reuse of the
    # rejected key remains terminal and never dispatches a new broker order.
    ledger.transfer("increase-capital", "policy", "etf_probe", 40_000_000, "explicit test")
    replay = sender.submit("etf_probe", huge)
    assert replay["submission_outcome"] == "NOT_SUBMITTED"
    assert replay["intent_id"] == rejected_id
    assert replay["status"] == "REJECTED"
    assert broker.calls == []


def test_review_local_refusal_cannot_overwrite_a_concurrently_dispatched_request(make_coordinator):
    ledger, broker, sender = make_coordinator()
    request = buy("race-dispatch")
    live = sender.submit("etf_probe", request)
    key = sender._request_identity(request, ledger.intent_view(live["intent_id"])["order_remark"])
    outcome = ledger.reject_unsubmitted(
        "etf_probe", request.request_id, key, intent_id="not-another-intent",
        security=request.stock_code, side="BUY", quantity=100,
        trade_day=sender.market_clock().strftime("%Y%m%d"),
        remark=ledger.intent_view(live["intent_id"])["order_remark"], reason="concurrent stale snapshot",
    )
    assert not outcome.get("local_rejection")
    assert outcome["state"] == "UNKNOWN"
    assert outcome["intent_id"] == live["intent_id"]
    assert ledger.view("etf_probe")["reserved_cash"] == "405"


@pytest.mark.parametrize("typed", [False, True])
def test_review_sdk_only_marks_proven_local_rejection_not_generic_http_error(typed):
    import asyncio
    from qmt_bridge.sdk import OrderNotSubmittedError, QMTClient, QMTClientConfig
    client = QMTClient(QMTClientConfig())

    async def response(*args, **kwargs):
        return 409, {"detail": {
            "submission_outcome": "NOT_SUBMITTED", "request_id": "request-A", "intent_id": "reject-A"
        }} if typed else {"detail": "an ambiguous broker-side error"}

    client._request_json_with_retry = response
    with pytest.raises(RuntimeError) as err:
        asyncio.run(client.submit_strategy_order("policy", "x"*32, {"request_id": "request-A"}))
    assert isinstance(err.value, OrderNotSubmittedError) is typed
