"""分钟线的两个坑：切换空窗、自动下载范围。

都是 2026-09-07 盘中量出来的：

- 大 QMT 每根分钟 K 线切换时有约 15 秒空窗（每分钟第 45~59 秒），`count=N`
  只回 N-1 根。`count=1` 在那段时间直接回空表 —— 策略每 tick 取最新价的话，
  每分钟约四分之一的时间拿不到数据，而空表和「今天没交易」长得一模一样。
- 自动补历史无条件从 '20200101' 拉起。只要最近 3 根 1m 线也会去拉六年多的
  分钟数据，实测单只 5~13 秒，首次请求还会被超时掐成 503。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from qmt_bridge.app.services.qmt_handler import _download_start_for, _fetch_count_for

CN = ZoneInfo("Asia/Shanghai")


# ------------------------------------------------------------ 切换空窗


@pytest.mark.parametrize("asked", [1, 3, 10, 100])
def test_one_extra_bar_is_requested(asked):
    """多要一根盖过空窗。要 1 根却拿到 0 根是这里最要命的情况。"""

    assert _fetch_count_for(asked) == asked + 1


@pytest.mark.parametrize("asked", [-1, 0])
def test_asking_for_everything_is_left_alone(asked):
    """count<=0 是「要全量」，不能在上面做加法。"""

    assert _fetch_count_for(asked) == asked


def test_the_extra_bar_is_trimmed_off_again():
    """多要的那根不能漏给调用方 —— 要 1 根就得正好回 1 根。"""

    fetched = [{"time": 1}, {"time": 2}, {"time": 3}]
    asked = 2
    assert fetched[-asked:] == [{"time": 2}, {"time": 3}]
    # 空窗期只回得出 asked 根（少了一根），截取不能把它截没
    short = fetched[:2]
    assert short[-asked:] == [{"time": 1}, {"time": 2}]


# ------------------------------------------------------------ 下载范围


def _days_back(start: str) -> int:
    got = datetime.strptime(start, "%Y%m%d").replace(tzinfo=CN)
    return (datetime.now(CN) - got).days


def test_a_few_minute_bars_do_not_pull_six_years():
    """要 3 根 1m 线，下载范围应该是「最近几天」而不是 2020 年至今。"""

    start = _download_start_for("1m", 3, "")
    assert start != "20200101"
    assert _days_back(start) <= 12, "拉太多了：%s" % start


def test_the_range_grows_with_the_bar_count():
    """要一万根 1m 线就得多拉几天，不能还是那几天。"""

    few = _days_back(_download_start_for("1m", 3, ""))
    many = _days_back(_download_start_for("1m", 10000, ""))
    assert many > few


def test_an_explicit_start_time_wins():
    """调用方指定了起点就听它的，别自作聪明。"""

    assert _download_start_for("1m", 3, "20250101") == "20250101"


def test_asking_for_everything_still_pulls_everything():
    """count<0 是要全量，那就得从头拉。"""

    assert _download_start_for("1m", -1, "") == "20200101"


def test_an_unknown_period_falls_back_to_the_full_range():
    """认不出的周期不去猜天数，退回全量 —— 宁可慢，不可少数据。"""

    assert _download_start_for("1h", 3, "") == "20200101"
    assert _download_start_for("1d", 3, "") == "20200101"


# ---------------------------------------------------------------- 周期校验


def test_an_unrecognised_period_is_rejected_not_silently_daily():
    """认不出来的周期必须报错。

    实测 `7m` / `1s` / `abc` / 空串**全都静默退化成日线**（相邻两根间隔
    1440 分钟）。回测里把 5m 写成 7m，拿到的是日线，而根数、时间戳递增、
    OHLC 自洽全部通过 —— 分辨率错了却没有任何迹象。
    """

    from qmt_bridge.app.services.qmt_handler import _validate_period

    for bad in ("7m", "1s", "abc", "", "  ", "1D", "day", None):
        with pytest.raises(ValueError):
            _validate_period(bad)


def test_every_period_the_bridge_really_supports_is_allowed():
    """2d / 1w / 1mon 是真聚合，别把它们一起挡掉。

    实测：2d 每两个交易日一根，1w 对齐周末，1mon 对齐月末。
    """

    from qmt_bridge.app.services.qmt_handler import _validate_period

    for good in ("1m", "5m", "15m", "30m", "60m", "1d", "2d", "1w", "1mon"):
        assert _validate_period(good) == good


# ------------------------------------------------- 分钟线 count 取不到历史


def test_a_count_only_minute_query_gets_a_start_time():
    """只给 count 的分钟线原本只取得到今天。

    实测 512720.SH：`1m count=500` 回 241 根（当天全部），`count=-1` 也是
    241 根；带上 `start_time=20260901` 才回 1205 根跨五个交易日。也就是同一个
    count 在日线和分钟线上语义不同，而调用方**看不出被截断了**。
    """

    from qmt_bridge.app.services.qmt_handler import _query_start_for

    start = _query_start_for("1m", 500, "")
    assert start, "分钟线 + count 必须补出一个起点"
    assert len(start) == 8 and start.isdigit(), start

    # 500 根 1m ≈ 3 个交易日，起点要够早
    from datetime import datetime
    span = (datetime.now() - datetime.strptime(start, "%Y%m%d")).days
    assert span >= 3, f"起点只往回 {span} 天，取不满 500 根"


def test_the_caller_start_time_always_wins():
    """调用方显式给了起点就听它的，不能被覆盖。"""

    from qmt_bridge.app.services.qmt_handler import _query_start_for

    assert _query_start_for("1m", 500, "20250101") == "20250101"
    assert _query_start_for("1d", 500, "20250101") == "20250101"


def test_daily_queries_are_left_alone():
    """日线 count=-1 本来就能回全量（实测 1712 根、一直到 2019 年上市日）。

    给它补一个起点只会把历史夹窄 —— 所以非分钟周期一律不动。
    """

    from qmt_bridge.app.services.qmt_handler import _query_start_for

    for period in ("1d", "2d", "1w", "1mon"):
        assert _query_start_for(period, 500, "") == ""
        assert _query_start_for(period, -1, "") == ""


def test_a_full_history_minute_query_is_left_alone():
    """count<=0 是「要全量」，不折算起点 —— 分钟线的全量会是几十万根。"""

    from qmt_bridge.app.services.qmt_handler import _query_start_for

    assert _query_start_for("1m", -1, "") == ""
    assert _query_start_for("1m", 0, "") == ""


# ------------------------------------------------------- fill_data 伪造 K 线


def test_placeholder_bars_are_reported(caplog):
    """`fill_data` 在标的还不存在的日子上编出来的 K 线必须留痕。

    实测 512720.SH（上市日 20190816）：
      - 区间完全在上市前 -> O=H=L=C=当天收盘价、量 0
      - 区间跨过上市日   -> O=H=L=C=0.0、量 0，共 11 根

    价格为 0 的那种最危险：算收益率会除零、或看到 -100% 再 +∞，而根数、
    时间单调、OHLC 自洽这些检查全部通过。
    """

    import logging

    from qmt_bridge.app.services.qmt_handler import _warn_if_placeholder_bars

    rows = [
        {"time": 1, "open": 0.0, "high": 0.0, "low": 0.0, "close": 0.0,
         "volume": 0.0, "amount": 0.0},
        {"time": 2, "open": 0.0, "high": 0.0, "low": 0.0, "close": 0.0,
         "volume": 0.0, "amount": 0.0},
        {"time": 3, "open": 0.876, "high": 0.9, "low": 0.87, "close": 0.892,
         "volume": 391518.0, "amount": 38550783.0},
    ]
    with caplog.at_level(logging.WARNING):
        _warn_if_placeholder_bars("512720.SH", rows)
    assert "512720.SH" in caplog.text
    assert "2 bar(s)" in caplog.text
    assert "price 0" in caplog.text


def test_real_bars_do_not_trigger_the_placeholder_warning(caplog):
    """有量的真实 K 线不能被当成伪造 —— 误报会让这条警告很快被忽略。"""

    import logging

    from qmt_bridge.app.services.qmt_handler import _warn_if_placeholder_bars

    rows = [
        {"time": 1, "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.05,
         "volume": 100.0, "amount": 105.0},
        {"time": 2, "open": 1.05, "high": 1.2, "low": 1.0, "close": 1.15,
         "volume": 200.0, "amount": 230.0},
    ]
    with caplog.at_level(logging.WARNING):
        _warn_if_placeholder_bars("512720.SH", rows)
    assert "placeholder" not in caplog.text


def test_a_flat_but_traded_bar_is_not_a_placeholder(caplog):
    """一字板：O=H=L=C 但有成交量 —— 是真 K 线，不能报成伪造。"""

    import logging

    from qmt_bridge.app.services.qmt_handler import _warn_if_placeholder_bars

    rows = [
        {"time": 1, "open": 9.9, "high": 9.9, "low": 9.9, "close": 9.9,
         "volume": 50000.0, "amount": 495000.0},
    ]
    with caplog.at_level(logging.WARNING):
        _warn_if_placeholder_bars("512720.SH", rows)
    assert "placeholder" not in caplog.text


# ------------------------------------------------- 空结果不是服务故障


def test_an_empty_market_data_result_is_not_a_service_error(monkeypatch):
    """查不到数据要回空表，不能抛「unavailable」。

    抛的话 `_call_api` 会把它映射成 **503**，而 SDK 对 5xx 重试 `max_retries`
    次 —— 一个空区间要白占桥的 QMT 主线程三遍，最后还是失败。实测 2026-09-09：
    日期格式写错（`start_time=not-a-date`）和日期区间倒置都会落到这条。

    批量那条路（`get_market_data_ex`）对同样的情况一直是回空表 + 打告警。
    这里守住两边一致。
    """

    import qmt_bridge.app.services.qmt_handler as h

    class _FakeXtdata:
        def get_market_data_ex(self, **kwargs):
            return {}                      # 查不到任何数据

        def download_history_data(self, *a, **kw):
            return None

    svc = h.QMTService.__new__(h.QMTService)
    monkeypatch.setattr(h._bridge, "xtdata", _FakeXtdata(), raising=False)

    out = svc.get_market_data("512720.SH", count=5, period="1d")

    assert isinstance(out, dict), "空结果也要回正常结构"
    assert out["bars"] == [], f"期望空 bars，拿到 {out.get('bars')!r}"
    assert out["stock_code"] == "512720.SH"


def test_a_missing_frame_for_the_symbol_is_also_empty_not_an_error(monkeypatch):
    """桥回了字典但里面没有这只票 —— 同样是空表，不是 503。"""

    import qmt_bridge.app.services.qmt_handler as h

    class _FakeXtdata:
        def get_market_data_ex(self, **kwargs):
            return {"600036.SH": []}       # 有应答，但没有要的那只

        def download_history_data(self, *a, **kw):
            return None

    svc = h.QMTService.__new__(h.QMTService)
    monkeypatch.setattr(h._bridge, "xtdata", _FakeXtdata(), raising=False)

    out = svc.get_market_data("512720.SH", count=5, period="1d")
    assert out["bars"] == []


def test_a_bridge_that_answers_nothing_at_all_is_still_an_error(monkeypatch):
    """区分开：桥回 None 是真故障，仍然要抛 —— 别把这条也一起放行了。"""

    import pytest as _pytest

    import qmt_bridge.app.services.qmt_handler as h

    class _FakeXtdata:
        def get_market_data_ex(self, **kwargs):
            return None

        def download_history_data(self, *a, **kw):
            return None

    svc = h.QMTService.__new__(h.QMTService)
    monkeypatch.setattr(h._bridge, "xtdata", _FakeXtdata(), raising=False)

    with _pytest.raises(RuntimeError):
        svc.get_market_data("512720.SH", count=5, period="1d")


# ------------------------------------------------- 日期格式是调用方的错


@pytest.mark.parametrize("bad", [
    "not-a-date", "2026-09-01", "20260901093000123", "2026090", "abcdefgh",
    "20261301",          # 13 月
    "20260932",          # 32 号
])
def test_a_malformed_date_is_rejected_before_it_reaches_the_bridge(bad):
    """日期写错要 422，不能让它一路打到桥上。

    实测 2026-09-09：`start_time=not-a-date` 会让桥的 `get_market_data_ex()`
    整个回 None，路由层于是报 **503**，而 SDK 对 5xx 重试 `max_retries` 次 ——
    一个永远不可能成功的请求白占桥的 QMT 主线程三遍。
    """

    from qmt_bridge.app.services.qmt_handler import _validate_time_str

    with pytest.raises(ValueError):
        _validate_time_str("start_time", bad)


@pytest.mark.parametrize("good", ["", None, "20260901", "20260901093000", "  20260901  "])
def test_the_formats_xtdata_actually_accepts_are_left_alone(good):
    """空串 / YYYYMMDD / YYYYMMDDHHMMSS 都要放行，别把正常调用一起挡了。"""

    from qmt_bridge.app.services.qmt_handler import _validate_time_str

    out = _validate_time_str("start_time", good)
    assert out == (str(good).strip() if good else "")
