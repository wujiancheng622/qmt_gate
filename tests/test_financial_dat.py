"""Financial statements read from QMT's local DAT files: versions, as-of view, missing values, damaged files.

Most files here are synthetic and follow the schema, so they test the reader's logic. test_real_records_* use records
cut from QMT's real files (tests/fixtures/financial, 2026-11-03) against Tushare's figures, so they also catch a wrong
field position in financial_schema.json.
"""

import asyncio
import datetime
import json
import os
import struct
import threading
import time
from pathlib import Path

import pytest
from fastapi import HTTPException

from qmt_bridge import financial_dat
from qmt_bridge.app.routers import api
from qmt_bridge.financial_dat import FinancialQueryError, FinancialStore, FinancialUnavailable, encode_result

DBL_MAX = 1.7976931348623157e308
BEIJING = datetime.timezone(datetime.timedelta(hours=8))
FIXTURES = Path(__file__).with_name("fixtures") / "financial"


def ms(day: str) -> int:
    d = datetime.datetime.strptime(day, "%Y%m%d").replace(tzinfo=BEIJING)
    return int(d.timestamp() * 1000)


def balance_record(period, announce, tot_assets=None, cap_stk=None):
    """7001: 158 slots; period@0, announce@1, tot_assets slot 75, cap_stk slot 101, padding fingerprint at 126/127."""
    raw = [struct.pack("<d", DBL_MAX)] * 158
    raw[0], raw[1] = struct.pack("<q", ms(period)), struct.pack("<q", ms(announce))
    raw[126], raw[127] = struct.pack("<q", 0x7FFFFFFF00000000), struct.pack("<q", 0x7FFFFFFF)
    if tot_assets is not None:
        raw[75] = struct.pack("<d", tot_assets)
    if cap_stk is not None:
        raw[101] = struct.pack("<d", cap_stk)
    return b"".join(raw)


def top10_record(announce, end, name, qty, ratio, rank):
    rec = bytearray(416)
    rec[0:8] = struct.pack("<q", ms(announce))
    rec[8:16] = struct.pack("<q", ms(end))
    rec[16:16 + len(name.encode())] = name.encode()
    rec[272:280] = struct.pack("<d", qty)
    rec[280:289] = "不变".encode()
    rec[304:312] = struct.pack("<d", ratio)
    rec[312:312 + len("流通A股".encode())] = "流通A股".encode()
    rec[412:416] = struct.pack("<i", rank)
    return bytes(rec)


@pytest.fixture(autouse=True)
def no_settle_wait(monkeypatch):
    monkeypatch.setattr(financial_dat, "_SETTLE_SECONDS", 0)


@pytest.fixture
def root(tmp_path):
    d = tmp_path / "SZ" / "86400"
    d.mkdir(parents=True)
    # one period reported three times (original, restated, restated again) plus a later period
    (d / "002269_7001.DAT").write_bytes(
        balance_record("20211231", "20220430", 100.0, 10.0)
        + balance_record("20211231", "20220829", 110.0, 10.0)
        + balance_record("20211231", "20230429", 120.0)
        + balance_record("20220331", "20220430", 130.0)
    )
    (d / "002269_7006.DAT").write_bytes(
        top10_record("20220430", "20220331", "Alpha Holding", 500.0, 50.0, 1)
        + top10_record("20220430", "20220331", "Beta Fund", 100.0, 10.0, 2)
    )
    return tmp_path


def rows(result, table):
    t = result["tables"][table]
    return [dict(zip(t["columns"], r)) for r in t["rows"]]


def test_all_versions_and_latest_with_announce_dates(root):
    store = FinancialStore(str(root))
    allv = rows(store.query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets"], "20211231", "20211231", versions="all"),
                "ASHAREBALANCESHEET")
    assert [(r["announce"], r["version"], r["n_versions"], r["first_announce"], r["tot_assets"]) for r in allv] == [
        (20220430, 1, 3, 20220430, 100.0), (20220829, 2, 3, 20220430, 110.0), (20230429, 3, 3, 20220430, 120.0)]
    latest = rows(store.query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets"], "20211231", "20211231"),
                  "ASHAREBALANCESHEET")
    assert [(r["announce"], r["first_announce"], r["tot_assets"]) for r in latest] == [(20230429, 20220430, 120.0)]


