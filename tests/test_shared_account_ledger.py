"""Offline single-account invariant tests. Never imports or connects to QMT."""

from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import time

import pytest

from qmt_bridge.app.services.shared_account import (
    AccountBlocked, OpeningHolding, SharedAccountLedger, amount, to_cents,
)

POLICY = "600036.SH"
ETF = "510300.SH"
DAY = "20261012"
FEN = 100
INITIAL = 500000 * FEN


@pytest.fixture()
def ledger():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "account.sqlite"
        item = SharedAccountLedger(path, "sim-account-A")
        item.initialize(
            {"policy": INITIAL, "etf_probe": INITIAL}, 9126098 * FEN,
            (OpeningHolding(POLICY, "policy", 1000, 1000),),
            observed_at=time.time(),
        )
        yield item


def _submit(ledger, strategy="etf_probe", symbol=ETF, side="BUY", quantity=100,
            price=400, fee=500, request="r1"):
    return ledger.reserve(
        strategy, request, symbol, side, quantity, price, fee,
        intent_id=f"intent:{strategy}:{request}", trade_day=DAY,
    )


def _spawned_reserve(args):
    """Exercise the actual file-based SQLite boundary from another process."""
    ledger_path, suffix = args
    account = SharedAccountLedger(ledger_path, "sim-account-A")
    code = ETF if suffix == 1 else "510500.SH"
    try:
        return account.reserve("etf_probe", f"process-{suffix}", code, "BUY",
                               60000, 500, 500, intent_id=f"process-intent-{suffix}",
                               trade_day=DAY)
    except AccountBlocked:
        return "REFUSED"


def _register(ledger):
    ledger.register_security(ETF, "ETF", "etf_probe")
    ledger.set_trading(True)


def _send(ledger, intent, *, child="1", quantity=100, day=DAY, done=True):
    assert ledger.claim_dispatch(intent)
    assert not ledger.claim_dispatch(intent)
    ledger.bind_child(intent, day, "SH", child, quantity)
    ledger.mark_send_complete(intent, full_child_set_verified=done)


def _finish(ledger, intent, *, child="1", quantity=100, price=400, fee=500, day=DAY):
    ledger.fill(day, "SH", child, "trade1", quantity, quantity * price)
    ledger.observe_child(day, "SH", child, 56, quantity)
    assert ledger.settle(intent, fee)


def test_initial_cash_keeps_more_than_eight_million_unassigned(ledger):
    assert ledger.view("policy")["accounting_cash"] == "500000"
    assert ledger.view("etf_probe")["accounting_cash"] == "500000"
    with closing(sqlite3.connect(ledger.path)) as db:
        cash = db.execute("SELECT broker_available FROM control").fetchone()[0]
        assert cash - INITIAL * 2 > 8000000 * FEN


def test_initialize_is_once_only_and_binds_broker_account(ledger):
    with pytest.raises(AccountBlocked):
        ledger.initialize({"policy": INITIAL}, INITIAL, (), observed_at=time.time())
    with pytest.raises(AccountBlocked):
        SharedAccountLedger(ledger.path, "different-broker").view("policy")


def test_invalid_or_extra_fractional_cent_is_not_rounded_silently():
    with pytest.raises(ValueError):
        to_cents("3.001")
    with pytest.raises(ValueError):
        to_cents(float("inf"))
    assert amount(to_cents("500000.00")) == "500000"
    assert to_cents("1.001", round_up=True) == 101


def test_deny_any_order_before_explicit_activation(ledger):
    ledger.register_security(ETF, "ETF", "etf_probe")
    with pytest.raises(AccountBlocked):
        _submit(ledger)


def test_asset_type_and_zero_share_ownership(ledger):
    _register(ledger)
    with pytest.raises(AccountBlocked):
        ledger.register_security(ETF, "STOCK", "policy")
    with pytest.raises(AccountBlocked):
        _submit(ledger, "policy", ETF)
    with pytest.raises(AccountBlocked):
        _submit(ledger, "etf_probe", POLICY)


def test_fifty_wan_limits_even_with_nine_million_cash(ledger):
    _register(ledger)
    with pytest.raises(AccountBlocked):
        _submit(ledger, price=500001, request="over")
    assert ledger.view("etf_probe")["accounting_cash"] == "500000"


def test_atomic_two_threads_do_not_overspend(ledger):
    _register(ledger)
    def race(n):
        try:
            return _submit(ledger, quantity=700000, price=50, request=f"r{n}")
        except AccountBlocked:
            return "REFUSED"
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(race, range(2)))
    assert sum(x != "REFUSED" for x in results) == 1
    assert ledger.view("etf_probe")["available_cash"] == "149995"


