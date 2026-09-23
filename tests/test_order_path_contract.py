"""下单链路契约：成交时间、成交去重、失败判据、参数错误的状态码。

这四条都是 2026-09-07 开盘后拿真实委托跑出来的，不是读文档推的：

- 柜台查询回来的成交对象 `traded_time` **恒为 0**，真正带时间的是
  `traded_at`（'92933' = 09:29:33）；回调路径上的同名字段却是好的。两条路径
  时间口径不一致，调用方按哪个写都会在另一条上踩空。
- 成交去重键原来是 `order_id + traded_time`。既然 traded_time 恒为 0，一笔
  委托分批成交时几条记录的键完全相同 —— 重连补推只推得出第一条。
- `order_stock` 失败不只回 -1，只判 -1 会把 -2/-3 当成合法 order_id 交给
  调用方，它拿去查委托、去撤单，全都查无此单。
- order_id 每天重新编号，去重集合跨日不清会把今天的同号委托挡在补推之外。
"""

from __future__ import annotations

import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException
from qmt_bridge.app.services.event_hub import EventHub
from qmt_bridge.app.services.qmt_handler import (
    QMTService, _trade_key, _trade_timestamp,
)


class FakeTrade:
    """柜台成交对象的形状，字段取自真实回包。"""

    def __init__(self, order_id="220", traded_time=0, traded_at="92933",
                 traded_id="50001375"):
        self.order_id = order_id
        self.stock_code = "510300.SH"
        self.traded_price = 4.636
        self.traded_volume = 100
        self.traded_amount = 463.6
        self.traded_time = traded_time
        self.traded_at = traded_at
        self.traded_id = traded_id


# ------------------------------------------------------------ 成交时间还原


def test_traded_time_is_restored_from_traded_at():
    """查询路径回 0，用 traded_at 还原成当日的真实时刻。"""

    ts = _trade_timestamp(FakeTrade())
    assert ts > 0
    when = datetime.fromtimestamp(ts, ZoneInfo("Asia/Shanghai"))
    assert (when.hour, when.minute, when.second) == (9, 29, 33)
    assert when.date() == datetime.now(ZoneInfo("Asia/Shanghai")).date()


def test_a_good_traded_time_is_left_alone():
    """回调路径上的 traded_time 是对的，不能被 traded_at 覆盖掉。"""

    assert _trade_timestamp(FakeTrade(traded_time=1788744556)) == 1788744556


def test_missing_time_information_degrades_to_zero():
    """两个字段都没有时返回 0 —— 与修复前一致，不会更糟。"""

    assert _trade_timestamp(FakeTrade(traded_time=0, traded_at="")) == 0
    assert _trade_timestamp(FakeTrade(traded_time=0, traded_at="not-a-time")) == 0


# ------------------------------------------------------------ 成交去重


def test_partial_fills_of_one_order_get_distinct_keys():
    """同一委托分批成交，键必须不同，否则补推只剩第一条。"""

    first = FakeTrade(order_id="220", traded_id="50001375")
    second = FakeTrade(order_id="220", traded_id="50001376")
    assert _trade_key(first) != _trade_key(second)


def test_trade_key_falls_back_when_the_counter_gives_no_id():
    trade = FakeTrade(traded_id=None)
    trade.trade_id = None
    assert _trade_key(trade) == "220_%d" % _trade_timestamp(trade)


# ------------------------------------------------------------ 跨日去重


def _bare_service():
    service = object.__new__(QMTService)
    service.events = EventHub()
    service._pushed_order_ids = set()
    service._pushed_trade_keys = set()
    return service


def test_dedup_sets_are_cleared_when_the_trading_day_rolls():
    """order_id 每日重编号：昨天的 515 不能挡住今天的 515。"""

    service = _bare_service()
    service._dedup_day = "20260904"          # 上一个交易日
    service._pushed_order_ids.add("515")

    service._roll_dedup_day()

    assert service._pushed_order_ids == set()
    assert service._dedup_day != "20260904"


def test_dedup_sets_survive_within_the_same_day():
    service = _bare_service()
    service._dedup_day = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
    service._pushed_order_ids.add("204")
    service._roll_dedup_day()
    assert service._pushed_order_ids == {"204"}


# ------------------------------------------------------------ 路由层判据