def test_as_of_only_sees_versions_announced_by_that_day(root):
    store = FinancialStore(str(root))

    def at(day):
        res = store.query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets"], as_of=day)
        return [(r["period"], r["announce"], r["version"], r["n_versions"], r["tot_assets"]) for r in rows(res, "ASHAREBALANCESHEET")]

    assert at("20220429") == []
    assert at("20220430") == [(20211231, 20220430, 1, 1, 100.0), (20220331, 20220430, 1, 1, 130.0)]
    # version numbers count only what is visible on that day
    assert at("20220830") == [(20211231, 20220829, 2, 2, 110.0), (20220331, 20220430, 1, 1, 130.0)]
    assert at("20231231") == [(20211231, 20230429, 3, 3, 120.0), (20220331, 20220430, 1, 1, 130.0)]


def test_real_records_match_tushare_and_restore_what_was_known(monkeypatch):
    """Real QMT records (600519, 601398) against official Tushare figures; the 2022 balance sheet was restated."""
    store = FinancialStore(str(FIXTURES))
    monkeypatch.setattr(store, "status", lambda: {"possibly_downloading": False})

    def one(table, fields, period, **kw):
        got = rows(store.query(["600519.SH"], [table], fields, period, period, **kw), table)
        assert len(got) == 1, got
        return got[0]

    inc = one("ASHAREINCOME", ["revenue_inc", "net_profit_excl_min_int_inc"], "20231231")
    # revenue_inc is operating revenue (Tushare revenue), not total revenue (total_revenue adds interest income)
    assert (inc["announce"], inc["revenue_inc"], inc["net_profit_excl_min_int_inc"]) == (20240403, 147693604994.14, 74734071550.75)
    cash = one("ASHARECASHFLOW", ["net_cash_flows_oper_act"], "20231231")
    assert cash["net_cash_flows_oper_act"] == 66593247721.09
    bal = one("ASHAREBALANCESHEET", ["tot_assets", "tot_liab"], "20231231")
    assert (bal["tot_assets"], bal["tot_liab"]) == (272699660092.25, 49043190797.43)
    # 2022: original figures until the 2023 annual report restated them
    orig = one("ASHAREBALANCESHEET", ["tot_assets", "tot_liab"], "20221231", as_of="20230630")
    assert (orig["announce"], orig["tot_assets"], orig["tot_liab"]) == (20230331, 254364804995.25, 49400116741.17)
    now = one("ASHAREBALANCESHEET", ["tot_assets"], "20221231")
    assert (now["announce"], now["first_announce"], now["tot_assets"]) == (20240403, 20230331, 254500826096.02)
    net = one("ASHAREINCOME", ["net_profit_excl_min_int_inc"], "20221231", as_of="20230630")
    assert net["net_profit_excl_min_int_inc"] == 62716443738.27
    # bank: QMT's int_inc is NET interest income (Tushare int_income - int_exp)
    bank = rows(store.query(["601398.SH"], ["ASHAREINCOME"], ["int_inc"], "20231231", "20231231"), "ASHAREINCOME")[0]
    assert bank["int_inc"] == 1405039000000.0 - 750026000000.0
    # total shares on 2023-12-29: Tushare daily_basic 125619.78 (10k shares)
    cap = rows(store.query(["600519.SH"], ["CAPITALSTRUCTURE"], ["total_capital"], as_of="20231229"), "CAPITALSTRUCTURE")
    assert cap[-1]["total_capital"] == 1256197800.0
    top = rows(store.query(["600519.SH"], ["TOP10HOLDER"], ["rank", "name"], "20231231", "20231231"), "TOP10HOLDER")
    assert [r["rank"] for r in top] == list(range(1, 11)) and top[0]["name"] == "中国贵州茅台酒厂(集团)有限责任公司"