def test_atomic_two_processes_do_not_overspend(ledger):
    _register(ledger)
    ledger.register_security("510500.SH", "ETF", "etf_probe")
    # Two distinct symbols each need RMB 300,005. Together > RMB 500,000.
    with ProcessPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(_spawned_reserve,
                                 ((str(ledger.path), 1), (str(ledger.path), 2))))
    assert sum(row != "REFUSED" for row in outcomes) == 1
    assert ledger.view("etf_probe")["reserved_cash"] == "300005"


def test_idempotent_request_with_conflicting_economics(ledger):
    _register(ledger)
    first = _submit(ledger)
    assert first == _submit(ledger)
    assert ledger.view("etf_probe")["reserved_cash"] == "405"
    with pytest.raises(AccountBlocked):
        _submit(ledger, quantity=200)


def test_unknown_submission_survives_reopening_and_cannot_resend(ledger):
    _register(ledger)
    intent = _submit(ledger)
    assert ledger.claim_dispatch(intent)
    ledger.mark_unknown(intent)
    reopened = SharedAccountLedger(ledger.path, ledger.broker_account)
    assert reopened.intent_view(intent)["state"] == "UNKNOWN"
    assert reopened.view("etf_probe")["reserved_cash"] == "405"
    assert _submit(reopened) == intent
    assert not reopened.claim_dispatch(intent)
    with pytest.raises(AccountBlocked):
        reopened.settle(intent, 0)


def test_actual_partial_buy_conserves_cash_and_reserve(ledger):
    _register(ledger)
    intent = _submit(ledger, quantity=200)
    _send(ledger, intent, quantity=200)
    assert ledger.fill(DAY, "SH", "1", "trade1", 80, 80 * 400)
    ledger.observe_child(DAY, "SH", "1", 55, 80)
    with pytest.raises(AccountBlocked):
        ledger.settle(intent, 500)
    view = ledger.view("etf_probe")
    assert view["accounting_cash"] == "499680"
    assert view["available_cash"] == "499195"
    assert view["positions"][0]["quantity"] == 80
    assert not ledger.fill(DAY, "SH", "1", "trade1", 80, 80 * 400)
    with pytest.raises(AccountBlocked):
        ledger.fill(DAY, "SH", "1", "trade1", 80, 80 * 399)


def test_finished_buy_commission_once_releases_unused_reserve(ledger):
    _register(ledger)
    intent = _submit(ledger)
    _send(ledger, intent)
    _finish(ledger, intent)
    assert not ledger.settle(intent, 500)
    result = ledger.view("etf_probe")
    assert result["reserved_cash"] == "0"
    assert result["accounting_cash"] == "499595"
    assert result["positions"][0]["quantity"] == 100
    assert result["positions"][0]["sellable"] == 0  # T+1 is not assumed


def test_terminal_order_does_not_release_before_trade_query_catches_up(ledger):
    _register(ledger)
    intent = _submit(ledger)
    _send(ledger, intent)
    ledger.observe_child(DAY, "SH", "1", 56, 100)
    with pytest.raises(AccountBlocked):
        ledger.settle(intent, 500)
    _finish(ledger, intent)


def test_unknown_child_set_is_never_settled(ledger):
    _register(ledger)
    intent = _submit(ledger)
    _send(ledger, intent, done=False)
    ledger.observe_child(DAY, "SH", "1", 54, 0)
    with pytest.raises(AccountBlocked):
        ledger.settle(intent, 0)


def test_order_id_unique_by_broker_day(ledger):
    _register(ledger)
    # Two different owned securities can be in flight simultaneously;
    # the same broker order identity cannot silently be claimed twice.
    ledger.register_security("510500.SH", "ETF", "etf_probe")
    a = _submit(ledger, request="one")
    b = _submit(ledger, symbol="510500.SH", request="two")
    _send(ledger, a)
    assert ledger.claim_dispatch(b)
    with pytest.raises(AccountBlocked):
        ledger.bind_child(b, DAY, "SH", "1", 100)
    with pytest.raises(AccountBlocked):
        ledger.bind_child(b, "20261013", "SH", "1", 100)


def test_cannot_double_sell_existing_policy_inventory(ledger):
    ledger.set_trading(True)
    a = _submit(ledger, "policy", POLICY, side="SELL", quantity=700, request="a")
    with pytest.raises(AccountBlocked):
        _submit(ledger, "policy", POLICY, side="SELL", quantity=400, request="b")
    assert ledger.view("policy")["positions"][0]["sellable"] == 300
    assert ledger.intent_view(a)["state"] == "PREPARED"