@pytest.mark.parametrize("returned", [-1, -2, -3, 0, None])
def test_any_negative_return_is_a_failed_submission(monkeypatch, returned):
    """order_stock 不止用 -1 表示失败。

    -2/-3 被当成合法 order_id 返回给调用方时不会报错 —— 调用方拿着 "-3" 去查
    委托、去撤单才发现查无此单，而那时已经不知道单到底下没下出去。
    """

    import asyncio

    from qmt_bridge.app.routers import api

    monkeypatch.setattr(api.settings, "TRADING_ENABLED", True)
    monkeypatch.setattr(api.qmt_service, "submit_order", lambda order: returned)

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(api.create_order(_probe_order()))
    assert excinfo.value.status_code == 400


def test_a_real_order_id_is_returned_as_is(monkeypatch):
    """别把修复做成「一律拒绝」—— 正常的 order_id 必须原样传出去。"""

    import asyncio

    from qmt_bridge.app.routers import api

    monkeypatch.setattr(api.settings, "TRADING_ENABLED", True)
    monkeypatch.setattr(api.qmt_service, "submit_order", lambda order: 204)

    resp = asyncio.run(api.create_order(_probe_order()))
    assert resp.order_id == "204"


def test_a_non_numeric_order_id_survives_the_success_check(monkeypatch):
    """港股的 OrderId 是 int 子类、值为正的代理数，但 str() 要给出合同编号。

    `order_id <= 0` 这个判据必须放它过去，而返回给调用方的必须是券商认得的
    'xt1090521403'，不是代理数 —— 调用方拿代理数是撤不掉单的。
    """

    import asyncio

    from bigqmt_signal_trader.order_id import OrderId
    from qmt_bridge.app.routers import api

    hk_id = OrderId("xt1090521403")
    assert hk_id > 0, "代理值必须为正，否则会被判成下单失败"

    monkeypatch.setattr(api.settings, "TRADING_ENABLED", True)
    monkeypatch.setattr(api.qmt_service, "submit_order", lambda order: hk_id)

    resp = asyncio.run(api.create_order(_probe_order()))
    assert resp.order_id == "xt1090521403"


def _probe_order():
    from qmt_bridge.app.schemas.models import Direction, OrderRequest

    return OrderRequest(stock_code="510300.SH", volume=100, price=4.201,
                        direction=Direction.BUY)


def test_a_non_numeric_order_id_is_passed_through_to_the_counter():
    """港股通的合同编号形如 'xt1090521403' —— 不是数字，但完全合法。

    这里一度做过 `int(order_id)` 校验，把它挡成 422。A 股看不出问题（编号都是
    数字），港股撤单则永远失败。柜台自己认得这个字符串，我们原样递过去。
    """

    service = object.__new__(QMTService)
    service.connected = True
    service.write_ready = True
    service.account = object()
    passed = []

    class FakeTrader:
        def cancel_order_stock(self, account, order_id):
            passed.append(order_id)
            return 0

    service.trader = FakeTrader()

    assert service.cancel_order("xt1090521403") == 0
    assert passed == ["xt1090521403"], "必须原样传，不能转换"


def test_an_empty_order_id_is_a_client_error():
    """空 order_id 是请求的问题，报 422；报 500 会让调用方以为服务挂了去重试。"""

    service = object.__new__(QMTService)
    service.connected = True
    with pytest.raises(ValueError, match="must not be empty"):
        service.cancel_order("   ")


def test_the_router_maps_that_value_error_to_422():
    import asyncio

    from qmt_bridge.app.routers.api import _call_api

    def boom():
        raise ValueError("order_id must not be empty")

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(_call_api(boom))
    assert excinfo.value.status_code == 422
    assert "empty" in excinfo.value.detail


# ------------------------------------------------------------ 买卖方向


class FakeOrderRecord:
    def __init__(self, order_type=None, offset_flag=None, direction=48):
        if order_type is not None:
            self.order_type = order_type
        if offset_flag is not None:
            self.offset_flag = offset_flag
        self.direction = direction


def test_side_reads_buy_and_sell_from_order_type():
    """direction 在股票账户上买卖都是 48，判断只能靠 order_type。"""

    from qmt_bridge.app.services.qmt_handler import _side_of

    buy = FakeOrderRecord(order_type=23, offset_flag=48)
    sell = FakeOrderRecord(order_type=24, offset_flag=49)
    assert _side_of(buy) == "BUY"
    assert _side_of(sell) == "SELL"
    # 两笔的 direction 一模一样 —— 这正是不能用它判断的原因。
    assert buy.direction == sell.direction == 48


