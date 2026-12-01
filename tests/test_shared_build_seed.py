from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from qmt_bridge.app.services.shared_account import AccountBlocked, SharedAccountLedger
from qmt_bridge.app.services.shared_execution import SharedOrderCoordinator


CODE = "510500.SH"
DAY = "20261201"
STAMP = datetime(2026, 12, 1, 10, tzinfo=ZoneInfo("Asia/Shanghai"))


@pytest.fixture
def setup(tmp_path):
    ledger = SharedAccountLedger(tmp_path / "seed.sqlite", "mock")
    ledger.initialize({"policy": 2000000}, 4000000, (), observed_at=STAMP.timestamp(), trading_enabled=True)
    ledger.enable_shared_strategy("policy", ["510300.SH"], {}, [], "test activation")
    broker = SimpleNamespace(
        account_id="mock",
        get_positions=lambda: [{"account_id": "mock", "stock_code": CODE, "volume": 112300,
                                "can_use_volume": 112300}],
        query_orders=lambda *_: [{"stock_code": CODE, "order_id": "9", "order_status": 56,
                                   "side": "BUY", "traded_volume": 112300}],
        query_trades=lambda: [{"stock_code": CODE, "order_id": "9", "traded_id": "8", "side": "BUY",
                              "traded_time": STAMP.timestamp(), "traded_volume": 112300,
                              "traded_amount": 49524.30, "traded_price": 0.441}],
        get_divid_factors=lambda _: {"index": [], "columns": [], "rows": [], "count": 0},
    )
    return ledger, broker, SharedOrderCoordinator(ledger, broker=broker, adopters=frozenset({"policy"}),
                                                    market_clock=lambda: STAMP)


def purchase(*, historical=False):
    return {"quantity": 112300, "source": "statement" if historical else "today",
            "trade_day": "20261130" if historical else DAY,
            "cost_cents": 4952430 if historical else None,
            "statement_ref": "柜台对账凭证-112300" if historical else ""}


@pytest.mark.parametrize("historical", [False, True])
def test_preview_adoption_and_idempotence_leave_cash_and_native_orders_untouched(setup, historical):
    ledger, broker, gateway = setup
    if historical:
        broker.query_orders = lambda *_: []
        broker.query_trades = lambda: []
    requested = purchase(historical=historical)
    initial_cash = ledger.view("policy")["accounting_cash"]
    preview = gateway.build_seed("policy", CODE, requested)
    assert preview["cost_cents"] == 4952430
    assert not any(r["security"] == CODE for r in ledger.view("policy")["positions"])
    for _ in range(2):
        assert gateway.build_seed("policy", CODE, requested, receipt_id=preview["receipt_id"],
                                  expected_cost_cents=4952430) == preview
    view = ledger.view("policy")
    assert view["accounting_cash"] == initial_cash
    pos = next(row for row in view["positions"] if row["security"] == CODE)
    assert pos["quantity"] == 112300 and pos["cost_amount"] == "49524.3"
    assert gateway.shared_build_state("policy", CODE) == {"quantity": 112300, "cost_cents": 4952430, "pending": False}
    with ledger.read_only() as db:
        assert db.execute("SELECT COUNT(*) FROM intents").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM transfers WHERE transfer_id LIKE 'build-seed:%'").fetchone()[0] == 1


def test_confirm_rejects_if_same_fill_ids_have_changed_cost(setup):
    ledger, broker, gateway = setup
    receipt = gateway.build_seed("policy", CODE, purchase())
    trades = broker.query_trades()
    trades[0]["traded_amount"] = 49524.31
    broker.query_trades = lambda: trades
    with pytest.raises(AccountBlocked, match="changed"):
        gateway.build_seed("policy", CODE, purchase(), receipt_id=receipt["receipt_id"],
                           expected_cost_cents=receipt["cost_cents"])
    assert not any(r["security"] == CODE for r in ledger.view("policy")["positions"])