def test_missing_sentinel_becomes_null_and_no_data_fields_are_listed_not_served(root):
    store = FinancialStore(str(root))
    res = store.query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets", "cap_stk"], versions="all")
    assert [r["cap_stk"] for r in rows(res, "ASHAREBALANCESHEET")] == [10.0, 10.0, None, None]
    desc = store.describe()
    cash = {f["name"]: f["status"] for f in desc["tables"]["ASHARECASHFLOW"]["fields"]}
    assert cash["net_profit"] == "no_data" and cash["cash_paid_invest"] == "no_data"
    # default field set leaves out fields QMT never fills
    res = store.query(["002269.SZ"], ["ASHAREBALANCESHEET"])
    assert "tot_assets" in res["tables"]["ASHAREBALANCESHEET"]["columns"]


def test_holder_rows_decode_text_and_rank_and_follow_latest_disclosure(root):
    store = FinancialStore(str(root))
    got = rows(store.query(["002269.SZ"], ["TOP10HOLDER"]), "TOP10HOLDER")
    assert [(r["rank"], r["name"], r["quantity"], r["ratio"], r["nature"]) for r in got] == [
        (1, "Alpha Holding", 500.0, 50.0, "流通A股"), (2, "Beta Fund", 100.0, 10.0, "流通A股")]
    assert "type" not in got[0] and "reason" not in got[0]  # no holder type stored; reason is a constant


def test_holder_list_keeps_every_rank_when_rows_carry_different_announce_dates(root):
    # real shape (600105, 2021-09-22): the list re-publishes rank 2 with its old date and only rank 1 with a new one
    path = root / "SZ" / "86400" / "002269_7006.DAT"
    path.write_bytes(top10_record("20210923", "20210922", "Top Holder", 500.0, 50.0, 1)
                     + top10_record("20210825", "20210922", "Second", 100.0, 10.0, 2)
                     + top10_record("20220101", "20210630", "Old Rank1", 400.0, 40.0, 1)
                     + top10_record("20210825", "20210630", "Older Rank1", 300.0, 30.0, 1))
    store = FinancialStore(str(root))

    def names(**kw):
        return [(r["period"], r["rank"], r["name"], r["first_announce"])
                for r in rows(store.query(["002269.SZ"], ["TOP10HOLDER"], **kw), "TOP10HOLDER")]

    assert names() == [(20210630, 1, "Old Rank1", 20210825), (20210922, 1, "Top Holder", 20210825),
                       (20210922, 2, "Second", 20210825)]
    # not yet dated: the list must not show up before its own date, even though a row has an older announce date
    assert names(as_of="20210901") == [(20210630, 1, "Older Rank1", 20210825)]
    assert names(as_of="20210922") == [(20210630, 1, "Older Rank1", 20210825), (20210922, 2, "Second", 20210825)]
    assert len(names(versions="all")) == 4


def test_padding_and_integer_slots_never_come_back_as_numbers(root):
    path = root / "SZ" / "86400" / "002269_7001.DAT"
    rec = bytearray(balance_record("20241231", "20250430", 10.0))
    rec[75 * 8:76 * 8] = struct.pack("<q", 2147483647)  # an integer read as a float is a denormal
    path.write_bytes(bytes(rec))
    res = FinancialStore(str(root)).query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets"])
    assert rows(res, "ASHAREBALANCESHEET")[0]["tot_assets"] is None


def test_share_change_is_not_visible_before_it_takes_effect(root):
    d = root / "SZ" / "86400"
    rec = struct.pack("<qq", ms("20240601"), ms("20240520")) + struct.pack("<dddd", 200.0, 100.0, 0.0, 90.0) + struct.pack("<q", 0)
    (d / "002269_7004.DAT").write_bytes(rec)
    store = FinancialStore(str(root))
    assert rows(store.query(["002269.SZ"], ["CAPITALSTRUCTURE"], as_of="20240531"), "CAPITALSTRUCTURE") == []
    assert len(rows(store.query(["002269.SZ"], ["CAPITALSTRUCTURE"], as_of="20240601"), "CAPITALSTRUCTURE")) == 1


