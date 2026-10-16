"""Only proven pre-sender cancellation failures are classified as unsent."""
import pytest
from test_core_provider import make, ACCOUNT, DAY
from qmt_bridge.cancel_dispatch import CancelNotDispatched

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
