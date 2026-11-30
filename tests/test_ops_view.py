"""Read-only operator page (/ops/): docs/analysis/gateway-dashboard-design-20261108.md, section 9.1.

Real temp ledgers driven through the real coordinator and the fake counter of test_shared_review_fixes; the page's
routes are mounted on a bare FastAPI app with QMT calls patched, so nothing reaches a live account.
"""
import csv
from decimal import Decimal
from io import StringIO
import json
from pathlib import Path
from types import SimpleNamespace
import sqlite3
import tempfile
import time

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from qmt_bridge.app.core.config import settings
from qmt_bridge.app.routers import api, ops
from qmt_bridge.app.services import ops_activity, ops_view
from qmt_bridge.app.services.qmt_handler import qmt_service
from qmt_bridge.app.services.shared_account import OpeningHolding, SharedAccountLedger
from qmt_bridge.app.services.shared_execution import SharedOrderCoordinator
from test_shared_review_fixes import ACCOUNT, Counter, order

TOKEN = "secret-token-value-for-test"


@pytest.fixture()
def page(monkeypatch):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "ledger.sqlite"
        ledger = SharedAccountLedger(path, ACCOUNT)
        ledger.initialize({"policy": 10_000_000, "etf_r5": 5_000_000}, 50_000_000,
                          (OpeningHolding("600036.SH", "policy", 1000, 1000),
                           OpeningHolding("510300.SH", "etf_r5", 0, 0, "ETF"),
                           OpeningHolding("513300.SH", "UNASSIGNED", 500, 500, "ETF")),
                          observed_at=time.time() - 1)
        ledger.set_trading(True)
        counter = Counter(50_000_000, {"600036.SH": 1000, "513300.SH": 500, "00981.HK": 2000})
        gw = SharedOrderCoordinator(ledger, broker=counter, require_market_session=False, fee_rule=True,
                                    ca_cash_mode="credit")
        calls = {"positions": 0}

        def positions():
            calls["positions"] += 1
            return counter.get_positions()

        monkeypatch.setattr(settings, "SHARED_ACCOUNT_DB", str(path))
        monkeypatch.setattr(settings, "ACCOUNT_ID", ACCOUNT)
        monkeypatch.setattr(settings, "SHARED_ACCOUNT_TOKENS", {"policy": TOKEN})
        monkeypatch.setattr(settings, "SHARED_ACCOUNT_MODE", "enforced")
        monkeypatch.setattr(qmt_service, "connected", True, raising=False)
        monkeypatch.setattr(qmt_service, "write_ready", True, raising=False)
        monkeypatch.setattr(qmt_service, "get_positions", positions, raising=False)
        monkeypatch.setattr(qmt_service, "get_assets", lambda: SimpleNamespace(
            cash=counter.cash / 100, market_value=6000.0, total_asset=counter.cash / 100 + 6000), raising=False)
        monkeypatch.setattr(qmt_service, "query_orders", counter.query_orders, raising=False)
        monkeypatch.setattr(qmt_service, "get_trading_calendar", counter.get_trading_calendar, raising=False)
        monkeypatch.setattr(qmt_service, "get_instrument_detail", lambda c: {"InstrumentName": "名" + c[:3]},
                            raising=False)
        monkeypatch.setattr(ops, "_cache", ops._BrokerCache())
        app = FastAPI()
        app.include_router(api.router, prefix="/api/v1")
        app.include_router(ops.router, prefix="/api/v1/ops")
        app.include_router(ops.page_router)
        with TestClient(app) as client:
            yield SimpleNamespace(client=client, ledger=ledger, counter=counter, gw=gw, path=path, calls=calls)


def test_cash_split_matches_what_the_strategy_itself_sees(page):
    page.gw.submit("policy", order("buy-1", "601988.SH", 1000, 23, "4.00"))       # working buy: reserve held
    sold = page.gw.submit("policy", order("sell-1", "600036.SH", 400, 24, "4.00"))["intent_id"]
    page.counter.fill(500)
    page.gw.refresh("policy", sold)                                                 # closed sale, fee pending
    with page.ledger.read_only() as db:
        rows = {s["strategy_id"]: s for s in ops_view.strategies(db, ops_view.today())}
    for sid in ("policy", "etf_r5"):
        view = page.ledger.view(sid)
        for key in ("accounting_cash", "reserved_cash", "reserved_sale_fees", "reserved_buy_fees",
                    "unsettled_sale_proceeds", "available_cash", "dividend_receivable"):
            assert rows[sid][key] == view[key], (sid, key)
    assert rows["policy"]["working_orders"] >= 1


def test_every_endpoint_leaves_the_ledger_file_untouched(page):
    page.gw.submit("policy", order("buy-1", "601988.SH", 1000, 23, "4.00"))
    before = page.path.read_bytes()
    intent = page.client.get("/api/v1/ops/orders").json()["orders"][0]["intent_id"]
    for url in ("/api/v1/ops/overview", "/api/v1/ops/strategies/policy", "/api/v1/ops/orders?status=open",
                f"/api/v1/ops/orders/{intent}", "/api/v1/ops/trades", "/api/v1/ops/trades.csv", "/api/v1/ops/journal",
                "/api/v1/ops/reconcile", "/ops/"):
        assert page.client.get(url).status_code == 200, url
    assert page.path.read_bytes() == before


def test_read_only_connection_cannot_write(page):
    with pytest.raises(sqlite3.OperationalError):
        with page.ledger.read_only() as db:
            db.execute("UPDATE strategies SET cash_cents=0")


def test_only_get_routes():
    methods = {m for r in ops.router.routes + ops.page_router.routes for m in r.methods}
    assert methods <= {"GET", "HEAD"}


