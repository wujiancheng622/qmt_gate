"""Broker-link gate: QMT message log (real line formats from 2026-10-19/20) + core account status."""
from pathlib import Path

import pytest
from test_shared_execution_offline import make_coordinator, buy, FakeBroker  # noqa: F401

from qmt_bridge.app.services.broker_link import BrokerLinkGate, log_state
from qmt_bridge.app.services.shared_account import AdmissionRejected

PFX = "[INFO] [0x00004530] [0x00007a9c] [time: 1792399424546] [msg service] msg: "
DOWN = "2026-10-19 13:13:44,546 " + PFX + "账号 [8880000001] 登录失败, 登录失败，连接断开, account: 2____10125"
DISC = "2026-10-19 13:13:44,546 " + PFX + "与 [国金QMT交易端模拟] 服务的连接已断开, 系统正在自动重连!, account: "
RETRY = "2026-10-19 13:13:47,589 " + PFX + "与 [国金QMT交易端模拟] 服务重连失败!, account: "
RECONN = "2026-10-19 13:29:01,000 " + PFX + "与 [国金QMT交易端模拟] 服务重连成功!, account: "
INIT = "2026-10-19 13:29:02,000 " + PFX + "账号 [8880000001] 登录失败, 初始化中, account: 2"
UP = "2026-10-19 13:29:04,931 " + PFX + "账号 [8880000001] 登录成功!, account: 2____10125"
REFUSED = "2026-10-19 13:24:08,000 " + PFX + "[函数交易]　函数: passorder, 存在未登录的账号, 不能下单!, account: "
NOISE = "2026-10-19 07:00:46,440 " + PFX + "全推行情疑似延迟2374秒，请检查网络状态, account: "
ORDER = "2026-10-19 13:12:00,000 " + PFX + "账号 [8880000001] 下单, 指定价 [7.03] 买入 [SH600036] 100, account: "


def write(folder: Path, day: str, *lines: str):
    (folder / f"XtClient_Message_{day}.log").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_down_then_up_follows_the_newest_event(tmp_path):
    write(tmp_path, "20261019", NOISE, ORDER, DISC, DOWN, RETRY)
    ok, why = log_state(str(tmp_path), "20261019")
    assert not ok and "13:13:47" in why
    write(tmp_path, "20261019", DOWN)
    assert "8880000001" not in log_state(str(tmp_path), "20261019")[1]          # account number is masked
    write(tmp_path, "20261019", NOISE, DISC, DOWN, RETRY, RECONN, INIT)
    assert log_state(str(tmp_path), "20261019")[0] is False    # service back, account still initialising
    write(tmp_path, "20261019", NOISE, DISC, DOWN, RETRY, RECONN, INIT, UP)
    assert log_state(str(tmp_path), "20261019") == (True, "")


def test_qmt_refusing_passorder_counts_as_down(tmp_path):
    write(tmp_path, "20261019", UP, REFUSED)
    assert log_state(str(tmp_path), "20261019")[0] is False


def test_yesterdays_outage_still_counts_until_a_login_today(tmp_path):
    write(tmp_path, "20261018", UP, DOWN)
    write(tmp_path, "20261019", NOISE)               # today's file has no login lines yet
    assert log_state(str(tmp_path), "20261019")[0] is False
    write(tmp_path, "20261019", NOISE, UP)
    assert log_state(str(tmp_path), "20261019")[0] is True


def test_nothing_recorded_is_open_but_unreadable_directory_is_closed(tmp_path):
    write(tmp_path, "20261019", NOISE, ORDER)
    assert log_state(str(tmp_path), "20261019") == (True, "")
    ok, why = log_state(str(tmp_path / "missing"), "20261019")
    assert not ok and "unreadable" in why


def test_gate_core_status_can_only_close_and_is_cached(tmp_path):
    import time
    write(tmp_path, "20261019", UP)
    t0 = time.mktime((2026, 10, 19, 13, 30, 0, 0, 0, -1))
    now, status, calls = [t0], [0], []
    gate = BrokerLinkGate(str(tmp_path), lambda: calls.append(1) or status[0], ttl=2.0, clock=lambda: now[0])
    assert gate.reason() is None and gate.reason() is None and len(calls) == 1      # cached
    status[0], now[0] = 3, t0 + 3
    assert "status 3" in gate.reason()
    status[0], now[0] = 0, t0 + 6
    assert gate.reason() is None

    def boom():
        raise TimeoutError("pipe")
    assert BrokerLinkGate(str(tmp_path), boom, ttl=0, clock=lambda: t0).reason() is None   # no information, not closed


class DownBroker(FakeBroker):
    def submit_block_reason(self):
        return "broker counter link down (QMT log 2026-10-19 13:13:44)"


def test_a_closed_gate_is_a_durable_not_submitted_refusal_that_keeps_funds_free(make_coordinator):  # noqa: F811
    ledger, broker, sender = make_coordinator(DownBroker())
    before = ledger.view("etf_probe")
    with pytest.raises(AdmissionRejected) as caught:
        sender.submit("etf_probe", buy("gate-1"))
    assert "link down" in str(caught.value) and caught.value.intent_id
    assert broker.calls == []                                     # nothing reached the broker
    after = ledger.view("etf_probe")
    assert after["reserved_cash"] == before["reserved_cash"] and after["available_cash"] == before["available_cash"]
    assert not ledger.has_pending_intents()