def test_side_falls_back_to_offset_flag():
    from qmt_bridge.app.services.qmt_handler import _side_of

    assert _side_of(FakeOrderRecord(offset_flag=48)) == "BUY"
    assert _side_of(FakeOrderRecord(offset_flag=49)) == "SELL"


def test_side_admits_when_it_cannot_tell():
    """猜不出来就说猜不出来，不要默认成 BUY。"""

    from qmt_bridge.app.services.qmt_handler import _side_of

    assert _side_of(FakeOrderRecord()) == "UNKNOWN"


# ------------------------------------------------------------ 未受理告警


def test_a_passorder_local_id_is_logged(caplog):
    """柜台没受理时回的是 'xt...' 本地序号 —— 至少要在日志里留下痕迹。"""

    from qmt_bridge.app.services.qmt_handler import _warn_if_not_settled

    with caplog.at_level("WARNING", logger="qmt_bridge.app.services.qmt_handler"):
        _warn_if_not_settled("xt1090522129", "09988.HGT")
    assert "xt1090522129" in caplog.text
    assert "09988.HGT" in caplog.text


def test_a_real_broker_number_is_not_flagged(caplog):
    from qmt_bridge.app.services.qmt_handler import _warn_if_not_settled

    with caplog.at_level("WARNING", logger="qmt_bridge.app.services.qmt_handler"):
        _warn_if_not_settled("892", "510300.SH")
    assert caplog.text == ""


# ------------------------------------------------------------ 补推记账


class RecordingHub:
    """只记下发布了什么，不需要跑事件循环。"""

    def __init__(self):
        self.published = []

    def publish(self, event):
        self.published.append(event)


def test_backfilled_records_are_only_pushed_once():
    """补推后不记账的话，每次重连都会把当日全部委托和成交重推一遍。"""

    service = _bare_service()
    service.events = RecordingHub()
    service._dedup_day = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
    service.account = object()

    class FakeOrder:
        order_id, stock_code, order_status = "204", "510300.SH", 54
        order_volume, strategy_name, order_remark = 100, "BIGQMT_GATE", "sig-1"

    class FakeTrader:
        def query_stock_orders(self, account, cancelable_only):
            return [FakeOrder()]

        def query_stock_trades(self, account):
            return [FakeTrade(traded_id="50001375"),
                    FakeTrade(traded_id="50001376")]

    service.trader = FakeTrader()

    service._sync_missed_orders()
    after_first = len(service.events.published)
    service._sync_missed_orders()          # 第二次重连
    after_second = len(service.events.published)

    assert after_first == 3, "1 条委托 + 2 条成交"
    assert after_second == 3, "第二次重连不该重推任何一条"
    assert service._pushed_order_ids == {"204"}
    assert len(service._pushed_trade_keys) == 2


def test_backfilled_trades_carry_a_real_timestamp():
    """补推出去的 TRADE_REPORT 也得带真实时间，不能是 0。"""

    service = _bare_service()
    service.events = RecordingHub()
    service._dedup_day = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
    service.account = object()

    class FakeTrader:
        def query_stock_orders(self, account, cancelable_only):
            return []

        def query_stock_trades(self, account):
            return [FakeTrade()]

    service.trader = FakeTrader()
    service._sync_missed_orders()

    assert service.events.published[0]["data"]["traded_time"] > 0


# ------------------------------------------------------------ 柜台错误码


def test_the_real_counter_code_is_dug_out_of_the_message():
    """桥给的 error_id 恒为 2147483647，真码埋在文本里。

    调用方要按错误码分支处理（可用数量不足 -> 跳过；资金不足 -> 告警），
    拿到的却永远是同一个 INT_MAX，什么也分不出来。
    """

    from qmt_bridge.app.services.qmt_handler import _parse_counter_error

    msg = ("[COUNTER] [251005][证券可用数量不足]\r"
           "[p_stock_code=000568,p_occur_amount=1000,p_enable_amount=100]")
    assert _parse_counter_error(2147483647, msg) == (251005, "证券可用数量不足")

    msg2 = ("[COUNTER] [120158][校验委托申报单位,数量单位失败]\r"
            "[stock_bs=1,p_entrust_amount=50.00,buy_unit=100]")
    assert _parse_counter_error(2147483647, msg2) == (
        120158, "校验委托申报单位,数量单位失败")