def test_fill_slippage_uses_submit_price_or_optional_strategy_reference(page, monkeypatch):
    monkeypatch.setattr(api, "SharedOrderCoordinator", lambda *a, **kw: page.gw)
    monkeypatch.setattr(settings, "SHARED_ACCOUNT_ORDER_WRITES_ENABLED", True)
    monkeypatch.setattr(settings, "TRADING_ENABLED", True)
    url = "/api/v1/strategy-accounts/policy/orders"
    headers = {"X-Strategy-Token": TOKEN}
    body = {"request_id": "＝1+2", "stock_code": "600036.SH", "volume": 200,
            "direction": 24, "limit_price": "4.00", "fee_ceiling": "30", "reference_price": "4.10"}
    invalid = page.client.post(url, json={**body, "reference_price": "NaN"}, headers=headers)
    assert invalid.status_code == 422, invalid.text
    sale = page.client.post(url, json=body, headers=headers)
    assert sale.status_code == 202, sale.text
    intent = sale.json()["intent_id"]
    replay = page.client.post(url, json={**body, "reference_price": "4.1000"}, headers=headers)
    assert replay.json()["intent_id"] == intent
    changed = page.client.post(url, json={**body, "reference_price": "4.11"}, headers=headers)
    assert changed.status_code == 409, changed.text
    assert [req.price for req in page.counter.calls] == [4.0]

    buy = page.gw.submit("etf_r5", order("buy-limit", "510300.SH", 100, 23, "4.005"))["intent_id"]
    legacy = page.gw.submit("policy", order("buy-old", "601988.SH", 100, 23, "4"))["intent_id"]
    today = ops_view.today()
    for iid, broker_order, prices in zip((intent, buy, legacy), page.counter.orders,
                                          (("4.05", "4.12"), ("4.003",), ())):
        oid = broker_order["order_id"]
        page.ledger.bind_child(iid, today, "SH", oid, broker_order["order_volume"])
        fills = [{**broker_order, "traded_id": f"{oid}-{n}", "traded_time": int(time.time()),
                  "traded_volume": 100, "traded_price": price, "traded_amount": str(Decimal(price) * 100),
                  "commission": "0.50"} for n, price in enumerate(prices)]
        page.ledger.record_broker_fills(iid, fills)
        page.ledger.record_broker_fills(iid, fills)  # The same broker observations produce no duplicate rows.
    page.ledger.fill(today, "SH", page.counter.orders[-1]["order_id"], "legacy-fill", 100, 39900)

    result = page.client.get("/api/v1/ops/trades").json()
    assert result["csv_available"] and result["total"] == 4
    rows = {r["broker_trade_id"]: r for r in result["trades"]}
    losing_sale, winning_sale = rows["701-0"], rows["701-1"]
    assert losing_sale["reference_price_source"] == "strategy_reference"
    assert losing_sale["request_id"] == body["request_id"]
    assert losing_sale["submitted_price_delta"] == "0.05"
    assert losing_sale["price_delta"] == "-0.05"
    assert (losing_sale["slippage_bps"], losing_sale["slippage_amount"]) == ("121.9512", "5.00")
    assert (winning_sale["slippage_bps"], winning_sale["slippage_amount"]) == ("-48.7805", "-2.00")
    assert rows["702-0"]["execution_price"] == "4.003"
    assert rows["702-0"]["reference_price_source"] == "submitted_price"
    assert rows["702-0"]["slippage_amount"] == "-0.20"
    assert rows["legacy-fill"]["execution_price_source"] == "amount_per_unit"
    assert rows["legacy-fill"]["execution_price"] == "3.99"
    assert page.client.get(f"/api/v1/ops/orders/{intent}").json()["fills"][0]["slippage_amount"] == "5.00"

    before = page.path.read_bytes()
    query = "strategy=policy&side=SELL&security=600036&limit=1&offset=1"
    paged = page.client.get(f"/api/v1/ops/trades?{query}").json()
    assert paged["total"] == 2 and len(paged["trades"]) == 1
    export = page.client.get(f"/api/v1/ops/trades.csv?{query}")
    assert export.status_code == 200 and export.headers["cache-control"] == "no-store"
    assert export.content.startswith(b"\xef\xbb\xbf")
    exported = list(csv.DictReader(StringIO(export.content.decode("utf-8-sig"))))
    assert {r["broker_trade_id"]: r["slippage_amount"] for r in exported} == {"701-0": "5.00", "701-1": "-2.00"}
    assert {r["request_id"] for r in exported} == {"'" + body["request_id"]}
    assert ACCOUNT not in export.text and TOKEN not in export.text
    assert page.path.read_bytes() == before


def test_trades_without_confirmed_submission_price_do_not_use_reserve_price(page):
    today = ops_view.today()
    for iid, security, market, reference in (("market", "601988.SH", True, None),
                                             ("old", "601398.SH", False, None),
                                             ("with-plan", "601288.SH", True, "4")):
        payload = [security, 100, 23, "0", "0", "30", ""]
        if reference:
            payload.append(reference)
        page.ledger.reserve("policy", iid, security, "BUY", 100, 450, 500, intent_id=iid,
                            trade_day=today, submission=json.dumps(payload) if market else None, broker_held=0)
        assert page.ledger.claim_dispatch(iid)
        page.ledger.bind_child(iid, today, "SH", iid, 100)
        page.ledger.fill(today, "SH", iid, iid, 100, 40100)
    rows = {row["intent_id"]: row for row in page.client.get("/api/v1/ops/trades").json()["trades"]}
    assert len(rows) == 3
    for row in (rows["market"], rows["old"]):
        assert row["execution_price"] == "4.01"
        assert row["submitted_price"] is None and row["reference_price"] is None
        assert row["slippage_amount"] is None and row["slippage_bps"] is None
    planned = rows["with-plan"]
    assert planned["submitted_price"] is None and planned["reference_price"] == "4"
    assert planned["slippage_amount"] == "1.00" and planned["slippage_bps"] == "25.0000"


