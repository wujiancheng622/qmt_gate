"""Shared ETF order lifecycles through the real HTTP routes and a fake counter."""
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from decimal import Decimal
from functools import partial
from threading import Barrier
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_shared_review_fixes import ACCOUNT, Counter

from qmt_bridge.app.routers import api
from qmt_bridge.app.services.shared_account import OpeningHolding, SharedAccountLedger
from qmt_bridge.app.services.shared_execution import SharedOrderCoordinator

ETF = "510300.SH"
OTHER_ETF = "510500.SH"
TOKENS = {"v12": "offline-v12-strategy-token", "other": "offline-other-strategy-token"}


class SharedCounter(Counter):
    connected = True
    write_ready = True

    def __init__(self):
        super().__init__(3_000_000, {ETF: 1_000})
        self.available = {}
        self.position_override = None
        self.lose_next_ack = False
        self.cancels = []

    def get_positions(self):
        if self.position_override is not None:
            return self.position_override
        rows = super().get_positions()
        for row in rows:
            code = row["stock_code"]
            if code in self.available:
                row["can_use_volume"] = self.available[code]
        return rows

    def submit_order(self, request):
        order_id = super().submit_order(request)
        if self.lose_next_ack:
            self.lose_next_ack = False
            raise TimeoutError("counter accepted the order but the response was lost")
        return order_id

    def cancel_order(self, order_id):
        self.cancels.append(order_id)
        return 0  # Transport acknowledgment. Test advances the order to terminal separately.

    def partial_sale(self, quantity):
        order = self.orders[-1]
        assert order["side"] == "SELL" and 0 < quantity < order["order_volume"]
        code = order["stock_code"]
        gross = quantity * round(order["price"] * 100)
        order.update(traded_volume=quantity, order_status=55)
        self.trades.append({
            **{k: order[k] for k in ("order_id", "order_remark", "stock_code", "side", "order_type")},
            "traded_id": f"part-{order['order_id']}", "traded_time": int(time.time()),
            "traded_volume": quantity, "traded_price": order["price"],
            "traded_amount": gross / 100, "commission": 5,
        })
        self.pos[code] -= quantity
        self.cash += gross - 500


def build_shared_http(tmp_path, monkeypatch, tokens, *, security=ETF, asset_type="ETF", fee_rule=True):
    first, second = tokens
    book = SharedAccountLedger(tmp_path / "book.sqlite3", ACCOUNT)
    book.initialize({first: 1_000_000}, 3_000_000,
                    (OpeningHolding(security, first, 1_000, 1_000, asset_type),),
                    observed_at=time.time() - 1, trading_enabled=True)
    counter = SharedCounter()
    if security != ETF:
        counter.pos[security] = counter.pos.pop(ETF)
    book.enable_shared_strategy(
        first, [security], {security: {"quantity": 1_000, "cost_cents": 390_000, "source": "opening cost"}},
        counter.get_positions(), "test shared activation",
    )
    book.add_strategy(second, asset_type, 1_000_000, "test allocation", position_mode="shared")
    book.register_shared_security(OTHER_ETF, 0, "test independent instrument")
    monkeypatch.setattr(api, "qmt_service", counter)
    monkeypatch.setattr(api, "SharedOrderCoordinator", partial(
        SharedOrderCoordinator, require_market_session=False, fee_rule=fee_rule,
        market_clock=lambda: datetime.now(ZoneInfo("Asia/Shanghai")).replace(hour=10, minute=0),
    ))
    monkeypatch.setattr(api.settings, "SHARED_ACCOUNT_DB", str(book.path))
    monkeypatch.setattr(api.settings, "ACCOUNT_ID", ACCOUNT)
    monkeypatch.setattr(api.settings, "SHARED_ACCOUNT_TOKENS", tokens)
    monkeypatch.setattr(api.settings, "SHARED_ACCOUNT_MODE", "enforced")
    monkeypatch.setattr(api.settings, "SHARED_ACCOUNT_ORDER_WRITES_ENABLED", True)
    monkeypatch.setattr(api.settings, "TRADING_ENABLED", True)
    return book, counter


@pytest.fixture
def shared_http(tmp_path, monkeypatch):
    return build_shared_http(tmp_path, monkeypatch, TOKENS)


def gateway():
    # Only the HTTP router is mounted. Application startup cannot open a native connection.
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1")
    return TestClient(app)


