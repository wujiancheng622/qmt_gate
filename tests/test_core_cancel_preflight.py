"""Only proven pre-sender cancellation failures are classified as unsent."""
import pytest
from test_core_provider import make, ACCOUNT, DAY
from qmt_bridge.cancel_dispatch import CancelNotDispatched
from qmt_bridge.core_broker import CancelStillWorking

PARAMS = dict(account_id=ACCOUNT, account_type="STOCK", market="", order_sysid="original-child")

@pytest.mark.parametrize("state", ["unstarted", "unarmed", "events_lost", "boot_changed", "closed"])
def test_local_cancel_failure_carries_identity_and_never_enters_financial_sender(state):
    p,t,c=make()
    try:
        if state != "unstarted":p.start(object())
        if state in ("events_lost","boot_changed"):
            p.arm_writes()
            if state == "events_lost":c._client_handle=None
            else:t.info["execution_authorization"]["session_id"]="changed-boot"
        if state == "closed":p.stop()
        with pytest.raises(CancelNotDispatched) as caught:
            p.trader.client.call("cancel_order_stock_sysid",PARAMS)
        e=caught.value
        assert (e.account_id,e.trade_day,e.order_id)==(ACCOUNT,DAY,"original-child")
        assert not any(x["method"] in ("cancel_order","submit_order") for x in t.calls)
    finally:p.stop()

@pytest.mark.parametrize("failure",[TimeoutError("lost reply"),OSError("write/read failure")])
def test_sender_entered_failure_is_never_reclassified_unsent(failure):
    p,t,c=make();p.start(object());p.arm_writes()
    original=t._write
    def entered(handle,payload):
        original(handle,payload)
        if t.request["method"]=="cancel_order":raise failure
    t._write=entered
    try:
        with pytest.raises(type(failure)) as caught:p.trader.client.call("cancel_order_stock_sysid",PARAMS)
        assert not isinstance(caught.value,CancelNotDispatched)
        assert sum(x["method"]=="cancel_order" for x in t.calls)==1
        assert p._armed is False
    finally:p.stop()

def test_changed_account_is_not_a_valid_original_unsent_proof():
    p,t,c=make();p.start(object())
    try:
        with pytest.raises(Exception) as caught:p.trader.client.call("cancel_order_stock_sysid",dict(PARAMS,account_id="different"))
        assert not isinstance(caught.value,CancelNotDispatched)
        assert not any(x["method"]=="cancel_order" for x in t.calls)
    finally:p.stop()


@pytest.mark.parametrize(("enabled", "message", "isolated"), [
    (True, "cancel was not confirmed after 313 lookup(s): order original-child is still status 50", True),
    (True, "cancel was not confirmed after 68 lookup(s): order original-child is still status 55", True),
    (False, "cancel was not confirmed after 313 lookup(s): order original-child is still status 50", False),
    (True, "cancel was not confirmed after 313 lookup(s): order wrong-child is still status 50", False),
    (True, "cancel was not confirmed after 313 lookup(s): order original-child is still status 56", False),
    (True, "cancel status lookup failed after 63 lookup(s): unavailable", False),
    (True, "cancel was not confirmed: order original-child was not found after 63 lookup(s)", False),
])
def test_only_same_working_child_keeps_simulation_writes_armed(enabled, message, isolated):
    from test_core_provider import ORDER
    import json

    provider, transport, _ = make(isolate_working_cancel=enabled)
    read = transport._read_with_watchdog

    def cancel_reply(handle, timeout):
        reply = json.loads(read(handle, timeout))
        if reply["method"] == "cancel_order":
            reply["data"] = {"success": False, "message": message}
        return json.dumps(reply).encode()

    transport._read_with_watchdog = cancel_reply
    provider.start(object())
    provider.arm_writes()
    try:
        with pytest.raises(TimeoutError, match="reconcile without retry") as caught:
            provider.trader.client.call("cancel_order_stock_sysid", PARAMS)
        if isolated:
            assert isinstance(caught.value, CancelStillWorking)
            assert provider._armed
            provider.trader.client.call("order_stock", ORDER)
            assert sum(row["method"] == "submit_order" for row in transport.calls) == 1
        else:
            assert not provider._armed
        assert sum(row["method"] == "cancel_order" for row in transport.calls) == 1
    finally:
        provider.stop()