def test_trades_exclude_voided_fills_but_preserve_order_history(page):
    voided = page.gw.submit("policy", order("voided", "601988.SH", 100, 23, "4"))["intent_id"]
    page.counter.fill()
    page.gw.refresh("policy", voided)
    kept = page.gw.submit("policy", order("kept", "601398.SH", 100, 23, "4"))["intent_id"]
    page.counter.fill()
    page.gw.refresh("policy", kept)
    assert page.client.get("/api/v1/ops/trades").json()["total"] == 2

    restored_positions = [p for p in page.counter.get_positions() if p["stock_code"] != "601988.SH"]
    page.ledger.void_lost_orders([voided], "test counter restored without the first order", restored_positions)
    trades = page.client.get("/api/v1/ops/trades").json()
    assert trades["total"] == trades["summary"][0]["count"] == 1
    assert trades["summary"][0]["buy_amount"] == "400"
    assert [row["intent_id"] for row in trades["trades"]] == [kept]
    exported = page.client.get("/api/v1/ops/trades.csv").content.decode("utf-8-sig")
    assert [row["intent_id"] for row in csv.DictReader(StringIO(exported))] == [kept]
    detail = page.client.get(f"/api/v1/ops/orders/{voided}").json()
    assert detail["fill_label"] == "原成交已冲回"
    assert detail["fills"][0]["execution_price"] == "4"
    assert detail["fills"][0]["slippage_bps"] is None
    with page.ledger.read_only() as db:
        strategy = next(s for s in ops_view.strategies(db, ops_view.today()) if s["strategy_id"] == "policy")
    assert strategy["fills_today"] == 1


@pytest.mark.parametrize("age,ask,ask_size,status,mid_cost,last_cost", [
    (0, 4.01, 500, "two_sided", "1.00", "0.50"),
    (30, 4.01, 500, "stale", None, None),
    (0, 4.01, 0, "incomplete_book", None, "0.50"),
    (0, 3.98, 500, "crossed_book", None, "0.50"),
])
def test_pretrade_snapshot_survives_replay_and_reaches_csv(page, monkeypatch, age, ask, ask_size,
                                                          status, mid_cost, last_cost):
    quote = {"time": int((time.time() - age) * 1000), "stockStatus": 3, "openInt": 13,
             "bidPrice": [3.9900000000000002], "askPrice": [ask], "lastPrice": 4.005000000000001,
             "bidVol": [521], "askVol": [ask_size]}
    reads = []

    def get_tick(code):
        reads.append(code)
        return quote

    monkeypatch.setattr(page.gw, "require_market_session", True)
    monkeypatch.setattr(page.gw, "_require_session", page.gw.market_clock)
    monkeypatch.setattr(page.counter, "get_tick_data", get_tick)
    requests = [order("buy-snapshot", "510300.SH", 100, 23, "0"),
                order("sell-snapshot", "600036.SH", 100, 24, "3.99")]
    intents = [page.gw.submit(strategy, request)["intent_id"]
               for strategy, request in zip(("etf_r5", "policy"), requests)]
    quote["lastPrice"] = 4.25
    assert page.gw.submit("etf_r5", requests[0])["intent_id"] == intents[0]
    assert reads == ["510300.SH", "600036.SH"]
    assert [(r.price, r.volume) for r in page.counter.calls] == [(0.0, 100), (3.99, 100)]

    today = ops_view.today()
    for intent, broker_order, price in zip(intents, page.counter.orders, ("4.01", "3.99")):
        oid = broker_order["order_id"]
        page.ledger.bind_child(intent, today, "SH", oid, 100)
        page.ledger.record_broker_fills(intent, [{**broker_order, "traded_id": oid,
                                                 "traded_time": int(time.time()), "traded_volume": 100,
                                                 "traded_price": price, "traded_amount": str(Decimal(price) * 100)}])
    rows = {r["side"]: r for r in page.client.get("/api/v1/ops/trades").json()["trades"]}
    for row in rows.values():
        assert row["quote_bid1"] == "3.99" and row["quote_last"] == "4.005"
        assert row["quote_status"] == status
        assert row["quote_ask1_volume"] == str(ask_size)
        assert row["quote_mid_slippage_amount"] == mid_cost
    buy, sell = rows["BUY"], rows["SELL"]
    assert buy["submitted_price"] is None and buy["order_price_mode"] == "peer"
    assert sell["order_price_mode"] == "limit"
    assert buy["quote_last_slippage_amount"] == (None if last_cost is None else "0.500")
    assert sell["quote_last_slippage_amount"] == (None if last_cost is None else "1.500")
    assert buy["quote_opposite_price"] == ("4.01" if status in ("two_sided", "stale") else None)
    assert sell["quote_opposite_slippage_amount"] == ("0.00" if status in ("two_sided", "incomplete_book") else None)
    exported = page.client.get("/api/v1/ops/trades.csv?side=BUY").content.decode("utf-8-sig")
    csv_row, = csv.DictReader(StringIO(exported))
    assert csv_row["quote_mid_slippage_amount"] == (mid_cost or "")
    assert csv_row["quote_last"] == "4.005"
    assert csv_row["quote_status"] == status and csv_row["order_price_mode"] == "peer"


@pytest.mark.parametrize("dispatch, status, amount", [
    ("1000", "two_sided", "0.0250"),
    ("1010", "two_sided", "0.0250"),
    ("1010.001", "stale", None),
    ("999.999", "invalid_time", None),
])
def test_pretrade_quote_freshness_boundary(dispatch, status, amount):
    quote = {"tick_time": "1000", "dispatch_time": dispatch, "bid1": 4.182, "ask1": 4.183,
             "bid1_volume": 400, "ask1_volume": 500, "last": 4.183}
    fill = ops_view._fill_prices({"quantity": 50, "amount_cents": 20915}, {"traded_price": 4.183},
                                None, "BUY", quote)
    assert fill["quote_status"] == status
    assert fill["quote_mid_slippage_amount"] == amount