def call(client, strategy, suffix="", *, method="GET", body=None, status=200):
    response = client.request(method, f"/api/v1/strategy-accounts/{strategy}{suffix}",
                              headers={"X-Strategy-Token": TOKENS[strategy]}, json=body)
    assert response.status_code == status, response.text
    return response.json()


def request(rid, quantity, *, side=24, code=ETF, price="4.00"):
    return {"request_id": rid, "volume": quantity, "direction": side,
            "stock_code": code, "limit_price": price, "fee_ceiling": "30"}


def submit(client, strategy, body, status=202):
    return call(client, strategy, "/orders", method="POST", body=body, status=status)


def refresh(client, strategy, intent_id, status=200):
    return call(client, strategy, f"/orders/{intent_id}/refresh", method="POST", status=status)


def new_second_holder(client, counter):
    order = submit(client, "other", request("opening", 1_000, side=23, price="4.10"))
    counter.fill(500)
    assert refresh(client, "other", order["intent_id"])["reason"] == "FINAL_FEE_RULE"


def test_order_queries_read_committed_state_while_another_connection_writes(shared_http):
    book, counter = shared_http
    with gateway() as client:
        intent = submit(client, "v12", request("sell-for-read", 100))["intent_id"]
        assert refresh(client, "v12", intent)["state"] == "ACTIVE"
        suffixes = ("/intents", f"/orders/{intent}", "/orders", "/events")
        expected = {suffix: call(client, "v12", suffix) for suffix in suffixes}
        assert expected["/intents"]["intents"][0]["intent_id"] == intent
        assert expected[f"/orders/{intent}"]["state"] == "ACTIVE"
        remark = expected[f"/orders/{intent}"]["order_remark"]
        event = {"type": "ORDER_UPDATE", "data": {"order_remark": remark}}

        with closing(sqlite3.connect(book.path, isolation_level=None)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("UPDATE intents SET state='UNKNOWN' WHERE intent_id=?", (intent,))
            for suffix, result in expected.items():
                assert call(client, "v12", suffix) == result
            call(client, "other", f"/orders/{intent}", status=404)
            assert api.event_for_strategy(book, "v12", event)
            assert not api.event_for_strategy(book, "other", event)
        assert len(counter.calls) == 1


def test_matching_account_snapshot_does_not_compete_for_the_ledger_writer(shared_http):
    book, counter = shared_http
    with gateway() as client, closing(sqlite3.connect(book.path, isolation_level=None)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE strategy_positions SET quantity=900 WHERE strategy_id='v12'")
        snapshot = call(client, "v12")
        position, = snapshot["positions"]
        assert (position["quantity"], position["sellable"], position["broker_quantity"]) == (1000, 1000, 1000)
        assert snapshot["blocked"] is False
        assert not counter.calls


def test_shared_partial_sell_cancel_waits_for_counter_and_keeps_costs_separate(shared_http):
    book, counter = shared_http
    with gateway() as client:
        new_second_holder(client, counter)
        counter.available[ETF] = 1_000
        v12 = call(client, "v12")
        other = call(client, "other")
        for view, cost in ((v12, 3900), (other, 4100)):
            row = view["positions"][0]
            assert row["quantity"] == row["sellable"] == 1_000
            assert row["account_quantity"] == row["broker_quantity"] == 2_000
            assert Decimal(row["cost_amount"]) == cost
            assert Decimal(view["market_value"]) == 4_000

        sale = submit(client, "v12", request("sell", 800))["intent_id"]
        counter.available[ETF] = 200
        assert call(client, "other")["positions"][0]["symbol_busy"] is True
        assert call(client, "other")["positions"][0]["sellable"] == 0
        other_request = request("blocked-sell", 600)
        refusal = submit(client, "other", other_request, 409)["detail"]
        assert refusal["submission_outcome"] == "NOT_SUBMITTED"
        assert refusal["reason"].startswith("SHARED_SYMBOL_BUSY")
        assert refresh(client, "other", sale, 409)["detail"] == "another strategy owns this order"
        call(client, "other", f"/orders/{sale}", status=404)
        call(client, "other", f"/orders/{sale}/cancel", method="POST", status=409)
        assert counter.cancels == []

        counter.partial_sale(400)
        # The second strategy must not publish a new NAV from skewed holdings.
        pending = call(client, "other", status=409)["detail"]
        assert pending == "pending snapshot quantity requires execution reconciliation before valuation"
        assert book.view("v12")["blocked"] is False
        assert refresh(client, "v12", sale)["filled"] == 400
        event = call(client, "v12", "/events")
        assert {(t["intent_id"], t["traded_volume"]) for t in event["trades"]} == {(sale, 400)}
        assert all(t["intent_id"] != sale for t in call(client, "other", "/events")["trades"])

        cancel = call(client, "v12", f"/orders/{sale}/cancel", method="POST")
        assert cancel["status"] == "CANCEL_PENDING" and cancel["confirmed"] is False
        assert counter.cancels == [counter.orders[-1]["order_id"]]
        assert book.view("other")["positions"][0]["account_sellable"] == 200
        counter.orders[-1]["order_status"] = 53
        counter.available[ETF] = 600
        counter.position_override = [{
            "account_id": ACCOUNT, "stock_code": ETF, "volume": 2_000,
            "can_use_volume": 600, "market_value": 8_000,
        }]
        assert refresh(client, "v12", sale)["reason"] == "BROKER_POSITION_PENDING"
        assert book.view("other")["positions"][0]["account_sellable"] == 200
        counter.position_override = None
        assert refresh(client, "v12", sale)["reason"] == "FINAL_FEE_RULE"
        assert refresh(client, "v12", sale)["reason"] == "ALREADY_SETTLED"

        again = submit(client, "other", other_request)
        assert again["submission_outcome"] == "NOT_SUBMITTED" and again["intent_id"] == refusal["intent_id"]
        assert len(counter.calls) == 2
        shortage = submit(client, "other", request("exceeds-pool", 700), 409)["detail"]
        assert shortage["reason"].startswith("SHARED_SELLABLE_INSUFFICIENT")
        oversell = submit(client, "other", request("exceeds-own", 1_100), 409)["detail"]
        assert oversell["reason"] == "strategy owned shares insufficient"

        second_sale = submit(client, "other", request("new-sell", 600))["intent_id"]
        counter.fill(500)
        counter.available[ETF] = 0
        assert refresh(client, "other", second_sale)["state"] == "DONE"
        a, b = call(client, "v12"), call(client, "other")
        assert Decimal(a["accounting_cash"]) == 11_595
        assert Decimal(b["accounting_cash"]) == 8_290
        assert [(r["quantity"], Decimal(r["cost_amount"])) for r in a["positions"]] == [(600, 2340)]
        assert [(r["quantity"], Decimal(r["cost_amount"])) for r in b["positions"]] == [(400, 1640)]
        for view in (a, b):
            row = view["positions"][0]
            assert row["broker_quantity"] == row["account_quantity"] == 1_000
            assert row["sellable"] == 0 and row["symbol_busy"] is False


def test_missing_ack_keeps_same_symbol_locked_across_gateway_recreation(shared_http):
    book, counter = shared_http
    first_request = request("same-id", 100, side=23)
    with gateway() as client:
        counter.lose_next_ack = True
        first = submit(client, "v12", first_request)
        assert first["status"] == "UNKNOWN" and "provisional_order_id" not in first
        intent_id = first["intent_id"]
        assert len(counter.calls) == 1
    with gateway() as client:
        replay = submit(client, "v12", first_request)
        assert replay["intent_id"] == intent_id and replay["sent_again"] is False
        refusal = submit(client, "other", first_request, 409)["detail"]
        assert refusal["intent_id"] != intent_id
        assert refusal["submission_outcome"] == "NOT_SUBMITTED"
        assert refusal["reason"].startswith("SHARED_SYMBOL_BUSY")
        assert len(counter.calls) == 1

        # An independent ETF can proceed while the first order remains unresolved.
        different = submit(client, "other", request("different-etf", 100, side=23, code=OTHER_ETF))
        assert different["intent_id"] != intent_id and len(counter.calls) == 2
        counter.fill(500)
        refresh(client, "other", different["intent_id"])
        assert call(client, "v12", "/intents")["intents"][0]["intent_id"] == intent_id

        counter.orders.reverse()
        counter.fill(500)
        counter.orders.reverse()
        result = refresh(client, "v12", intent_id)
        assert result["state"] == "DONE" and result["filled"] == 100
        assert submit(client, "v12", first_request)["intent_id"] == intent_id
        assert submit(client, "other", first_request)["status"] == "REJECTED"
        assert len(counter.calls) == 2
        a, b = book.view("v12"), book.view("other")
        assert Decimal(a["accounting_cash"]) == Decimal(b["accounting_cash"]) == 9_595
        assert {p["security"]: p["quantity"] for p in a["positions"]} == {ETF: 1_100}
        assert {p["security"]: p["quantity"] for p in b["positions"]} == {OTHER_ETF: 100}


def test_simultaneous_two_strategy_http_orders_dispatch_only_one(shared_http):
    book, counter = shared_http
    start = Barrier(2, timeout=5)
    body = request("race", 100, side=23)

    def post(strategy):
        with gateway() as client:
            start.wait()
            return client.post(f"/api/v1/strategy-accounts/{strategy}/orders",
                               headers={"X-Strategy-Token": TOKENS[strategy]}, json=body)

    with ThreadPoolExecutor(max_workers=2) as executor:
        replies = list(executor.map(post, TOKENS))
    assert sorted(r.status_code for r in replies) == [202, 409]
    refused = next(r.json()["detail"] for r in replies if r.status_code == 409)
    assert refused["submission_outcome"] == "NOT_SUBMITTED"
    assert refused["reason"].startswith("SHARED_SYMBOL_BUSY")
    assert len(counter.calls) == 1
    accepted = book.pending_intents(counter.calls[0].strategy_id)
    assert len(accepted) == 1 and accepted[0]["request_id"] == "race"


def test_shared_weighted_cost_rounds_per_sale_and_closes_to_zero(shared_http):
    book, counter = shared_http
    with gateway() as client:
        new_second_holder(client, counter)
        purchase = submit(client, "v12", request("add", 300, side=23, price="4.11"))["intent_id"]
        counter.fill(500)
        assert refresh(client, "v12", purchase)["state"] == "DONE"
        for qty, removed, left in ((100, 39_485, 473_815), (300, 118_454, 355_361), (900, 355_361, 0)):
            sale = submit(client, "v12", request(f"sell-{qty}", qty))["intent_id"]
            counter.fill(500)
            assert refresh(client, "v12", sale)["state"] == "DONE"
            with book.read_only() as db:
                assert db.execute("SELECT cost_removed_cents FROM fills WHERE intent_id=?",
                                  (sale,)).fetchone()[0] == removed
            view = call(client, "v12")
            assert Decimal(view["positions"][0]["cost_amount"]) * 100 == left

        a, b = call(client, "v12"), call(client, "other")
        assert a["positions"][0]["quantity"] == 0
        assert Decimal(a["accounting_cash"]) == 13_947
        assert b["positions"][0]["quantity"] == b["positions"][0]["broker_quantity"] == 1_000
        assert Decimal(b["positions"][0]["cost_amount"]) == 4_100
        assert Decimal(b["accounting_cash"]) == 5_895


def test_registered_etf_stays_shared_after_both_strategies_close(shared_http, monkeypatch):
    book, counter = shared_http
    book.add_strategy("policy", "STOCK", 100_000, "test allocation", position_mode="exclusive")
    monkeypatch.setattr(api.settings, "SHARED_ACCOUNT_TOKENS", {**TOKENS, "policy": "offline-policy-token"})

    def buy(client, strategy, request_id, price):
        order = submit(client, strategy, request(request_id, 100, side=23, code=OTHER_ETF, price=price))
        counter.available[OTHER_ETF] = 0  # Same-day shares are not yet sellable at the counter.
        counter.fill()
        assert refresh(client, strategy, order["intent_id"])["state"] == "DONE"
        row, = [p for p in call(client, strategy)["positions"] if p["security"] == OTHER_ETF]
        assert row["quantity"] == 100 and row["sellable"] == 0
        assert Decimal(row["cost_amount"]) == 100 * Decimal(price)

    with gateway() as client:
        buy(client, "v12", "first-buy", "4.00")
        buy(client, "other", "first-buy", "4.10")
        for strategy in TOKENS:
            shortage = submit(client, strategy, request("sell-today", 100, code=OTHER_ETF), 409)["detail"]
            assert shortage["reason"].startswith("SHARED_SELLABLE_INSUFFICIENT")
            assert shortage["submission_outcome"] == "NOT_SUBMITTED"
        assert len(counter.calls) == 2

        # After the counter makes the shares sellable, each owner can close only its own lot.
        counter.available[OTHER_ETF] = 200
        for strategy, remaining in (("v12", 100), ("other", 0)):
            order = submit(client, strategy, request("close", 100, code=OTHER_ETF))
            counter.fill()
            counter.available[OTHER_ETF] = remaining
            assert refresh(client, strategy, order["intent_id"])["state"] == "DONE"
            row, = [p for p in call(client, strategy)["positions"] if p["security"] == OTHER_ETF]
            assert (row["quantity"], Decimal(row["cost_amount"])) == (0, 0)
            assert row["account_quantity"] == row["broker_quantity"] == remaining

    # A new app instance must keep the now-flat security's registration and block exclusive entry.
    with gateway() as client:
        refusal = client.post(
            "/api/v1/strategy-accounts/policy/orders", headers={"X-Strategy-Token": "offline-policy-token"},
            json=request("claim-flat", 100, side=23, code=OTHER_ETF),
        )
        detail = refusal.json()["detail"]
        assert refusal.status_code == 409 and detail["submission_outcome"] == "NOT_SUBMITTED"
        assert detail["reason"].startswith("POSITION_MODE_CONFLICT")
        assert len(counter.calls) == 4
        buy(client, "other", "reopen", "4.20")
        assert not book.view("other")["blocked"]


def test_confirmed_shared_discrepancy_halts_another_etf_without_reassigning_shares(shared_http):
    book, counter = shared_http
    with gateway() as client:
        new_second_holder(client, counter)
        counter.pos[ETF] += 100  # No working order could explain this external change.
        error = call(client, "v12", status=409)["detail"]
        assert error == "broker/strategy owned shares differ; manual reconciliation needed"
        refusal = submit(client, "other", request("different", 100, side=23, code=OTHER_ETF), 409)
        assert refusal["detail"]["submission_outcome"] == "NOT_SUBMITTED"
        assert len(counter.calls) == 1
        for sid in ("v12", "other"):
            view = book.view(sid)
            assert view["blocked"] is True
            position = view["positions"][0]
            assert position["quantity"] == 1_000 and position["account_quantity"] == 2_000
            assert position["blocked"] is True


@pytest.fixture
def stock_http(tmp_path, monkeypatch):
    code = "601288.SH"
    monkeypatch.setitem(TOKENS, "policy", TOKENS["v12"])
    tokens = {sid: TOKENS[sid] for sid in ("policy", "other")}

    def make(fee_rule=True):
        book, counter = build_shared_http(tmp_path, monkeypatch, tokens, security=code,
                                          asset_type="STOCK", fee_rule=fee_rule)
        return book, counter, code

    return make


def test_shared_stock_orders_reconcile_through_strategy_http(stock_http):
    _, counter, code = stock_http()
    with gateway() as client:
        order = submit(client, "other", request("stock-opening", 500, side=23, code=code))
        counter.fill(500)
        assert refresh(client, "other", order["intent_id"])["reason"] == "FINAL_FEE_RULE"
        owner = call(client, "policy")["positions"][0]
        newcomer = call(client, "other")["positions"][0]
        assert (owner["quantity"], newcomer["quantity"]) == (1000, 500)
        assert owner["broker_quantity"] == newcomer["broker_quantity"] == 1500
        sale = submit(client, "other", request("stock-sale", 100, code=code))
        counter.fill(100)
        assert refresh(client, "other", sale["intent_id"])["reason"] == "FINAL_FEE_RULE"
        assert call(client, "other")["positions"][0]["quantity"] == 400
        assert call(client, "policy")["positions"][0]["quantity"] == 1000



def test_stock_factor_failure_proves_nothing_sent_and_can_retry(stock_http, monkeypatch):
    _, counter, code = stock_http()
    real_factors = counter.get_divid_factors
    seen = []

    def incomplete(selected):
        seen.append(selected)
        return {"columns":[],"rows":[],"index":["20261130"]}

    monkeypatch.setattr(counter,"get_divid_factors",incomplete)
    with gateway() as client:
        bad = request("missing-factors",100,side=23,code=code)
        decision = submit(client,"other",bad,status=409)["detail"]
        assert decision["submission_outcome"] == "NOT_SUBMITTED"
        assert "corporate-action data unavailable" in decision["reason"]
        assert seen == [code]
        assert not counter.calls
        monkeypatch.setattr(counter,"get_divid_factors",real_factors)
        assert submit(client,"other",bad)["intent_id"] == decision["intent_id"]
        submit(client,"other",request("new-id",100,side=23,code=code))
        assert len(counter.calls) == 1


def test_corporate_action_between_reservation_and_dispatch_refuses_before_send(stock_http, monkeypatch):
    _, counter, code = stock_http()
    original_claim = SharedAccountLedger.claim_dispatch

    def delayed_corporate_action(ledger, intent_id, **kwargs):
        today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
        record_date = (today - timedelta(days=1)).strftime("%Y%m%d")
        result = ledger.record_corporate_action(
            code, today.strftime("%Y%m%d"), record_date, Decimal("0"), Decimal("0.10"), Decimal("0"),
            source="QMT_FACTOR", evidence="A shared stock factor arrives after reservation", cash_mode="receivable",
        )
        assert result["state"] == "MANUAL"
        return original_claim(ledger, intent_id, **kwargs)

    monkeypatch.setattr(SharedAccountLedger, "claim_dispatch", delayed_corporate_action)
    with gateway() as client:
        running = call(client, "policy")
        sell = request("sell-during-factor-scan", 100, code=code)
        denial = submit(client, "policy", sell, status=409)["detail"]
        assert denial["submission_outcome"] == "NOT_SUBMITTED"
        assert "corporate action requires reconciliation" in denial["reason"]
        assert not counter.calls
        after = call(client, "policy")
        assert after["accounting_cash"] == running["accounting_cash"]
        assert after["positions"][0]["quantity"] == running["positions"][0]["quantity"]
        assert after["positions"][0]["sellable"] == 0
        replay = submit(client, "policy", sell)
        assert replay["intent_id"] == denial["intent_id"] and replay["submission_outcome"] == "NOT_SUBMITTED"


def test_parallel_stock_orders_and_ack_loss_are_isolated_across_gateway_recreation(stock_http):
    book, counter, code = stock_http()
    counter.lose_next_ack = True
    ready = Barrier(2,timeout=5)
    order = request("race",100,side=23,code=code)

    def submit_parallel(sid):
        with gateway() as client:
            ready.wait()
            return client.post(f"/api/v1/strategy-accounts/{sid}/orders",
                               headers={"X-Strategy-Token":TOKENS[sid]},json=order)

    with ThreadPoolExecutor(max_workers=2) as executor:
        pairs = list(zip(("policy","other"),executor.map(submit_parallel,("policy","other"))))
    assert sorted(result.status_code for _,result in pairs) == [202,409]
    winner,reply = next((sid,r.json()) for sid,r in pairs if r.status_code == 202)
    loser,refusal = next((sid,r.json()["detail"]) for sid,r in pairs if r.status_code == 409)
    assert reply["status"] == "UNKNOWN"
    assert refusal["reason"].startswith("SHARED_SYMBOL_BUSY")
    assert len(counter.calls) == 1
    with gateway() as client:
        assert submit(client,winner,order)["intent_id"] == reply["intent_id"]
        counter.fill(500)
        assert refresh(client,winner,reply["intent_id"])["state"] == "DONE"
        assert not book.pending_intents(winner)
        later = submit(client,loser,request("later",100,side=23,code=code))
        assert later["intent_id"] != refusal["intent_id"]
        counter.fill(500)
        assert refresh(client,loser,later["intent_id"])["state"] == "DONE"
        assert [call(client,sid)["positions"][0]["quantity"] for sid in ("policy","other")] == [1100,100]
        assert len(counter.calls) == 2


def test_shared_stock_native_commission_alone_does_not_finalize_sell_tax_and_fees(stock_http):
    book, counter, code = stock_http(fee_rule=False)
    with gateway() as client:
        buy = submit(client,"other",request("buy",100,side=23,code=code))
        counter.fill(500)
        refresh(client,"other",buy["intent_id"])
        book.settle(buy["intent_id"],500)
        sale = submit(client,"other",request("sell",100,code=code))
        counter.fill(500)
        status = refresh(client,"other",sale["intent_id"])
        assert status["reason"] == "STOCK_SELL_FEE_RESERVED"
        assert not status["fees_confirmed"]
        assert Decimal(book.view("other")["reserved_sale_fees"]) > 0


def test_stock_terminal_refresh_refuses_duplicate_native_position_rows(stock_http):
    _, counter, code = stock_http()
    with gateway() as client:
        order = submit(client,"other",request("buy",100,side=23,code=code))
        counter.fill(500)
        native, = counter.get_positions()
        counter.position_override = [native,dict(native)]
        conflict = refresh(client,"other",order["intent_id"],status=409)
        assert "invalid broker position" in conflict["detail"]
        counter.position_override = None
        assert refresh(client,"other",order["intent_id"])["state"] == "DONE"