def test_encoded_result_is_the_same_json_as_the_result(root, monkeypatch):
    res = FinancialStore(str(root)).query(["002269.SZ"], ["ASHAREBALANCESHEET", "TOP10HOLDER"], versions="all")
    assert json.loads(encode_result(res)) == json.loads(json.dumps(res))
    res["tables"]["ASHAREBALANCESHEET"]["rows"] = []
    assert json.loads(encode_result(res)) == json.loads(json.dumps(res))
    monkeypatch.setattr(financial_dat, "_ROW_BATCH", 7)
    res["tables"]["TOP10HOLDER"]["rows"] = [["600000.SH", i, None, 1.5, "中文"] for i in range(45)]
    assert json.loads(encode_result(res)) == json.loads(json.dumps(res))


def test_missing_file_and_bad_arguments(root):
    store = FinancialStore(str(root))
    res = store.query(["000001.SZ", "002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets"])
    assert any("000001.SZ" in w for w in res["warnings"])
    for kwargs in (dict(as_of="2022-04-30"), dict(versions="some"), dict(start_period="20230101", end_period="20220101")):
        with pytest.raises(FinancialQueryError):
            store.query(["002269.SZ"], ["ASHAREBALANCESHEET"], **kwargs)
    with pytest.raises(FinancialQueryError):
        store.query(["2269"], ["ASHAREBALANCESHEET"])
    with pytest.raises(FinancialQueryError):
        store.query(["002269.SZ"], ["NOPE"])


def test_unknown_or_misplaced_fields_are_refused_and_empty_tables_return_no_rows(root):
    store = FinancialStore(str(root))
    with pytest.raises(FinancialQueryError, match="tot_asets"):
        store.query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets", "tot_asets"])
    with pytest.raises(FinancialQueryError, match="ASHAREINCOME.revenue_inc"):
        store.query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["ASHAREINCOME.revenue_inc"])
    res = store.query(["002269.SZ"], ["ASHAREBALANCESHEET", "TOP10HOLDER"], ["tot_assets"])
    assert res["tables"]["TOP10HOLDER"]["rows"] == [] and any("TOP10HOLDER: none" in w for w in res["warnings"])
    res = store.query(["002269.SZ"], ["TOP10HOLDER"], ["type", "name"])
    assert {r["type"] for r in rows(res, "TOP10HOLDER")} == {None} and any("always null" in w for w in res["warnings"])


def test_input_shapes_all_codes_single_strings_and_duplicates(root):
    store = FinancialStore(str(root))
    d = root / "SZ" / "86400"
    (d / "000001_7001.DAT").write_bytes(balance_record("20211231", "20220430", 5.0))
    res = store.query("all", "ASHAREBALANCESHEET", ["tot_assets"], "20211231", "20211231")
    assert sorted(r["code"] for r in rows(res, "ASHAREBALANCESHEET")) == ["000001.SZ", "002269.SZ"]
    res = store.query(["002269.SZ", "002269.SZ"], ["ASHAREBALANCESHEET", "ASHAREBALANCESHEET"], ["tot_assets"], "20211231", "20211231")
    assert len(rows(res, "ASHAREBALANCESHEET")) == 1
    assert set(store.query("002269.SZ", "all")["tables"]) == set(store.schema["tables"])


def test_partial_tail_is_refused_and_a_few_invalid_dates_are_skipped(root):
    path = root / "SZ" / "86400" / "002269_7001.DAT"
    good = b"".join(balance_record(f"{2000 + i // 4}{['0331', '0630', '0930', '1231'][i % 4]}", "20250101", float(i))
                    for i in range(120))
    # half a record that stays there: not a download in progress any more, the format does not fit
    path.write_bytes(good + balance_record("20220630", "20221031", 140.0)[:500])
    with pytest.raises(FinancialUnavailable, match="layout"):
        FinancialStore(str(root)).query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets"])
    bad = bytearray(balance_record("20220630", "20221031", 150.0))
    bad[0:8] = struct.pack("<q", 2**62)
    path.write_bytes(good + bytes(bad))
    res = FinancialStore(str(root)).query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets"], versions="all")
    assert len(res["tables"]["ASHAREBALANCESHEET"]["rows"]) == 120
    assert any("invalid dates" in w for w in res["warnings"])