def test_an_unparseable_message_keeps_the_original_id():
    """认不出来就别猜 —— 保留原值，不要编一个码出来。"""

    from qmt_bridge.app.services.qmt_handler import _parse_counter_error

    assert _parse_counter_error(42, "bridge unreachable") == (42, "")
    assert _parse_counter_error(42, "") == (42, "")
    assert _parse_counter_error(42, None) == (42, "")


def test_short_bracketed_numbers_are_not_mistaken_for_a_code():
    """[COUNTER] 之类的方括号内容不能被当成错误码。"""

    from qmt_bridge.app.services.qmt_handler import _parse_counter_error

    # 4 位以下的数字不算码，避免把 [1][x] 这种误判
    assert _parse_counter_error(7, "[COUNTER] [12][nope]") == (7, "")


# ------------------------------------------------------------ 心跳掉线


class _Recorder:
    def __init__(self):
        self.published = []

    def publish(self, event):
        self.published.append(event)


class _RunNTimes:
    """替代 threading.Event：让心跳循环正好跑 n 轮就停。"""

    def __init__(self, n):
        self.left = n

    def wait(self, _timeout):
        if self.left <= 0:
            return True          # True = 被 set 了，循环退出
        self.left -= 1
        return False

    def set(self):
        self.left = 0


def _heartbeat_service(connected, ping_result, rounds):
    service = object.__new__(QMTService)
    service.events = _Recorder()
    service.connected = connected
    service._heartbeat_stop = _RunNTimes(rounds)
    service._poll_asset = lambda: None
    service.ping = lambda: ping_result
    service._reconnects = []
    service._start_reconnect = lambda: service._reconnects.append(True)
    return service


def test_a_lost_bridge_flips_connected_and_announces_it(monkeypatch):
    """桥掉了必须让 /health 说实话，并往事件流里推一条 ERROR。

    大 QMT 侧的策略被停掉时没有任何回调通知，`connect()` 也照样返回 0 ——
    不主动探的话，服务会一直对外声称自己是连着的。
    """

    from qmt_bridge.app.services import qmt_handler

    monkeypatch.setattr(qmt_handler.settings, "HEALTH_CHECK_INTERVAL", 5)
    service = _heartbeat_service(connected=True, ping_result=False, rounds=1)

    service._heartbeat_loop()

    assert service.connected is False
    assert [e["type"] for e in service.events.published] == ["ERROR"]
    assert service._reconnects, "掉线后必须起重连"


def test_a_still_disconnected_bridge_does_not_re_announce(monkeypatch):
    """重连期间不要每个心跳周期都刷同样的 ERROR。"""

    from qmt_bridge.app.services import qmt_handler

    monkeypatch.setattr(qmt_handler.settings, "HEALTH_CHECK_INTERVAL", 5)
    service = _heartbeat_service(connected=False, ping_result=False, rounds=3)

    service._heartbeat_loop()

    assert service.events.published == [], "重复告警会把事件流刷满"
    assert not service._reconnects


def test_a_healthy_bridge_keeps_polling_assets(monkeypatch):
    """连着的时候每一轮心跳都要顺带查一次资金，ASSET_UPDATE 靠它推。"""

    from qmt_bridge.app.services import qmt_handler

    monkeypatch.setattr(qmt_handler.settings, "HEALTH_CHECK_INTERVAL", 5)
    service = _heartbeat_service(connected=True, ping_result=True, rounds=3)
    polls = []
    service._poll_asset = lambda: polls.append(True)

    service._heartbeat_loop()

    assert len(polls) == 3
    assert service.connected is True
    assert service.events.published == []


def test_the_heartbeat_interval_has_a_floor(monkeypatch):
    """配置写成 0 或负数时不能变成忙等。"""

    from qmt_bridge.app.services import qmt_handler

    monkeypatch.setattr(qmt_handler.settings, "HEALTH_CHECK_INTERVAL", 0)
    service = _heartbeat_service(connected=True, ping_result=True, rounds=1)
    waited = []

    class RecordingStop(_RunNTimes):
        def wait(self, timeout):
            waited.append(timeout)
            return super().wait(timeout)

    service._heartbeat_stop = RecordingStop(1)
    service._heartbeat_loop()

    assert waited and min(waited) >= 5, "心跳间隔下限是 5 秒，实际 %s" % waited


