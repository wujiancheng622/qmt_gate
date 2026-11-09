"""Read-only operator page (/ops/): docs/analysis/gateway-dashboard-design-20261108.md, section 9.1.

Real temp ledgers driven through the real coordinator and the fake counter of test_shared_review_fixes; the page's
routes are mounted on a bare FastAPI app with QMT calls patched, so nothing reaches a live account.
"""
from pathlib import Path
from types import SimpleNamespace
import sqlite3
import tempfile
import time

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from qmt_bridge.app.core.config import settings
from qmt_bridge.app.routers import ops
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
                f"/api/v1/ops/orders/{intent}", "/api/v1/ops/trades", "/api/v1/ops/journal",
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


def test_can_trade_reports_the_first_failing_check(page, monkeypatch):
    monkeypatch.setattr(settings, "TRADING_ENABLED", False)
    monkeypatch.setattr(settings, "SHARED_ACCOUNT_ORDER_WRITES_ENABLED", False)
    ctrl = {"trading_enabled": True, "blocked": True}
    result = ops._trading(ctrl, (0, None, None))
    assert not result["can_trade"] and result["reason"].startswith("进程交易总闸")
    monkeypatch.setattr(settings, "TRADING_ENABLED", True)
    assert ops._trading(ctrl, (0, None, None))["reason"].startswith("共享账户下单写入关闭")
    monkeypatch.setattr(settings, "SHARED_ACCOUNT_ORDER_WRITES_ENABLED", True)
    assert ops._trading(ctrl, (0, None, None))["reason"] == "账本已锁定，所有策略无法下单"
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


def test_hk_positions_refuse_a_stock_answer_and_show_on_overview(page, monkeypatch):
    from qmt_bridge.app.services.qmt_handler import QMTService
    rows = {"HUGANGTONG": [{"stock_code": "00981.HK", "volume": 1500, "can_use_volume": 1500,
                            "open_price": 40.0, "market_value": 58000.0}], "SHENGANGTONG": []}
    fake = SimpleNamespace(_uses_core_readonly=lambda: True,
                           _core_provider=SimpleNamespace(hk_accounts=(("HUGANGTONG", "h"), ("SHENGANGTONG", "s"))),
                           get_positions=lambda acct: rows["HUGANGTONG" if acct == "h" else "SHENGANGTONG"])
    assert [p["account_type"] for p in QMTService.get_hk_positions(fake)] == ["HUGANGTONG"]
    rows["SHENGANGTONG"] = [{"stock_code": "00700.SGT", "volume": 100, "can_use_volume": 100,
                             "open_price": 1.0, "market_value": 1.0}]  # trade side names the channel
    assert [p["stock_code"] for p in QMTService.get_hk_positions(fake)] == ["00981.HK", "00700.HK"]
    rows["SHENGANGTONG"] = [{"stock_code": "600036.SH", "volume": 1, "can_use_volume": 1,
                             "open_price": 1.0, "market_value": 1.0}]  # an old core answering as STOCK
    with pytest.raises(RuntimeError, match=r"\.SH code"):
        QMTService.get_hk_positions(fake)

    monkeypatch.setattr(qmt_service, "get_hk_positions", lambda: [{**rows["HUGANGTONG"][0], "account_type": "HUGANGTONG"}],
                        raising=False)
    hk = page.client.get("/api/v1/ops/overview").json()["hk"]
    assert hk["error"] is None and hk["positions"] == [
        {"security": "00981.HK", "quantity": 1500, "sellable": 1500, "market_value": "58000.0", "channel": "HUGANGTONG"}]