def test_changed_file_format_is_refused_not_parsed(root):
    path = root / "SZ" / "86400" / "002269_7001.DAT"
    rec = bytearray(balance_record("20241231", "20250430", 10.0))
    rec[126 * 8:127 * 8] = struct.pack("<d", 1.0)  # the padding moved: fields would be shifted
    path.write_bytes(bytes(rec))
    with pytest.raises(FinancialUnavailable, match="padding at slot 126"):
        FinancialStore(str(root)).query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets"])
    # share capital has no padding fingerprint: a record size change shows up as records without valid dates
    cap = root / "SZ" / "86400" / "002269_7004.DAT"
    cap.write_bytes(b"".join(struct.pack("<qq", 7, 9) + struct.pack("<ddddq", 1, 2, 3, 4, 0) for _ in range(3)))
    with pytest.raises(FinancialUnavailable, match="valid dates"):
        FinancialStore(str(root)).query(["002269.SZ"], ["CAPITALSTRUCTURE"])


def test_file_held_or_replaced_by_qmt_is_retried_then_refused(root, monkeypatch):
    real = Path.read_bytes
    calls = {"n": 0}

    def flaky(self):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise PermissionError(32, "being used by another process")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", flaky)
    res = FinancialStore(str(root)).query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets"])
    assert rows(res, "ASHAREBALANCESHEET") and calls["n"] == 3

    def gone(self):
        raise FileNotFoundError(2, "replaced")

    monkeypatch.setattr(Path, "read_bytes", gone)
    with pytest.raises(FinancialUnavailable, match="unreadable"):
        FinancialStore(str(root)).query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets"])


def test_file_still_being_written_is_refused_not_served(root, monkeypatch):
    monkeypatch.setattr(financial_dat, "_SETTLE_SECONDS", 0.01)
    path = root / "SZ" / "86400" / "002269_7001.DAT"
    now = time.time() + 1000  # mtime stays "just now" for the whole retry window
    os.utime(path, (now, now))
    with pytest.raises(FinancialUnavailable):
        FinancialStore(str(root)).query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets"])


def test_download_in_progress_is_flagged(root):
    store = FinancialStore(str(root))
    assert store.status()["possibly_downloading"] is True
    res = store.query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets"])
    assert any("may be downloading" in w for w in res["warnings"]) and any("download seems to be running" in w for w in res["warnings"])
    old = time.time() - 3600
    for p in root.rglob("*.DAT"):
        os.utime(p, (old, old))
    store = FinancialStore(str(root))
    assert store.status()["possibly_downloading"] is False
    assert FinancialStore(str(root)).query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets"])["warnings"] == []


def test_not_configured_is_told_apart_from_a_missing_directory(root, monkeypatch):
    with pytest.raises(FinancialUnavailable, match="not configured"):
        FinancialStore("").query(["002269.SZ"], ["ASHAREBALANCESHEET"])
    with pytest.raises(FinancialUnavailable) as err:
        FinancialStore(str(root / "gone")).query(["002269.SZ"], ["ASHAREBALANCESHEET"])
    assert "not configured" not in str(err.value) and "does not exist" in str(err.value)
    monkeypatch.setattr(financial_dat, "_MAX_CELLS", 10)
    with pytest.raises(FinancialQueryError):
        FinancialStore(str(root)).query(["002269.SZ"], ["ASHAREBALANCESHEET"])


def test_routes_map_errors_and_serve_describe(root, monkeypatch):
    monkeypatch.setattr(api, "_financial_store", FinancialStore(str(root)))
    body = api.FinancialQueryRequest(codes=["002269.SZ"], tables=["ASHAREBALANCESHEET"], fields=["tot_assets"])
    res = rows(json.loads(asyncio.run(api.query_financial(body)).body), "ASHAREBALANCESHEET")
    assert res[0]["tot_assets"] == 120.0
    bad = api.FinancialQueryRequest(codes=["002269.SZ"], tables=["ASHAREBALANCESHEET"], as_of="oops")
    with pytest.raises(HTTPException) as err:
        asyncio.run(api.query_financial(bad))
    assert err.value.status_code == 422
    monkeypatch.setattr(api, "_financial_store", FinancialStore(""))
    with pytest.raises(HTTPException) as err:
        asyncio.run(api.query_financial(body))
    assert err.value.status_code == 503
    assert "tables" in asyncio.run(api.get_financial_tables())