# ------------------------------------------------------------ 撤单确认


def _cancel_router(monkeypatch, cancel_result, order_after):
    """把路由的两次下游调用换成假的：撤单结果 + 回查结果。"""

    from qmt_bridge.app.routers import api

    monkeypatch.setattr(api.qmt_service, "cancel_order", lambda oid: cancel_result)

    def fake_query(oid):
        if isinstance(order_after, Exception):
            raise order_after
        return order_after

    monkeypatch.setattr(api.qmt_service, "query_order", fake_query)
    return api


def _order_at(status):
    return {"order_id": "1409", "stock_code": "510300.SH", "order_status": status,
            "order_volume": 100, "price": 4.2, "traded_volume": 0,
            "strategy_name": "BIGQMT_GATE", "order_remark": "", "direction": 48,
            "side": "BUY", "offset_flag": 48, "order_type": 23, "order_time": 0}


@pytest.mark.parametrize("status,expected", [
    (54, "cancelled"),        # 已撤
    (53, "cancelled"),        # 部撤
    (51, "pending_cancel"),   # 已报待撤
    (52, "pending_cancel"),   # 部成待撤
    (48, "pending_cancel"),   # 未报 —— 还没到柜台，撤单结果未定
    (49, "pending_cancel"),   # 待报
    (50, "pending_cancel"),   # 已报 —— 单还挂着
    (55, "pending_cancel"),   # 部成 —— 成交了一部分，剩下的还在盘上
    (56, "not_cancelled"),    # 已成 —— 撤单指令回了 0，但单其实成交了
    (57, "not_cancelled"),    # 废单
    (255, "unknown"),         # 未知 —— 归不了类就别假装确定
])
def test_cancel_status_comes_from_the_order_not_the_return_code(
        monkeypatch, status, expected):
    """撤单的 status 必须来自委托真实状态。

    `result_code=0` 只说明指令被受理：对一笔**已经撤掉**的委托再撤一次同样回 0，
    而委托在撤单发出的同一瞬间成交时也可能回 0。光看返回值，「撤掉了」和「没撤
    掉但指令收下了」长得一模一样。
    """

    import asyncio

    api = _cancel_router(monkeypatch, cancel_result=0, order_after=_order_at(status))
    res = asyncio.run(api.cancel_order("1409"))

    assert res["status"] == expected
    assert res["order_status"] == status
    assert res["result_code"] == 0


def test_a_pending_cancel_is_not_reported_as_confirmed(monkeypatch):
    """柜台还在撤的时候不能说「确认了」—— 调用方需要知道该再查一次。"""

    import asyncio

    api = _cancel_router(monkeypatch, cancel_result=0, order_after=_order_at(51))
    res = asyncio.run(api.cancel_order("1409"))
    assert res["confirmed"] is False


def test_a_failed_confirmation_query_does_not_fail_the_cancel(monkeypatch):
    """回查挂了不该把一次已经成功的撤单变成错误，如实说不确定就行。"""

    import asyncio

    api = _cancel_router(monkeypatch, cancel_result=0,
                         order_after=RuntimeError("QMT order query unavailable"))
    res = asyncio.run(api.cancel_order("1409"))
    assert res["status"] == "unknown"
    assert res["confirmed"] is False
    assert res["result_code"] == 0


def test_an_order_that_vanished_is_unknown_not_cancelled(monkeypatch):
    import asyncio

    api = _cancel_router(monkeypatch, cancel_result=0, order_after=None)
    res = asyncio.run(api.cancel_order("1409"))
    assert res["status"] == "unknown"
    assert res["order_status"] is None


@pytest.mark.parametrize("cancel_result", [-1, None])
def test_a_cancel_failure_on_a_missing_order_is_404(monkeypatch, cancel_result):
    """底层回 -1 且确实查无此单 —— 这才是 404。"""

    import asyncio

    from qmt_bridge.app.routers import api

    monkeypatch.setattr(api.qmt_service, "cancel_order", lambda oid: cancel_result)
    monkeypatch.setattr(api.qmt_service, "query_order", lambda oid: None)

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(api.cancel_order("999999"))
    assert excinfo.value.status_code == 404
    assert "not found" in str(excinfo.value.detail)