def test_pending_native_order_and_inconsistent_whole_position_each_refuse(setup):
    _, broker, gateway = setup
    orders = broker.query_orders()
    orders[0]["order_status"] = 50
    broker.query_orders = lambda *_: orders
    with pytest.raises(AccountBlocked, match="in flight"):
        gateway.build_seed("policy", CODE, purchase())
    orders[0]["order_status"] = 56
    with pytest.raises(AccountBlocked, match="entire"):
        gateway.build_seed("policy", CODE, {**purchase(), "quantity": 112400})

def test_seed_gateway_routes_require_token_and_explicit_confirmation(setup, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from qmt_bridge.app.routers import api

    ledger, broker, gateway = setup
    monkeypatch.setattr(api, "qmt_service", broker)
    monkeypatch.setattr(api, "SharedOrderCoordinator", lambda *args, **kwargs: gateway)
    monkeypatch.setattr(api.settings, "SHARED_ACCOUNT_MODE", "enforced")
    monkeypatch.setattr(api.settings, "SHARED_ACCOUNT_DB", str(ledger.path))
    monkeypatch.setattr(api.settings, "SHARED_ACCOUNT_TOKENS", {"policy": "offline-test-token"})
    app = FastAPI()
    app.include_router(api.router)
    route = "/strategy-accounts/policy/build-seed"
    body = {"stock_code": CODE, **purchase()}
    h = {"X-Strategy-Token": "offline-test-token"}
    with TestClient(app) as client:
        assert client.post(route + "/preview", json=body).status_code == 403
        preview = client.post(route + "/preview", headers=h, json=body)
        assert preview.status_code == 200, preview.text
        assert not any(r["security"] == CODE for r in ledger.view("policy")["positions"])
        assert client.post(route, headers=h, json=body).status_code == 422
        result = client.post(route, headers=h, json={
            **body, "receipt_id": preview.json()["receipt_id"], "expected_cost_cents": 4952430,
        })
        assert result.status_code == 200, result.text
        assert result.json() == preview.json()

def test_confirm_refuses_broker_position_that_moves_while_reading_orders(setup):
    ledger, broker, gateway = setup
    receipt = gateway.build_seed("policy", CODE, purchase())
    rows = broker.get_positions()
    snapshots = iter([rows, [{**rows[0], "volume": 112400}]])
    broker.get_positions = lambda: next(snapshots)
    with pytest.raises(AccountBlocked, match="changed during verification"):
        gateway.build_seed("policy", CODE, purchase(), receipt_id=receipt["receipt_id"],
                           expected_cost_cents=receipt["cost_cents"])
    assert all(r["security"] != CODE for r in ledger.view("policy")["positions"])


def test_lost_confirmation_replays_original_receipt_across_restart_and_trading_day(setup):
    ledger, broker, gateway = setup
    receipt = gateway.build_seed("policy", CODE, purchase())
    kwargs = {"receipt_id": receipt["receipt_id"], "expected_cost_cents": receipt["cost_cents"]}
    gateway.build_seed("policy", CODE, purchase(), **kwargs)
    broker.query_trades = lambda: []
    broker.query_orders = lambda *_: []
    restarted = SharedOrderCoordinator(SharedAccountLedger(ledger.path, "mock"), broker=broker,
                                       adopters=frozenset({"policy"}),
                                       market_clock=lambda: STAMP.replace(day=2))
    assert restarted.build_seed("policy", CODE, purchase(), **kwargs) == receipt
    with ledger.read_only() as db:
        seeds = list(db.execute("SELECT * FROM transfers WHERE transfer_id LIKE 'build-seed:%'"))
        assert len(seeds) == 1


def test_build_state_detects_external_open_order_after_seed(setup):
    ledger, broker, gateway = setup
    receipt = gateway.build_seed("policy", CODE, purchase())
    gateway.build_seed("policy", CODE, purchase(), receipt_id=receipt["receipt_id"],
                       expected_cost_cents=receipt["cost_cents"])
    orders = broker.query_orders()
    orders.append({"stock_code": CODE, "order_id": "external-sell", "order_status": 50, "side": "SELL"})
    broker.query_orders = lambda *_: orders
    assert gateway.shared_build_state("policy", CODE)["pending"]
    assert not ledger.has_pending_execution()