def test_pretrade_quote_survives_lost_ack_and_reload_with_exact_partial_fill_cost(page, monkeypatch):
    security, strategy = "510300.SH", "etf_r5"
    quote = {"time": int(time.time() * 1000), "stockStatus": 3, "openInt": 13,
             "bidPrice": [4.182], "askPrice": [4.183], "bidVol": [85], "askVol": [20], "lastPrice": 4.183}
    monkeypatch.setattr(page.gw, "require_market_session", True)
    monkeypatch.setattr(page.gw, "_require_session", page.gw.market_clock)
    monkeypatch.setattr(page.counter, "get_tick_data", lambda code: quote)
    submit_once = page.counter.submit_order

    def lose_ack(request):
        submit_once(request)
        raise TimeoutError("fake counter accepted without an acknowledgement")

    monkeypatch.setattr(page.counter, "submit_order", lose_ack)
    request = order("snapshot-lost-ack", security, 100, 23, "0")
    result = page.gw.submit(strategy, request)
    intent = result["intent_id"]
    assert result["status"] == "UNKNOWN" and "provisional_order_id" not in result

    def must_not_read_another_quote(code):
        pytest.fail("recovery must reuse the original quote")

    monkeypatch.setattr(page.counter, "get_tick_data", must_not_read_another_quote)
    resumed = SharedOrderCoordinator(SharedAccountLedger(page.path, ACCOUNT), broker=page.counter, fee_rule=True)
    assert resumed.submit(strategy, request)["intent_id"] == intent
    assert len(page.counter.calls) == 1
    counter_order = page.counter.orders[0]
    for number, price in enumerate(("4.183", "4.184"), start=1):
        page.counter.trades.append({**counter_order, "traded_id": str(number), "traded_price": price,
                                    "traded_volume": 50, "traded_time": int(time.time()),
                                    "traded_amount": str(Decimal(price) * 50), "commission": "0.10"})
        page.counter.pos[security] = number * 50
        counter_order.update(traded_volume=number * 50, order_status=55 if number == 1 else 56)
        result = resumed.refresh(strategy, intent)
        assert result["filled"] == number * 50
    assert result["state"] == "DONE"
    assert resumed.refresh(strategy, intent)["reason"] == "ALREADY_SETTLED"

    csv_data = page.client.get("/api/v1/ops/trades.csv?strategy=etf_r5").content.decode("utf-8-sig")
    rows = list(csv.DictReader(StringIO(csv_data)))
    assert len(rows) == 2 and {r["broker_trade_id"] for r in rows} == {"1", "2"}
    assert {r["quote_tick_time"] for r in rows} == {str(Decimal(quote["time"]) / 1000)}
    assert {r["quote_mid"] for r in rows} == {"4.1825"}
    assert sum(Decimal(r["quote_mid_slippage_amount"]) for r in rows) == Decimal("0.10")
    assert sum(Decimal(r["quote_opposite_slippage_amount"]) for r in rows) == Decimal("0.05")
    detail = page.client.get(f"/api/v1/ops/orders/{intent}").json()
    assert {r["quote_mid_slippage_amount"] for r in detail["fills"]} == {"0.0250", "0.0750"}


def test_trades_default_window_uses_matching_days_before_end_date(page):
    for day in ("20261110", "20261111", "20261112", "20261113", "20261116", "20261117"):
        security = f"6019{day[-2:]}.SH"
        page.ledger.reserve("policy", day, security, "BUY", 100, 400, 500, intent_id=day,
                            trade_day=day, broker_held=0)
        assert page.ledger.claim_dispatch(day)
        page.ledger.bind_child(day, day, "SH", day, 100)
        page.ledger.fill(day, "SH", day, day, 100, 40000)

    assert page.client.get("/api/v1/ops/trades").json()["total"] == 5
    for query in ("day_to=20261110", "security=601910"):
        result = page.client.get(f"/api/v1/ops/trades?{query}").json()
        assert result["day_from"] == "20261110" and result["total"] == 1
        assert result["trades"][0]["trade_day"] == "20261110"
        csv_data = page.client.get(f"/api/v1/ops/trades.csv?{query}").content.decode("utf-8-sig")
        assert [row["trade_day"] for row in csv.DictReader(StringIO(csv_data))] == ["20261110"]


def test_responses_carry_no_account_id_or_token(page):
    sold = page.gw.submit("policy", order("sell-1", "600036.SH", 400, 24, "4.00"))["intent_id"]
    page.counter.fill(500)
    page.gw.refresh("policy", sold)
    for url in ("/api/v1/ops/overview", "/api/v1/ops/strategies/policy", f"/api/v1/ops/orders/{sold}",
                "/api/v1/ops/trades", "/api/v1/ops/reconcile"):
        text = page.client.get(url).text
        assert ACCOUNT not in text and TOKEN not in text and "account_id" not in text, url


def test_other_hosts_are_refused():
    with pytest.raises(HTTPException) as refused:
        ops._local_only(SimpleNamespace(client=SimpleNamespace(host="192.168.1.20")))
    assert refused.value.status_code == 403
    ops._local_only(SimpleNamespace(client=SimpleNamespace(host="127.0.0.1")))