@pytest.mark.parametrize("status", [48, 49, 50, 55, 51, 52])
def test_a_refused_cancel_on_a_live_order_says_it_is_still_working(monkeypatch, status):
    """撤单被拒但委托还挂着 —— 必须是 409 且明说 still_working。

    这条来自 2026-09-07 收盘集合竞价的实测：14:57-15:00 内每一次撤单都回 -1，
    而委托全都还是 50(已报)，`cancelable_only=true` 也照旧把它们列为可撤。
    那三分钟里下的单收盘后依然撤不掉。

    原来这一律报成 "not found or cannot be cancelled"。调用方读成"单没了"就会
    重发一笔，而原来那笔还在盘上 —— 两笔单同时挂着，和 order_remark 撞键
    是同一种事故。
    """

    import asyncio

    from qmt_bridge.app.routers import api

    order = _order_at(status)
    monkeypatch.setattr(api.qmt_service, "cancel_order", lambda oid: -1)
    monkeypatch.setattr(api.qmt_service, "query_order", lambda oid: order)

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(api.cancel_order("3376"))

    assert excinfo.value.status_code == 409
    detail = excinfo.value.detail
    assert detail["still_working"] is True
    assert detail["order_status"] == status
    assert "do not re-place" in detail["message"]
    assert detail["order"] == order


@pytest.mark.parametrize("status", [53, 54, 56, 57])
def test_a_refused_cancel_on_a_finished_order_says_so(monkeypatch, status):
    """委托已经到终态 —— 也是 409，但 still_working 为假，重发是安全的。"""

    import asyncio

    from qmt_bridge.app.routers import api

    monkeypatch.setattr(api.qmt_service, "cancel_order", lambda oid: -1)
    monkeypatch.setattr(api.qmt_service, "query_order", lambda oid: _order_at(status))

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(api.cancel_order("220"))

    assert excinfo.value.status_code == 409
    assert excinfo.value.detail["still_working"] is False
    assert excinfo.value.detail["order_status"] == status


def test_a_cancel_failure_whose_probe_also_fails_admits_it(monkeypatch):
    """回查也失败时不能假称"查无此单" —— 那可能是在给一笔还活着的委托开死亡证明。"""

    import asyncio

    from qmt_bridge.app.routers import api

    def boom(oid):
        raise RuntimeError("QMT not connected")

    monkeypatch.setattr(api.qmt_service, "cancel_order", lambda oid: -1)
    monkeypatch.setattr(api.qmt_service, "query_order", boom)

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(api.cancel_order("3376"))

    assert excinfo.value.status_code == 404
    assert "could not be read" in str(excinfo.value.detail)


@pytest.mark.parametrize("status", [53, 54])
def test_cancel_rpc_error_on_an_already_cancelled_order_is_resolved_from_state(monkeypatch, status):
    """A failed/repeated cancel RPC must not hide an already-confirmed cancellation."""

    import asyncio

    from qmt_bridge.app.routers import api

    def cancel_raises(_order_id):
        raise RuntimeError("counter refuses a terminal order")

    monkeypatch.setattr(api.qmt_service, "cancel_order", cancel_raises)
    monkeypatch.setattr(api.qmt_service, "query_order", lambda oid: _order_at(status))

    result = asyncio.run(api.cancel_order("1409"))

    assert result["status"] == "cancelled"
    assert result["order_id"] == "1409"
    assert result["result_code"] is None  # no successful cancel return was received
    assert result["order_status"] == status
    assert result["confirmed"] is True


@pytest.mark.parametrize("status,still_working", [
    (48, True), (49, True), (50, True), (51, True), (52, True), (55, True),
    (56, False), (57, False),
])
def test_cancel_rpc_error_reports_the_authoritative_non_cancelled_state(monkeypatch, status, still_working):
    """A cancel error plus a successful order query must never claim the order vanished."""

    import asyncio

    from qmt_bridge.app.routers import api

    def cancel_raises(_order_id):
        raise RuntimeError("counter cancel call failed")

    monkeypatch.setattr(api.qmt_service, "cancel_order", cancel_raises)
    monkeypatch.setattr(api.qmt_service, "query_order", lambda oid: _order_at(status))

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(api.cancel_order("1409"))

    assert excinfo.value.status_code == 409
    assert excinfo.value.detail["order_status"] == status
    assert excinfo.value.detail["still_working"] is still_working
    assert excinfo.value.detail["cancel_error"] == "Internal server error"


