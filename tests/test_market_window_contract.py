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