def test_broker_cash_staleness_does_not_refill_headroom(ledger):
    _register(ledger)
    a = _submit(ledger)
    with closing(sqlite3.connect(ledger.path)) as db:
        before = db.execute("SELECT headroom FROM control").fetchone()[0]
    ledger.broker_observation(9126098 * FEN, observed_at=time.time() + 0.1, reconciled=False)
    with closing(sqlite3.connect(ledger.path)) as db:
        assert db.execute("SELECT headroom FROM control").fetchone()[0] == before
    with pytest.raises(AccountBlocked):
        ledger.broker_observation(9126098 * FEN, observed_at=time.time()+0.2, reconciled=True)
    assert ledger.intent_view(a)["state"] == "PREPARED"


def test_fee_over_reservation_rolls_back_settlement(ledger):
    _register(ledger)
    intent = _submit(ledger)
    _send(ledger, intent)
    ledger.fill(DAY, "SH", "1", "trade1", 100, 40000)
    ledger.observe_child(DAY, "SH", "1", 56, 100)
    with pytest.raises(AccountBlocked):
        ledger.settle(intent, 501)
    assert ledger.intent_view(intent)["state"] == "ACTIVE"
    assert ledger.view("etf_probe")["accounting_cash"] == "499600"


def test_external_discrepancy_blocks_trades_without_changing_holdings(ledger):
    _register(ledger)
    ledger.set_blocked(POLICY)
    with pytest.raises(AccountBlocked):
        _submit(ledger, "policy", POLICY, "SELL", request="blocked")
    assert ledger.view("policy")["positions"][0]["quantity"] == 1000


def test_temporary_broker_fill_ahead_of_local_replay_does_not_falsely_freeze(ledger):
    _register(ledger)
    intent = _submit(ledger)
    _send(ledger, intent)
    # QMT can report the new quantity before trade_events are received.
    ledger.reconcile_positions([
        {"stock_code":POLICY, "volume":1000,"can_use_volume":1000},
        {"stock_code":ETF,"volume":100,"can_use_volume":0},
    ])
    assert ledger.view("etf_probe")["blocked"] is False
    assert ledger.fill(DAY,"SH","1","qmt-trade1",100,40000)
    ledger.observe_child(DAY,"SH","1",56,100)
    assert ledger.settle(intent,500)
    ledger.reconcile_positions([
        {"stock_code":POLICY,"volume":1000,"can_use_volume":1000},
        {"stock_code":ETF,"volume":100,"can_use_volume":0},
    ])
    assert ledger.view("etf_probe")["positions"][0]["quantity"] == 100


def _owner(ledger, security):
    with ledger._transaction() as db:
        r = ledger._instrument(db, security)
        return r["owner"], r["quantity"], r["blocked"]


def test_position_write_rechecks_observation_after_leaving_the_read_transaction(ledger, monkeypatch):
    token = ledger.observation_token()
    original = ledger._transaction

    def transaction(*, readonly=False):
        if not readonly:
            with closing(sqlite3.connect(ledger.path)) as other:
                other.execute("UPDATE control SET headroom=headroom-1")
                other.commit()
        return original(readonly=readonly)

    with monkeypatch.context() as patch:
        patch.setattr(ledger, "_transaction", transaction)
        with pytest.raises(AccountBlocked, match="local account changed during broker position observation"):
            ledger.reconcile_positions(
                [{"stock_code": POLICY, "volume": 1000, "can_use_volume": 900}],
                expected_token=token,
            )
    assert ledger.view("policy")["positions"][0]["sellable"] == 1000
    ledger.reconcile_positions(
        [{"stock_code": POLICY, "volume": 1000, "can_use_volume": 900}],
        expected_token=ledger.observation_token(),
    )
    assert ledger.view("policy")["positions"][0]["sellable"] == 900


def test_shares_bought_by_hand_into_a_row_a_strategy_emptied_are_released_not_frozen(ledger):
    _register(ledger)                                        # ETF row: etf_probe, no shares
    ledger.reconcile_positions([{"stock_code": POLICY, "volume": 1000, "can_use_volume": 1000},
                                {"stock_code": ETF, "volume": 100, "can_use_volume": 100}])
    assert ledger.view("etf_probe")["blocked"] is False
    assert _owner(ledger, ETF) == ("UNASSIGNED", 0, 0)
    with ledger._transaction() as db:
        freed = [tuple(r) for r in db.execute("SELECT source,destination,amount_cents FROM transfers "
                                              "WHERE transfer_id LIKE 'free:%'")]
    assert freed == [("etf_probe", "UNASSIGNED", 0)]
    assert _owner(ledger, POLICY) == ("policy", 1000, 0)     # the other rows are untouched