@pytest.mark.parametrize("state,filled,body,statuses,by_hand,expected", [
    ("DONE", 0, {"local_rejection": "operator closed unsent order: checked"}, [], None, "人工确认未发出"),
    ("DONE", 0, {"local_rejection": "account not ready"}, [], None, "网关拒绝（未发出）"),
    ("DONE", 0, {}, [54], "void-lost", "柜台丢单，已人工冲回"),
    ("DONE", 0, {}, [54], "expire", "隔日未了结，已人工关闭"),
    ("DONE", 100, {}, [56], None, "全部成交"),
    ("DONE", 40, {}, [53], None, "部分成交后撤单"),
    ("DONE", 0, {}, [57], None, "柜台废单"),
    ("DONE", 0, {}, [54], None, "已撤单，零成交"),
    ("ACTIVE", 0, {}, [50], None, ""),
])
def test_order_result(state, filled, body, statuses, by_hand, expected):
    row = {"state": state, "filled": filled, "quantity": 100}
    assert ops_view.order_result(row, body, statuses, by_hand) == expected


def test_broker_down_still_shows_the_ledger(page, monkeypatch):
    def down():
        raise RuntimeError("QMT not connected")
    monkeypatch.setattr(qmt_service, "get_positions", down, raising=False)
    data = page.client.get("/api/v1/ops/overview").json()
    assert data["positions_info"]["error"]
    policy = next(s for s in data["strategies"] if s["strategy_id"] == "policy")
    assert policy["accounting_cash"] == "100000" and policy["market_value"] is None


def test_broker_queries_are_cached(page):
    page.client.get("/api/v1/ops/overview")
    page.client.get("/api/v1/ops/overview")
    page.client.get("/api/v1/ops/strategies/policy")
    assert page.calls["positions"] == 1


def test_activity_counts_only_configured_strategies():
    ops_activity.record_http("/api/v1/strategy-accounts/zz_test/events", "GET", 200, {"zz_test": "t"})
    ops_activity.record_http("/api/v1/strategy-accounts/zz_test/orders/abc/refresh", "POST", 403, {"zz_test": "t"})
    ops_activity.record_http("/api/v1/strategy-accounts/zz_unknown/events", "GET", 200, {"zz_test": "t"})
    ops_activity.record_http("/api/v1/assets", "GET", 200, {"zz_test": "t"})
    snap = ops_activity.snapshot()
    assert "zz_unknown" not in snap
    assert snap["zz_test"]["calls_today"] >= 2 and snap["zz_test"]["client_errors_today"] >= 1
    assert snap["zz_test"]["last_call"] == "POST refresh"
    day, now = ops_view.today(), time.time()
    assert ops_view.activity_state("zz_test", {"zz_test"}, snap["zz_test"], None, day, now) == "ONLINE"
    assert ops_view.activity_state("zz_test", {"zz_test"}, {"last_seen": now - 600, "ws": 0}, None, day, now) \
        == "ACTIVE_TODAY"
    assert ops_view.activity_state("zz_test", {"zz_test"}, None, None, day, now) == "IDLE"
    assert ops_view.activity_state("zz_test", set(), snap["zz_test"], None, day, now) == "NOT_CONNECTED"


HEALTHY = {"connected": True, "write_ready": True, "reason": "", "last_ping": 0, "at": 0}


def test_can_trade_reports_the_first_failing_check(page, monkeypatch):
    monkeypatch.setattr(settings, "TRADING_ENABLED", False)
    monkeypatch.setattr(settings, "SHARED_ACCOUNT_ORDER_WRITES_ENABLED", False)
    ctrl = {"trading_enabled": True, "blocked": True}
    result = ops._trading(ctrl, (0, None, None), HEALTHY)
    assert not result["can_trade"] and result["reason"].startswith("进程交易总闸")
    monkeypatch.setattr(settings, "TRADING_ENABLED", True)
    assert ops._trading(ctrl, (0, None, None), HEALTHY)["reason"].startswith("共享账户下单写入关闭")
    monkeypatch.setattr(settings, "SHARED_ACCOUNT_ORDER_WRITES_ENABLED", True)
    assert ops._trading(ctrl, (0, None, None), HEALTHY)["reason"] == "账本已锁定，所有策略无法下单"
    assert ops_view.can_trade([(True, "a"), (False, "b"), (False, "c")]) == (False, "b")


def test_reverse_repo_valued_at_face_and_pledge_twin_hidden():
    broker = [{"stock_code": "204001.SH", "volume": 1450, "market_value": 1667.5},
              {"stock_code": "131810.SZ", "volume": 10, "market_value": 15.0},
              {"stock_code": "888880.SH", "volume": 1450, "market_value": 1450.0},
              {"stock_code": "513300.SH", "volume": 100, "market_value": 257.8}]
    rows = {u["security"]: u for u in ops_view.unowned_with_broker([], [], broker)}
    assert set(rows) == {"204001.SH", "131810.SZ", "513300.SH"}
    assert rows["204001.SH"]["market_value"] == "145000" and rows["204001.SH"]["repo"]
    assert rows["131810.SZ"]["market_value"] == "1000"
    assert rows["513300.SH"]["market_value"] == "257.8" and not rows["513300.SH"]["repo"]
    items = ops_view.pending_items(ctrl={"blocked": False}, trading={"can_trade": True, "in_session": False},
                                   strategy_rows=[], configured=set(), recon=None, ca=[], unowned=list(rows.values()))
    assert [i["text"] for i in items if i["level"] == "gray"] == ["有 1 只不归策略管的持仓"]


