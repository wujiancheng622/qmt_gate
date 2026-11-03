"""Financial statements read from QMT's local DAT files: versions, as-of view, missing values, damaged files.

The files are synthetic but follow the real layout (financial_schema.json), so a layout change breaks these tests.
"""

import asyncio
import datetime
import json
import os
import struct
import time

import pytest
from fastapi import HTTPException

from qmt_bridge import financial_dat
from qmt_bridge.app.routers import api
from qmt_bridge.financial_dat import FinancialQueryError, FinancialStore, FinancialUnavailable, encode_result

DBL_MAX = 1.7976931348623157e308
BEIJING = datetime.timezone(datetime.timedelta(hours=8))


def ms(day: str) -> int:
    d = datetime.datetime.strptime(day, "%Y%m%d").replace(tzinfo=BEIJING)
    return int(d.timestamp() * 1000)


def balance_record(period, announce, tot_assets=None, cap_stk=None):
    """7001: 158 slots; period@0, announce@1, tot_assets slot 75, cap_stk slot 101; everything else 'missing'."""
    raw = [struct.pack("<d", DBL_MAX)] * 158
    raw[0], raw[1] = struct.pack("<q", ms(period)), struct.pack("<q", ms(announce))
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
    assert [(r["announce"], r["version"], r["n_versions"], r["tot_assets"]) for r in allv] == [
        (20220430, 1, 3, 100.0), (20220829, 2, 3, 110.0), (20230429, 3, 3, 120.0)]
    latest = rows(store.query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets"], "20211231", "20211231"),
                  "ASHAREBALANCESHEET")
    assert [(r["announce"], r["tot_assets"]) for r in latest] == [(20230429, 120.0)]


def test_as_of_only_sees_versions_announced_by_that_day(root):
    store = FinancialStore(str(root))

    def at(day):
        res = store.query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets"], as_of=day)
        return [(r["period"], r["announce"], r["tot_assets"]) for r in rows(res, "ASHAREBALANCESHEET")]

    assert at("20220429") == []
    assert at("20220430") == [(20211231, 20220430, 100.0), (20220331, 20220430, 130.0)]
    assert at("20220830") == [(20211231, 20220829, 110.0), (20220331, 20220430, 130.0)]
    assert at("20231231") == [(20211231, 20230429, 120.0), (20220331, 20220430, 130.0)]


def test_missing_sentinel_becomes_null_and_unresolved_fields_are_listed_not_served(root):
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
        return [(r["period"], r["rank"], r["name"]) for r in rows(store.query(["002269.SZ"], ["TOP10HOLDER"], **kw), "TOP10HOLDER")]

    assert names() == [(20210630, 1, "Old Rank1"), (20210922, 1, "Top Holder"), (20210922, 2, "Second")]
    # not yet dated: the list must not show up before its own date, even though a row has an older announce date
    assert names(as_of="20210901") == [(20210630, 1, "Older Rank1")]
    assert names(as_of="20210922") == [(20210630, 1, "Older Rank1"), (20210922, 2, "Second")]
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


def test_encoded_result_is_the_same_json_as_the_result(root):
    res = FinancialStore(str(root)).query(["002269.SZ"], ["ASHAREBALANCESHEET", "TOP10HOLDER"], versions="all")
    assert json.loads(encode_result(res)) == json.loads(json.dumps(res))
    res["tables"]["ASHAREBALANCESHEET"]["rows"] = []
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


def test_partial_tail_invalid_dates_and_file_replaced_between_queries(root):
    path = root / "SZ" / "86400" / "002269_7001.DAT"
    good = path.read_bytes()
    # a download is writing: half a record at the end must not be read, and a garbage-date record is skipped
    path.write_bytes(good + balance_record("20220630", "20221031", 140.0)[:500])
    store = FinancialStore(str(root))
    res = store.query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets"], versions="all")
    assert len(res["tables"]["ASHAREBALANCESHEET"]["rows"]) == 4
    assert any("trailing bytes" in w for w in res["warnings"])
    bad = bytearray(balance_record("20220630", "20221031", 150.0))
    bad[0:8] = struct.pack("<q", 2**62)
    path.write_bytes(good + bytes(bad) + balance_record("20220630", "20221031", 160.0))
    res = store.query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets"], "20220630", "20220630")
    assert [r["tot_assets"] for r in rows(res, "ASHAREBALANCESHEET")] == [160.0]
    assert any("invalid dates" in w for w in res["warnings"])


def test_file_still_being_written_is_refused_not_served(root, monkeypatch):
    monkeypatch.setattr(financial_dat, "_SETTLE_SECONDS", 0.01)
    path = root / "SZ" / "86400" / "002269_7001.DAT"
    now = time.time() + 1000  # mtime stays "just now" for the whole retry window
    os.utime(path, (now, now))
    with pytest.raises(FinancialUnavailable):
        FinancialStore(str(root)).query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets"])


def test_recently_changed_file_warns_that_a_download_may_be_running(root):
    res = FinancialStore(str(root)).query(["002269.SZ"], ["ASHAREBALANCESHEET"], ["tot_assets"])
    assert any("may be downloading" in w for w in res["warnings"])


def test_no_root_is_unavailable_and_too_large_is_refused(root, monkeypatch):
    with pytest.raises(FinancialUnavailable):
        FinancialStore("").query(["002269.SZ"], ["ASHAREBALANCESHEET"])
    import qmt_bridge.financial_dat as fd
    monkeypatch.setattr(fd, "_MAX_CELLS", 10)
    with pytest.raises(FinancialQueryError):
        FinancialStore(str(root)).query(["002269.SZ"], ["ASHAREBALANCESHEET"])


def test_routes_map_errors_and_serve_describe(root, monkeypatch):
    monkeypatch.setattr(api, "_financial_store", FinancialStore(str(root)))
    body = api.FinancialQueryRequest(codes=["002269.SZ"], tables=["ASHAREBALANCESHEET"], fields=["tot_assets"])
    res = json.loads(asyncio.run(api.query_financial(body)).body)
    assert res["tables"]["ASHAREBALANCESHEET"]["rows"][0][5] == 120.0
    bad = api.FinancialQueryRequest(codes=["002269.SZ"], tables=["ASHAREBALANCESHEET"], as_of="oops")
    with pytest.raises(HTTPException) as err:
        asyncio.run(api.query_financial(bad))
    assert err.value.status_code == 422
    monkeypatch.setattr(api, "_financial_store", FinancialStore(""))
    with pytest.raises(HTTPException) as err:
        asyncio.run(api.query_financial(body))
    assert err.value.status_code == 503
    assert "tables" in asyncio.run(api.get_financial_tables())


def test_market_role_serves_financial_routes():
    import qmt_bridge.main as main
    assert {"/financial/tables", "/financial/status", "/financial/query"} <= main._MARKET_PATHS
    paths = {r.path for r in api.router.routes}
    assert {"/financial/tables", "/financial/status", "/financial/query"} <= paths