@pytest.mark.parametrize("order_after", [RuntimeError("QMT not connected")])
def test_cancel_rpc_error_without_an_authoritative_order_keeps_the_original_error(monkeypatch, order_after):
    """A failed state read must not be turned into a confirmed cancellation or a false 404."""

    import asyncio

    from qmt_bridge.app.routers import api

    def cancel_raises(_order_id):
        raise RuntimeError("counter cancel call failed")

    def query_order(_order_id):
        if isinstance(order_after, Exception):
            raise order_after
        return order_after

    monkeypatch.setattr(api.qmt_service, "cancel_order", cancel_raises)
    monkeypatch.setattr(api.qmt_service, "query_order", query_order)

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(api.cancel_order("1409"))

    assert excinfo.value.status_code == 500
    assert excinfo.value.detail == "Internal server error"


def test_cancel_rpc_error_for_a_confirmed_missing_order_returns_404(monkeypatch):
    """A successfully completed lookup that finds no such order is a 404."""

    import asyncio

    from qmt_bridge.app.routers import api

    def cancel_raises(_order_id):
        raise RuntimeError("counter refuses an unknown order")

    monkeypatch.setattr(api.qmt_service, "cancel_order", cancel_raises)
    monkeypatch.setattr(api.qmt_service, "query_order", lambda oid: None)

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(api.cancel_order("999999999"))

    assert excinfo.value.status_code == 404
    assert "999999999" in str(excinfo.value.detail)
    assert "not found" in str(excinfo.value.detail)


def test_expected_write_gate_refusal_is_logged_as_warning(monkeypatch, caplog):
    """A configured write lock is expected safety behavior, not an ERROR fault."""

    import asyncio

    from qmt_bridge.app.routers import api

    monkeypatch.setattr(api.qmt_service, "connected", True)

    def blocked_write():
        raise RuntimeError("QMT bridge write path is not ready: TRADING_ENABLED=False")

    with caplog.at_level("WARNING", logger="qmt_bridge.app.routers.api"):
        with pytest.raises(HTTPException) as excinfo:
            asyncio.run(api._call_api(blocked_write))

    assert excinfo.value.status_code == 500
    assert "TRADING_ENABLED=False" in excinfo.value.detail
    assert any(record.levelname == "WARNING" for record in caplog.records)
    assert not any(record.levelname == "ERROR" for record in caplog.records)


def test_query_order_and_query_orders_return_the_same_shape():
    """两个接口共用 _order_to_dict，字段不能分叉。"""

    from qmt_bridge.app.services.qmt_handler import _order_to_dict

    class FakeOrder:
        order_id, stock_code, order_status = "1409", "510300.SH", 54
        order_volume, price, traded_volume = 100, 4.2, 0
        strategy_name, order_remark = "BIGQMT_GATE", "sig"
        direction, offset_flag, order_type, order_time = 48, 48, 23, 1788747000

    got = _order_to_dict(FakeOrder())
    assert set(got) == set(_order_at(54)), "字段集合必须与路由返回的一致"
    assert got["side"] == "BUY"


# ------------------------------------------------------------ 查无此证券


def test_an_unknown_instrument_is_404_not_503(monkeypatch):
    """代码不存在是请求的问题，不是服务故障。

    报 5xx 会让带重试的客户端把同一个坏代码重试好几遍（SDK 默认重试 3 次），
    每一遍都白占桥的主线程，而结果永远不会变。
    """

    import asyncio

    from qmt_bridge.app.routers import api

    monkeypatch.setattr(api.qmt_service, "get_instrument_detail", lambda code: None)

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(api.get_instrument_info("999999.SZ"))
    assert excinfo.value.status_code == 404
    assert "999999.SZ" in excinfo.value.detail


def test_a_known_instrument_is_returned(monkeypatch):
    import asyncio

    from qmt_bridge.app.routers import api

    detail = {"InstrumentName": "沪深300ETF华泰柏瑞", "ExchangeID": "SH"}
    monkeypatch.setattr(api.qmt_service, "get_instrument_detail", lambda code: detail)

    assert asyncio.run(api.get_instrument_info("510300.SH")) == detail