def test_a_difference_on_a_row_with_shares_a_lock_or_a_working_order_still_freezes(ledger):
    _register(ledger)
    with pytest.raises(AccountBlocked):                      # policy holds 1000 in the ledger, the broker shows 1100
        ledger.reconcile_positions([{"stock_code": POLICY, "volume": 1100, "can_use_volume": 1100}])
    assert _owner(ledger, POLICY) == ("policy", 1000, 1)


def test_an_operator_locked_empty_row_is_not_released(ledger):
    _register(ledger)
    ledger.set_blocked(ETF)
    with pytest.raises(AccountBlocked):
        ledger.reconcile_positions([{"stock_code": POLICY, "volume": 1000, "can_use_volume": 1000},
                                    {"stock_code": ETF, "volume": 100, "can_use_volume": 100}])
    assert _owner(ledger, ETF) == ("etf_probe", 0, 1)


def test_explicit_cash_transfer_preserves_combined_equity(ledger):
    ledger.transfer("move1","etf_probe","policy",25000*FEN,"operator cash allocation")
    assert ledger.view("policy")["accounting_cash"] == "525000"
    assert ledger.view("etf_probe")["accounting_cash"] == "475000"
    assert not ledger.transfer("move1","etf_probe","policy",25000*FEN,"operator cash allocation")
    with pytest.raises(AccountBlocked):
        ledger.transfer("move1","etf_probe","policy",26000*FEN,"operator cash allocation")


def test_unsettled_sell_proceeds_do_not_appear_in_available_cash(ledger):
    ledger.set_trading(True)
    intent = _submit(ledger, "policy", POLICY, "SELL", 100, 4100, 3000, request="sell")
    _send(ledger, intent)
    ledger.fill(DAY, "SH", "1", "sale1", 100, 410000)
    ledger.observe_child(DAY, "SH", "1", 56, 100)
    view = ledger.view("policy")
    assert view["accounting_cash"] == "504100"
    assert view["unsettled_sale_proceeds"] == "4100"
    assert view["available_cash"] == "500000"
    assert ledger.settle(intent, 500)
    view = ledger.view("policy")
    assert view["unsettled_sale_proceeds"] == "0"
    assert view["available_cash"] == "504095"


def test_transfer_blocked_when_pending_orders(ledger):
    _register(ledger)
    _submit(ledger)
    with pytest.raises(AccountBlocked):
        ledger.transfer("move1","etf_probe","policy",100*FEN,"must wait for broker")


def test_retire_refused_while_holding_or_in_flight(ledger):
    with pytest.raises(AccountBlocked, match="holds shares"):
        ledger.retire_strategy("policy", "test")
    _register(ledger)
    _submit(ledger)
    with pytest.raises(AccountBlocked, match="in flight"):
        ledger.retire_strategy("etf_probe", "test")
    assert ledger.view("etf_probe")["accounting_cash"] == "500000"


def test_retire_returns_cash_frees_rows_and_stops_orders(ledger):
    _register(ledger)
    assert ledger.retire_strategy("etf_probe", "测试身份清退") == INITIAL
    assert ledger.retire_strategy("etf_probe", "测试身份清退") == 0
    with closing(sqlite3.connect(ledger.path)) as db:
        assert db.execute("SELECT cash_cents FROM strategies WHERE strategy_id='etf_probe'").fetchone()[0] == 0
        assert db.execute("SELECT owner FROM instruments WHERE security=?", (ETF,)).fetchone()[0] == "UNASSIGNED"
        assert db.execute("SELECT source,destination,amount_cents FROM transfers WHERE transfer_id='retire:etf_probe'"
                          ).fetchone() == ("etf_probe", "UNALLOCATED", INITIAL)
    with pytest.raises(AccountBlocked, match="retired"):
        _submit(ledger, request="after")
    with pytest.raises(AccountBlocked, match="retired"):
        ledger.transfer("t1", "policy", "etf_probe", FEN, "test")
    assert ledger.add_strategy("etf_next", "ETF", INITIAL, "the returned cash is unallocated again")
    assert ledger.view("etf_next")["position_mode"] == "shared"