def test_positions_hide_empty_rows_and_merge_unowned_holdings(page):
    data = page.client.get("/api/v1/ops/overview").json()
    r5 = next(s for s in data["strategies"] if s["strategy_id"] == "etf_r5")
    assert r5["positions"] == [] and r5["held_count"] == 0            # 510300 at 0 shares is not shown
    unowned = {u["security"]: u["registered"] for u in data["unowned"]}
    assert unowned == {"513300.SH": True, "00981.HK": False}
    page.gw.submit("etf_r5", order("r5-buy", "510300.SH", 1000, 23, "4.00"))  # working buy on the empty row
    r5 = next(s for s in page.client.get("/api/v1/ops/strategies/etf_r5").json()["strategy"]["positions"]
              if s["security"] == "510300.SH")
    assert r5["kind"] == "OCCUPIED" and "未了结委托" in r5["reason"]


def test_reconcile_marks_a_share_difference(page):
    page.counter.pos["600036.SH"] = 900                               # sold by hand at the counter
    rows = {r["security"]: r for r in page.client.get("/api/v1/ops/reconcile").json()["positions"]}
    assert rows["600036.SH"]["verdict"] == "有差额" and rows["600036.SH"]["diff"] == -100
    assert rows["513300.SH"]["verdict"] == "不归策略（不比较）"


def test_retired_strategy_leaves_overview_but_stays_in_journal(page):
    page.ledger.retire_strategy("etf_r5", "test identity retired")
    data = page.client.get("/api/v1/ops/overview").json()
    assert [s["strategy_id"] for s in data["strategies"]] == ["policy"]
    items = page.client.get("/api/v1/ops/journal?kind=retire").json()["items"]
    assert [(i["source"], i["destination"], i["amount"], i["kind_label"]) for i in items] == [
        ("etf_r5", "UNALLOCATED", "50000", "策略清退，现金退回未分配")]


def _hk_fake(rows):
    from qmt_bridge.app.services.qmt_handler import QMTService

    def positions(account):
        value = rows["HUGANGTONG" if account == "h" else "SHENGANGTONG"]
        if isinstance(value, Exception):
            raise value
        return value
    fake = SimpleNamespace(_uses_core_readonly=lambda: True, get_positions=positions,
                           _core_provider=SimpleNamespace(hk_accounts=(("HUGANGTONG", "h"), ("SHENGANGTONG", "s"))))
    return lambda: QMTService.get_hk_positions(fake)


def test_hk_channels_are_read_apart_and_refuse_a_stock_answer(page, monkeypatch):
    smic = {"stock_code": "00981.HGT", "volume": 1500, "can_use_volume": 1500, "open_price": 40.0,
            "market_value": 69060.0}
    rows = {"HUGANGTONG": [smic], "SHENGANGTONG": []}
    read = _hk_fake(rows)
    got = read()
    assert [(p["stock_code"], p["raw_code"]) for p in got["HUGANGTONG"]["rows"]] == [("00981.HK", "00981.HGT")]
    assert got["SHENGANGTONG"]["rows"] == []
    rows["SHENGANGTONG"] = [{"stock_code": "600036.SH", "volume": 1, "can_use_volume": 1, "open_price": 1.0,
                             "market_value": 1.0}]                     # an old core answering as the stock account
    got = read()
    assert "非港股代码" in got["SHENGANGTONG"]["error"] and got["HUGANGTONG"]["rows"]
    rows["SHENGANGTONG"] = TimeoutError("named pipe rpc timeout")
    monkeypatch.setattr(qmt_service, "get_hk_positions", read, raising=False)
    hk = page.client.get("/api/v1/ops/overview").json()["hk"]
    assert hk["error"] is None and [(p["security"], p["channel"]) for p in hk["positions"]] == [("00981.HK",
                                                                                                "HUGANGTONG")]
    assert [(c["channel"], c["status"]) for c in hk["channels"]] == [("HUGANGTONG", "ok"), ("SHENGANGTONG", "error")]
    assert hk["channels"][1]["error"] == "查询超时"
    rows.update(HUGANGTONG=[], SHENGANGTONG=[])
    ops._cache.values.pop("hk_positions")
    hk = page.client.get("/api/v1/ops/overview").json()["hk"]
    assert hk["positions"] == [] and [c["status"] for c in hk["channels"]] == ["empty", "empty"]


def _intent(path, intent_id, state, body="{}", ack=None, day="20261109"):
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO intents(intent_id,strategy_id,request_id,request_body,security,side,quantity,"
                   "price_cap_cents,fee_cap_cents,remaining_reserve,state,day,created_at,order_remark,provisional_ack)"
                   " VALUES(?,'policy',?,?,'600036.SH','SELL',100,400,500,0,?,?,?,?,?)",
                   (intent_id, "req-" + intent_id, body, state, day, time.time(), "remark-" + intent_id, ack))
    db.close()


def test_order_dispatch_states_never_claim_unsent_without_proof(page):
    acked = page.gw.submit("policy", order("ack-1", "600036.SH", 100, 24, "4.00"))["intent_id"]
    detail = page.client.get(f"/api/v1/ops/orders/{acked}").json()
    assert detail["state"] == "UNKNOWN" and not detail["children"] and detail["dispatch"] == "ACK_ONLY"
    assert "临时回执" in detail["dispatch_label"] and "勿重发" in detail["dispatch_label"]
    assert detail["fill_label"] == "尚无已确认成交"
    listed = next(o for o in page.client.get("/api/v1/ops/orders?status=open").json()["orders"]
                  if o["intent_id"] == acked)
    assert listed["dispatch_label"] == detail["dispatch_label"]
    page.counter.fill(500)
    page.gw.refresh("policy", acked)
    done = page.client.get(f"/api/v1/ops/orders/{acked}").json()
    assert done["dispatch"] == "CHILDREN" and done["dispatch_label"].startswith("已有柜台子单 1 笔")
    _intent(page.path, "prep-1", "PREPARED")
    _intent(page.path, "rej-1", "DONE", '{"local_rejection": "price outside the daily limit"}')
    _intent(page.path, "disp-1", "DISPATCHING")
    labels = {i: page.client.get(f"/api/v1/ops/orders/{i}").json()["dispatch_label"]
              for i in ("prep-1", "rej-1", "disp-1")}
    assert labels == {"prep-1": "已登记，采样时尚未派发", "rej-1": "确认未发出（网关拒绝）",
                      "disp-1": "发送中，待核，勿重发"}