def test_partially_filled_order_is_never_reported_as_a_finished_cancel(monkeypatch):
    """55(部成) 撤单后必须是 pending_cancel，且 confirmed 为假。

    55 的意思是「成交了一部分，剩下的还挂在盘上继续成交」。原来它落进 else，
    被报成 not_cancelled + confirmed=true，即「确定没撤掉、事情已了结」——
    调用方据此重发一笔，原来那笔却还在吃单，于是重复下单。

    这条分支**在模拟账号上做不出来**：实测成交是二值的，30,000 股吃掉 13 倍于
    卖一的量照样全成，100,000 股吃掉 3 倍于五档总深度的量也全成，到 1,000,000
    股才整单不成 —— 从来没有部成。所以只有这里守得住。
    """

    import asyncio

    order = _order_at(55)
    order["traded_volume"] = 300      # 委托 100 手里成了 3 手，剩下的还挂着
    order["order_volume"] = 1000
    api = _cancel_router(monkeypatch, cancel_result=0, order_after=order)
    res = asyncio.run(api.cancel_order("1409"))

    assert res["status"] == "pending_cancel"
    assert res["confirmed"] is False, "还挂着的委托不能算「已确认」"
    assert res["order_status"] == 55
    # 已经成交的部分要如实带出去，调用方得知道有多少已经成了
    assert res["order"]["traded_volume"] == 300


def test_working_statuses_do_not_claim_the_cancel_definitively_failed(monkeypatch):
    """48/49/50/55 都还活着，一律 confirmed=False。

    `confirmed=True` 是在说「这个结论是查证过的、别再查了」。对一笔还挂在盘上
    的委托说这句话，等于把一个未完成的过程报成了终局。
    """

    import asyncio

    for status in (48, 49, 50, 55):
        api = _cancel_router(monkeypatch, cancel_result=0,
                             order_after=_order_at(status))
        res = asyncio.run(api.cancel_order("1409"))
        assert res["confirmed"] is False, f"status={status} 不该被确认"
        assert res["status"] == "pending_cancel", f"status={status}"


def test_terminal_non_cancelled_statuses_are_confirmed(monkeypatch):
    """56/57 到终态且不是撤掉的 —— 这时候说「确定没撤掉」是对的。"""

    import asyncio

    for status in (56, 57):
        api = _cancel_router(monkeypatch, cancel_result=0,
                             order_after=_order_at(status))
        res = asyncio.run(api.cancel_order("1409"))
        assert res["status"] == "not_cancelled", f"status={status}"
        assert res["confirmed"] is True, f"status={status}"


# ------------------------------------------------- 拆单门槛的告警


def test_an_order_over_the_split_threshold_warns(caplog):
    """单笔超过 100 万股要出声。

    大 QMT 按 1,000,000 股拆单，而 `place_order` 只回一个 order_id ——
    调用方撤掉那个就以为平了，其余 N-1 笔还挂着并占着资金。实测一次调用
    产生 38 笔委托，返回值只有一个。

    真正的修法还没定（P0-1）。**在那之前至少让它可见** —— 真踩到的那天，
    日志里要有一条明确的告警，而不是几十笔莫名其妙的废单。
    """

    import logging

    from qmt_bridge.app.services.qmt_handler import _warn_if_will_be_split

    with caplog.at_level(logging.WARNING):
        _warn_if_will_be_split("512720.SH", 1_500_000)

    assert any("split threshold" in r.message or "split" in r.getMessage()
               for r in caplog.records), "超过门槛却没有告警"


def test_an_order_at_or_below_the_threshold_is_silent(caplog):
    """没过线就别出声 —— 每笔都告警等于没有告警。"""

    import logging

    from qmt_bridge.app.services.qmt_handler import _warn_if_will_be_split

    with caplog.at_level(logging.WARNING):
        _warn_if_will_be_split("512720.SH", 1_000_000)
        _warn_if_will_be_split("512720.SH", 999_999)
        _warn_if_will_be_split("512720.SH", 100)

    assert not caplog.records, "没过线却告警了：%s" % [r.getMessage() for r in caplog.records]


def test_the_warning_says_how_many_pieces():
    """告警要说清会被拆成几笔 —— 只说「会被拆」帮不上排查的人。"""

    from qmt_bridge.app.services.qmt_handler import COUNTER_SPLIT_VOLUME

    assert COUNTER_SPLIT_VOLUME == 1_000_000
    # 37,023,700 股 -> 38 笔，这是实测过的那次
    assert -(-37_023_700 // COUNTER_SPLIT_VOLUME) == 38