def test_route_maps_unexpected_os_errors_to_503(root, monkeypatch):
    store = FinancialStore(str(root))
    monkeypatch.setattr(api, "_financial_store", store)

    def broken(*a, **k):
        raise OSError(5, "I/O error")

    monkeypatch.setattr(store, "query", broken)
    with pytest.raises(HTTPException) as err:
        asyncio.run(api.query_financial(api.FinancialQueryRequest(codes="002269.SZ", tables="ASHAREBALANCESHEET")))
    assert err.value.status_code == 503


def test_two_queries_run_at_most_even_after_timeouts_and_overflow_is_429(root, monkeypatch):
    store = FinancialStore(str(root))
    monkeypatch.setattr(api, "_financial_store", store)
    monkeypatch.setattr(api, "_FINANCIAL_TIMEOUT", 0.1)
    monkeypatch.setattr(api, "_FINANCIAL_ADMISSION", asyncio.Semaphore(api._FINANCIAL_PLACES))
    lock, state = threading.Lock(), {"now": 0, "max": 0}

    def slow(*a, **k):
        with lock:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
        time.sleep(0.4)
        with lock:
            state["now"] -= 1
        return {"tables": {}, "warnings": [], "source": "", "as_of": None, "versions": "latest"}

    monkeypatch.setattr(store, "query", slow)
    body = api.FinancialQueryRequest(codes="002269.SZ", tables="ASHAREBALANCESHEET")

    async def burst():
        async def one():
            try:
                await api.query_financial(body)
                return 200
            except HTTPException as exc:
                return exc.status_code
        codes = await asyncio.gather(*(one() for _ in range(9)))
        await asyncio.sleep(1.6)  # the timed-out threads finish and give their places back
        return codes, api._FINANCIAL_ADMISSION._value

    codes, free = asyncio.run(burst())
    assert sorted(codes) == [429] * 3 + [504] * 6
    assert state["max"] == 2 and free == api._FINANCIAL_PLACES


def test_market_role_serves_financial_routes():
    import qmt_bridge.main as main
    assert {"/financial/tables", "/financial/status", "/financial/query"} <= main._MARKET_PATHS
    paths = {r.path for r in api.router.routes}
    assert {"/financial/tables", "/financial/status", "/financial/query"} <= paths


def test_sdk_retries_busy_and_unavailable_but_not_timeouts():
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    from qmt_bridge.sdk import QMTClient, QMTClientConfig

    seen = []
    real_sleep = asyncio.sleep

    async def handler(request):
        body = await request.json()
        seen.append(body)
        if body["codes"] == "busy" and len(seen) == 1:
            return web.json_response({"detail": "busy"}, status=429)
        if body["codes"] == "slow":
            await real_sleep(2)
        if body["codes"] == "timeout504":
            return web.json_response({"detail": "financial query timeout"}, status=504)
        return web.json_response({"tables": {}, "echo": body})

    async def main():
        app = web.Application()
        app.router.add_post("/api/v1/financial/query", handler)
        server = TestServer(app)
        await server.start_server()
        client = QMTClient(QMTClientConfig(host="127.0.0.1", port=server.port))
        try:
            import qmt_bridge.sdk as sdk

            async def fast_sleep(s):
                await real_sleep(0)

            sdk.asyncio.sleep = fast_sleep
            try:
                ok = await client.get_financial("busy", "ASHAREINCOME", as_of="20240430")
                assert ok["echo"]["tables"] == "ASHAREINCOME" and len(seen) == 2
                with pytest.raises(RuntimeError, match="504"):
                    await client.get_financial("timeout504", ["ASHAREINCOME"])
                assert len(seen) == 3
                with pytest.raises(asyncio.TimeoutError):
                    await client.get_financial("slow", ["ASHAREINCOME"], timeout=0.2)
                assert len(seen) == 4
            finally:
                sdk.asyncio.sleep = real_sleep
        finally:
            await server.close()

    asyncio.run(main())