def test_open_orders_have_no_five_day_floor(page):
    _intent(page.path, "old-unknown", "UNKNOWN", day="20261012")
    for n, day in enumerate(["20261013", "20261014", "20261015", "20261016", "20261019"]):
        _intent(page.path, f"done-{n}", "DONE", day=day)
    assert page.client.get("/api/v1/ops/strategies/policy").json()["strategy"]["working_orders"] == 1
    open_orders = page.client.get("/api/v1/ops/orders?strategy=policy&status=open").json()
    assert open_orders["total"] == 1 and open_orders["day_from"] is None
    assert page.client.get("/api/v1/ops/orders?strategy=policy").json()["day_from"] == "20261013"


def _trade_on(monkeypatch):
    monkeypatch.setattr(settings, "TRADING_ENABLED", True)
    monkeypatch.setattr(settings, "SHARED_ACCOUNT_ORDER_WRITES_ENABLED", True)
    monkeypatch.setattr(ops_view, "in_session", lambda now=None: True)


def test_unverified_trading_day_is_never_green_and_retried_within_a_minute(page, monkeypatch):
    _trade_on(monkeypatch)

    def no_calendar(*_):
        raise RuntimeError("calendar unavailable")
    monkeypatch.setattr(qmt_service, "get_trading_calendar", no_calendar)
    trading = page.client.get("/api/v1/ops/overview").json()["trading"]
    assert trading["trading_day"] is None and not trading["can_trade"]
    assert trading["reason"].startswith("交易日未核实")
    monkeypatch.setattr(qmt_service, "get_trading_calendar", lambda m, s, e: [s])
    key = "calendar:" + ops_view.today()
    hit = ops._cache.values[key]
    ops._cache.values[key] = (hit[0] - ops.CALENDAR_ERROR_TTL - 1,) + hit[1:]
    trading = page.client.get("/api/v1/ops/overview").json()["trading"]
    assert trading["trading_day"] is True and trading["can_trade"]


def test_header_and_can_trade_come_from_one_reading(page, monkeypatch):
    _trade_on(monkeypatch)
    monkeypatch.setattr(qmt_service, "get_trading_calendar", lambda m, s, e: [s])
    monkeypatch.setattr(qmt_service, "_start_reconnect", lambda: None, raising=False)
    monkeypatch.setattr(qmt_service, "events", SimpleNamespace(publish=lambda e: None), raising=False)
    monkeypatch.setattr(qmt_service, "_update_write_ready", lambda: setattr(qmt_service, "write_ready", False),
                        raising=False)

    def dropped():
        raise ConnectionError("pipe dropped while reading")      # a real disconnect: the global handler runs
    monkeypatch.setattr(qmt_service, "get_hk_positions", dropped, raising=False)
    data = page.client.get("/api/v1/ops/overview").json()
    assert data["meta"]["connected"] is False
    assert data["trading"]["checks"][0]["ok"] is False and not data["trading"]["can_trade"]


def _sell_400_booked(page):
    page.client.get("/api/v1/ops/overview")                                # caches the broker at 1,000
    sold = page.gw.submit("policy", order("sell-400", "600036.SH", 400, 24, "4.00"))["intent_id"]
    page.counter.fill(500)
    page.gw.refresh("policy", sold)                                        # both sides are now 600
    assert page.counter.pos["600036.SH"] == 600


def test_cached_broker_older_than_the_ledger_is_rechecked_not_red(page, monkeypatch):
    _trade_on(monkeypatch)  # Keep the unrelated trading-status alert independent of the real clock.
    _sell_400_booked(page)
    row = next(r for r in page.client.get("/api/v1/ops/reconcile").json()["positions"]
               if r["security"] == "600036.SH")
    assert (row["broker_quantity"], row["ledger_quantity"], row["verdict"]) == (600, 600, "一致")
    assert not any(p["level"] == "red" for p in page.client.get("/api/v1/ops/overview").json()["pending"])


def test_unrecheckable_difference_is_pending_not_red(page):
    _sell_400_booked(page)
    ops._cache.recheck_next = time.time() + 100                            # just rechecked: throttled
    data = page.client.get("/api/v1/ops/reconcile").json()
    row = next(r for r in data["positions"] if r["security"] == "600036.SH")
    assert row["verdict"] == "待复核" and data["positions_info"]["recheck"] == "throttled"
    overview = page.client.get("/api/v1/ops/overview").json()
    assert [p["level"] for p in overview["pending"] if p["security"] == "600036.SH"] == ["yellow"]
    assert next(s for s in overview["strategies"] if s["strategy_id"] == "policy")["mismatch_pending"]


def test_stable_difference_is_red_after_one_forced_read(page):
    page.counter.pos["600036.SH"] = 550
    data = page.client.get("/api/v1/ops/reconcile").json()
    rows = {r["security"]: r for r in data["positions"]}
    assert rows["600036.SH"]["verdict"] == "有差额" and data["positions_info"]["recheck"] == "stable"
    assert page.calls["positions"] == 2                                    # the cached read plus one forced read
    again = page.client.get("/api/v1/ops/overview").json()                 # same sample, same ledger: no third read
    assert page.calls["positions"] == 2 and [p["level"] for p in again["pending"]
                                             if p["security"] == "600036.SH"] == ["red"]


