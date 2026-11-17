"""Run two shared ETF clients against the real routes and an offline counter.

Run from the project root:
    .venv/Scripts/python.exe tests/demo_shared_etf_contention.py --rounds 10
"""
import argparse
import logging
import socket
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from conftest import pytest_configure
from pytest import MonkeyPatch

TOKENS = {"demo_a": "local-demo-a-shared-token", "demo_b": "local-demo-b-shared-token"}


@dataclass
class DemoStrategy:
    id: str
    client: object

    def call(self, method, path="", *, body=None):
        return self.client.request(method, f"/api/v1/strategy-accounts/{self.id}{path}",
                                   headers={"X-Strategy-Token": TOKENS[self.id]}, json=body)

    def submit(self, body):
        return self.call("POST", "/orders", body=body)

    def refresh(self, intent_id):
        return checked(self.call("POST", f"/orders/{intent_id}/refresh"))

    def cancel(self, intent_id):
        return checked(self.call("POST", f"/orders/{intent_id}/cancel"))

    def account(self):
        return checked(self.call("GET"))


def checked(response, status=200):
    if response.status_code != status:
        raise AssertionError(f"Expected HTTP {status}, got {response.status_code}: {response.text}")
    return response.json()


def compete(strategies, body, counter):
    start = Barrier(2, timeout=5)
    sent = len(counter.calls)

    def send(strategy):
        start.wait()
        return strategy.submit(body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(send, strategies))
    assert sorted(reply.status_code for reply in replies) == [202, 409]
    accepted = next(i for i, reply in enumerate(replies) if reply.status_code == 202)
    rejected = 1 - accepted
    outcome = checked(replies[rejected], 409)["detail"]
    assert outcome["submission_outcome"] == "NOT_SUBMITTED"
    assert outcome["request_id"] == body["request_id"]
    assert outcome["reason"].startswith("SHARED_SYMBOL_BUSY")
    assert len(counter.calls) == sent + 1 and counter.calls[-1].strategy_id == strategies[accepted].id
    return strategies[accepted], strategies[rejected], checked(replies[accepted], 202), outcome


def position(strategy):
    view = strategy.account()
    row, = view["positions"]
    return row["quantity"], Decimal(row["cost_amount"]), Decimal(view["accounting_cash"])


def expect_sale(before, after, quantity):
    held, cost, cash = before
    removed = (cost * quantity / held).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    assert after == (held - quantity, cost - removed, cash + 4 * quantity - 5)


def run_round(root, number, monkeypatch):
    from test_shared_multi_strategy_http import ETF, build_shared_http, gateway, request

    book, counter = build_shared_http(root, monkeypatch, TOKENS)
    with gateway() as first, gateway() as second:
        a, b = DemoStrategy("demo_a", first), DemoStrategy("demo_b", second)
        strategies = (a, b)
        opening = checked(b.submit(request("seed", 1000, side=23, price="4.10")), 202)
        counter.fill()
        assert b.refresh(opening["intent_id"])["state"] == "DONE"
        assert position(a) == (1000, Decimal(3900), Decimal(10000))
        assert position(b) == (1000, Decimal(4100), Decimal(5895))
        initial = {strategy.id: position(strategy) for strategy in strategies}

        counter.lose_next_ack = True
        buy_request = request("race-buy", 100, side=23)
        buyer, buy_waiting, buy, _ = compete(strategies, buy_request, counter)
        assert buy["status"] == "UNKNOWN" and "provisional_order_id" not in buy
        replay = checked(buyer.submit(buy_request), 202)
        assert replay["intent_id"] == buy["intent_id"] and replay["sent_again"] is False
        assert len(counter.calls) == 2 and position(buyer) == initial[buyer.id]
        counter.fill()
        assert buyer.refresh(buy["intent_id"])["state"] == "DONE"
        q, cost, cash = initial[buyer.id]
        assert position(buyer) == (q + 100, cost + 400, cash - 405)
        assert position(buy_waiting) == initial[buy_waiting.id]

        before_sale = {strategy.id: position(strategy) for strategy in strategies}
        counter.available[ETF] = 600
        sell_request = request("race-sell", 600)
        seller, waiting, sale, rejection = compete(strategies, sell_request, counter)
        counter.available[ETF] = 0
        counter.partial_sale(200)
        assert checked(waiting.call("GET"), 409)["detail"].startswith("pending snapshot quantity")
        observed = seller.refresh(sale["intent_id"])
        assert observed["state"] == "ACTIVE" and observed["filled"] == 200
        cancel = seller.cancel(sale["intent_id"])
        assert cancel["status"] == "CANCEL_PENDING" and cancel["confirmed"] is False
        assert waiting.account()["positions"][0]["sellable"] == 0
        assert counter.cancels == [counter.orders[-1]["order_id"]]
        counter.orders[-1]["order_status"] = 53
        counter.available[ETF] = 400
        assert seller.refresh(sale["intent_id"])["state"] == "DONE"
        assert seller.refresh(sale["intent_id"])["reason"] == "ALREADY_SETTLED"
        assert waiting.account()["positions"][0]["sellable"] == 400
        replay = checked(waiting.submit(sell_request), 202)
        assert replay["submission_outcome"] == "NOT_SUBMITTED" and replay["intent_id"] == rejection["intent_id"]
        assert len(counter.calls) == 3

        use_released = checked(waiting.submit(request("use-released-allowance", 400)), 202)
        counter.fill()
        counter.available[ETF] = 0
        assert waiting.refresh(use_released["intent_id"])["state"] == "DONE"
        final = {strategy.id: position(strategy) for strategy in strategies}
        expect_sale(before_sale[seller.id], final[seller.id], 200)
        expect_sale(before_sale[waiting.id], final[waiting.id], 400)
        for strategy in strategies:
            row, = strategy.account()["positions"]
            assert row["account_quantity"] == row["broker_quantity"] == 1500
            assert row["sellable"] == 0 and row["symbol_busy"] is False
            assert book.pending_intents(strategy.id) == []
        assert len(counter.calls) == 4
        balances = ", ".join(f"{sid}: qty={qty}, cost={cost:.2f}, cash={cash:.2f}"
                             for sid, (qty, cost, cash) in final.items())
        print(f"{number:02d} buy={buyer.id}, sell={seller.id}, released=400, "
              f"broker shares=1500, pending=0 | {balances}", flush=True)
        return buyer.id, seller.id


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be positive")

    def deny_network(*args, **kwargs):
        raise AssertionError("Demo uses in-process HTTP only")

    pytest_configure()
    logging.getLogger("httpx").setLevel(logging.WARNING)
    winners = {strategy: [0, 0] for strategy in TOKENS}
    for number in range(1, args.rounds + 1):
        with TemporaryDirectory(prefix="shared-etf-demo-") as folder, MonkeyPatch.context() as monkeypatch:
            monkeypatch.setattr(socket, "create_connection", deny_network)
            buyer, seller = run_round(Path(folder), number, monkeypatch)
        winners[buyer][0] += 1
        winners[seller][1] += 1
    print(f"PASS: {args.rounds} offline rounds, {args.rounds * 2} concurrent races, winners (buy/sell): {winners}")


if __name__ == "__main__":
    main()