def test_hand_buy_on_an_empty_row_is_a_suspected_manual_holding(page):
    page.counter.pos["510300.SH"] = 200                                    # etf_r5 owns an empty 510300 row
    data = page.client.get("/api/v1/ops/overview").json()
    pending = [u for u in data["unowned"] if u.get("pending")]
    assert [(u["security"], u["owner_hint"], u["quantity"]) for u in pending] == [("510300.SH", "etf_r5", 200)]
    assert data["account"]["unowned_count"] == 2 and data["account"]["unowned_pending"] == 1
    assert [p["level"] for p in data["pending"] if p["security"] == "510300.SH"] == ["yellow"]
    row = next(r for r in page.client.get("/api/v1/ops/reconcile").json()["positions"]
               if r["security"] == "510300.SH")
    assert row["verdict"] == ops_view.MANUAL_VERDICT


def test_missing_valuation_gives_no_complete_total(page):
    page.counter.pos.pop("600036.SH")
    policy = page.client.get("/api/v1/ops/strategies/policy").json()["strategy"]
    assert policy["market_value"] is None and policy["equity"] is None
    assert policy["valuation"] == {"held": 1, "valued": 0, "partial": "0"}


def test_broker_failure_labels_ledger_quantities_and_unknown_value(page, monkeypatch):
    def down():
        raise RuntimeError("QMT not connected")
    monkeypatch.setattr(qmt_service, "get_positions", down, raising=False)
    data = page.client.get("/api/v1/ops/overview").json()
    assert [(u["security"], u["source"]) for u in data["unowned"]] == [("513300.SH", "ledger")]
    assert data["account"]["unowned_value"] is None and data["account"]["repo_value"] is None


def test_nonfinite_assets_keep_the_overview_up(page, monkeypatch):
    monkeypatch.setattr(qmt_service, "get_assets",
                        lambda: SimpleNamespace(cash=100.0, market_value=float("nan"), total_asset=150.0))
    response = page.client.get("/api/v1/ops/overview")
    assert response.status_code == 200
    account = response.json()["account"]
    assert account["assets"] is None and "非有限" in account["assets_error"]


def test_retirement_and_operator_returns_do_not_move_the_cash_difference(page):
    before = page.client.get("/api/v1/ops/reconcile").json()["cash"]
    cents = page.ledger.retire_strategy("etf_r5", "test identity retired")
    after = page.client.get("/api/v1/ops/reconcile").json()["cash"]
    assert cents and before["broker_cash"] == after["broker_cash"] and before["diff"] == after["diff"]
    assert Decimal(before["pool_net"]) - Decimal(after["pool_net"]) == Decimal(cents) / 100


def _drift_script():
    import importlib.util
    spec = importlib.util.spec_from_file_location("cash_drift_report", Path(__file__).resolve().parents[1]
                                                  / "scripts" / "cash_drift_report.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_drift_report_uses_the_same_pool_rule_and_starts_a_new_baseline(page, monkeypatch, tmp_path):
    script = _drift_script()
    assert script.POOL_FLOWS == ops_view.POOL_FLOWS
    history = tmp_path / "history.json"
    history.write_text('{"sim": [{"at": "2026-11-09 13:01", "diff": "1.00", "change": null}]}', encoding="utf-8")
    monkeypatch.setattr(script, "HISTORY", history)
    monkeypatch.setattr(script, "GATEWAYS", {"sim": ("模拟盘", 8001, page.path, None)})

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b'{"cash": 500000.0}'
    monkeypatch.setattr(script.urllib.request, "urlopen", lambda *a, **k: Answer())
    script.main()
    page.ledger.retire_strategy("etf_r5", "test identity retired")
    script.main()
    rows = __import__("json").loads(history.read_text(encoding="utf-8"))["sim"]
    assert [r.get("formula") for r in rows] == [None, 2, 2]
    assert rows[1]["change"] is None and Decimal(rows[2]["change"]) == 0      # new baseline, then no jump


def test_a_failed_call_does_not_make_a_strategy_online():
    ops_activity.record_http("/api/v1/strategy-accounts/zz_badtoken/events", "GET", 403, {"zz_badtoken": "t"})
    act = ops_activity.snapshot()["zz_badtoken"]
    assert act["last_seen"] is None and act["calls_today"] == 1 and act["client_errors_today"] == 1
    assert ops_view.activity_state("zz_badtoken", {"zz_badtoken"}, act, None, ops_view.today()) == "IDLE"


def test_working_broker_orders_are_owned_by_order_id_and_unknown_side_stays_unknown(page):
    iid = page.gw.submit("policy", order("own-1", "601988.SH", 100, 23, "4.00"))["intent_id"]
    page.gw.refresh("policy", iid)                                       # binds the child: same order id as the counter
    page.counter.orders.append({"order_id": "ext-1", "stock_code": "601000.SH", "order_status": 50,
                                "order_volume": 100, "traded_volume": 0, "side": "UNKNOWN", "price": 2,
                                "order_remark": ""})
    opened = {o["order_id"]: o for o in page.client.get("/api/v1/ops/reconcile").json()["open_orders"]}
    mine = next(o for o in opened.values() if o["stock_code"] == "601988.SH")
    assert (mine["owner"], mine["owner_basis"]) == ("policy", "child")
    assert (opened["ext-1"]["owner"], opened["ext-1"]["owner_basis"], opened["ext-1"]["side"]) == (None, "none",
                                                                                                   "UNKNOWN")


def test_same_total_with_different_sellable_is_noted_not_red(page, monkeypatch):
    rows = page.counter.get_positions()
    next(p for p in rows if p["stock_code"] == "600036.SH")["can_use_volume"] = 0
    monkeypatch.setattr(qmt_service, "get_positions", lambda: rows)
    row = next(r for r in page.client.get("/api/v1/ops/reconcile").json()["positions"]
               if r["security"] == "600036.SH")
    assert row["verdict"] == "一致" and "可卖数不同" in row["note"]
