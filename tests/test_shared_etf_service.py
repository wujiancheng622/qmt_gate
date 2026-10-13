"""Hand-computable service signals and broker-share decisions."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from scripts.shared_etf_service import action, pick, broker_session
from scripts.shared_etf_service import confirmed_zero_cancel
from types import SimpleNamespace
import asyncio
import json


def history(values):
    return [{"time": datetime(2026,9,day,15,tzinfo=ZoneInfo("Asia/Shanghai")).timestamp()*1000,
             "close": value} for day,value in enumerate(values,start=20)]


@pytest.mark.parametrize("change,accepted", [({}, True), ({"state":"UNKNOWN"},False),
    ({"filled":50},False), ({"strategy_id":"policy"},False), ({"trade_day":"20261012"},False),
    ({"children":[]},False), ({"children":[{"quantity":100,"status":56,"reported_filled":100}]},False)])
def test_retry_requires_owned_same_day_zero_fill_cancel(change,accepted):
    progress={"strategy_id":"etf_probe","state":"DONE","filled":0,"side":"SELL",
              "security":"510300.SH","trade_day":"20261013","quantity":100,
              "children":[{"quantity":100,"status":54,"reported_filled":0}],**change}
    assert confirmed_zero_cancel(progress,"SELL","510300.SH","20261013") is accepted


@pytest.mark.parametrize("already_retried", [False, True])
def test_zero_cancel_creates_one_distinct_bounded_attempt(monkeypatch,tmp_path,already_retried):
    from scripts import shared_etf_service as service
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return cls(2026,10,13,10,tzinfo=ZoneInfo("Asia/Shanghai"))
    key="etfsvc:20261013:SELL:510300.SH"
    class Client:
        calls=[]
        def __init__(self,*args):pass
        async def get_health(self):return {"connected":True,"server_package_dir":"offline模拟"}
        async def get_strategy_pending_intents(self,*args):return {"intents":[]}
        async def get_strategy_order(self,*args):return {"strategy_id":"etf_probe","request_id":key+(':retry1' if already_retried else ''),
            "state":"DONE","filled":0,"side":"SELL","security":"510300.SH","trade_day":"20261013",
            "quantity":100,"children":[{"quantity":100,"status":54,"reported_filled":0}]}
        async def get_strategy_account(self,*args):return {"trading_enabled":True,"blocked":False,
            "available_cash":"500000","positions":[{"security":"510300.SH","quantity":100,"sellable":100}]}
        async def get_trading_calendar(self,*args):return ["20261013"]
        async def get_kline(self,code,**kwargs):return {"bars":history([10,10,10,10,10,11])}
        async def get_tick(self,*args):return {"bidPrice":[4.4],"askPrice":[4.401]}
        async def get_instrument_info(self,*args):return {"PriceTick":.001,"UpStopPrice":4.84}
        async def submit_strategy_order(self,owner,token,body):
            self.calls.append(body);return {"intent_id":"retry","status":"UNKNOWN"}
    monkeypatch.setattr(service,"ROOT",tmp_path);monkeypatch.setattr(service,"datetime",Clock)
    monkeypatch.setattr(service,"QMTClient",Client)
    monkeypatch.setattr(service,"dotenv_values",lambda _: {"SHARED_ACCOUNT_MODE":"enforced",
        "SHARED_ACCOUNT_ORDER_WRITES_ENABLED":"True","ACCOUNT_ID":"8880656477",
        "SHARED_ACCOUNT_TOKENS_JSON":json.dumps({"etf_probe":"x"*32})})
    (tmp_path/"data").mkdir()
    old={"request_id":key,"limit_price":"4.4"}
    (tmp_path/"data/shared_etf_service.json").write_text(json.dumps({"requests":{key:old},
        "completed_days":[],"last_submission":{"intent_id":"old"}}))
    args=SimpleNamespace(validation_rotation_day="20261013",validation_target="510500.SH",
                         simulation_confirmed=True,seconds=0,once=True)
    asyncio.run(service.run(args))
    if already_retried:
        assert not Client.calls
        state=json.loads((tmp_path/"data/shared_etf_service.json").read_text())
        assert state["status"]=="STOPPED_KNOWN_UNFILLED"
        assert state["requests"]=={key:old}
        assert "20261013" not in state["completed_days"]
        return
    assert len(Client.calls)==1
    assert Client.calls[0]["request_id"]==key+":retry1" and Client.calls[0]["volume"]==100
    assert Client.calls[0]["limit_price"]==Client.calls[0]["send_price"]=="0"
    state=json.loads((tmp_path/"data/shared_etf_service.json").read_text())
    assert state["requests"][key]==old
    assert "20261013" not in state["completed_days"]
    # A lost submission response followed by restart reuses the exact durable
    # retry body, even when the last ACK still refers to the original cancel.
    state["last_submission"]={"intent_id":"old"}
    (tmp_path/"data/shared_etf_service.json").write_text(json.dumps(state))
    asyncio.run(service.run(args))
    assert Client.calls[1]==Client.calls[0]


def test_accounting_review_hold_survives_restart_without_an_order(monkeypatch,tmp_path):
    from scripts import shared_etf_service as service
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return cls(2026,10,13,10,tzinfo=ZoneInfo("Asia/Shanghai"))
    class Client:
        reads=0
        def __init__(self,*args):pass
        async def get_health(self):return {"connected":True,"server_package_dir":"offline模拟"}
        async def get_strategy_pending_intents(self,*args):return {"intents":[]}
        async def get_strategy_account(self,*args):
            Client.reads+=1
            return {"trading_enabled":True,"blocked":False,"available_cash":"500000","positions":[]}
        async def submit_strategy_order(self,*args):raise AssertionError("held service must never submit")
    monkeypatch.setattr(service,"ROOT",tmp_path);monkeypatch.setattr(service,"datetime",Clock)
    monkeypatch.setattr(service,"QMTClient",Client)
    monkeypatch.setattr(service,"dotenv_values",lambda _: {"SHARED_ACCOUNT_MODE":"enforced",
        "SHARED_ACCOUNT_ORDER_WRITES_ENABLED":"True","ACCOUNT_ID":"8880656477",
        "SHARED_ACCOUNT_TOKENS_JSON":json.dumps({"etf_probe":"x"*32})})
    (tmp_path/"data").mkdir()
    path=tmp_path/"data/shared_etf_service.json"
    path.write_text(json.dumps({"requests":{},"completed_days":[],"operator_hold_reason":"fee evidence differs"}))
    args=SimpleNamespace(validation_rotation_day="20261013",validation_target="510500.SH",
                         simulation_confirmed=True,seconds=0,once=True)
    for _ in range(2):
        asyncio.run(service.run(args))
        state=json.loads(path.read_text())
        assert state["status"]=="WAITING_OPERATOR_REVIEW"
        assert state["operator_hold_reason"]=="fee evidence differs"
        assert not state["requests"] and not state["completed_days"]
    assert Client.reads==2


def test_completed_momentum_is_hand_computable_and_order_independent():
    a,b = history([10,10,10,10,10,11]),history([20,20,20,20,20,21])
    a.append({"time":datetime(2026,10,12,tzinfo=ZoneInfo("Asia/Shanghai")).timestamp()*1000,"close":99999})
    result=pick({"510300.SH":list(reversed(a)),"510500.SH":b},"20261012")
    assert result == ("510300.SH",{"510300.SH":"0.1","510500.SH":"0.05"})


@pytest.mark.parametrize("quantity,sellable,expected",[(0,0,("BUY","510500.SH")),(100,0,None),(100,100,("SELL","510300.SH"))])
def test_rotation_waits_for_confirmed_t_plus_one_sellability(quantity,sellable,expected):
    view={"trading_enabled":True,"blocked":False,"positions":[{"security":"510300.SH","quantity":quantity,"sellable":sellable}]}
    assert action(view,"510500.SH") == expected


@pytest.mark.parametrize("qty",[1,200,1000])
def test_service_never_scales_unexpected_holdings(qty):
    with pytest.raises(RuntimeError):
        action({"trading_enabled":True,"positions":[{"security":"510300.SH","quantity":qty,"sellable":qty}]},"510500.SH")


def test_duplicate_day_or_missing_history_cannot_generate_a_signal():
    a=history([10,10,10,10,10,11]); a.append(a[0])
    with pytest.raises(ValueError): pick({"510300.SH":a,"510500.SH":a},"20261012")
    with pytest.raises(ValueError): pick({"510300.SH":a[:5],"510500.SH":a[:5]},"20261012")


@pytest.mark.parametrize("hour,minute,expected",[(8,45,False),(9,29,False),(9,30,True),(11,30,False),(12,0,False),(13,0,True),(15,0,False),(23,0,False)])
def test_maintenance_lunch_and_closed_hours_never_read_broker_snapshots(hour,minute,expected):
    assert broker_session(datetime(2026,10,12,hour,minute,tzinfo=ZoneInfo("Asia/Shanghai"))) is expected


@pytest.mark.parametrize("sellable",[0,100,None])
def test_dated_validation_waits_for_unlock_and_sends_sell_before_any_buy(monkeypatch,tmp_path,sellable):
    from scripts import shared_etf_service as service
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return cls(2026,10,13,10,tzinfo=ZoneInfo("Asia/Shanghai"))
    class Client:
        calls=[]
        def __init__(self,*args):pass
        async def get_health(self):return {"connected":True,"server_package_dir":"offline模拟"}
        async def get_strategy_pending_intents(self,*args):return {"intents":[]}
        async def get_strategy_account(self,*args):
            return {"trading_enabled":True,"blocked":False,"available_cash":"500000",
                    "positions":[{"security":"510300.SH","quantity":100,"sellable":sellable}] if sellable is not None else []}
        async def get_trading_calendar(self,*args):return ["20261013"]
        async def get_kline(self,code,**kwargs):return {"bars":history([10,10,10,10,10,11] if code=="510300.SH" else [20,20,20,20,20,21])}
        async def get_tick(self,*args):return {"bidPrice":[4.4],"askPrice":[4.401]}
        async def get_instrument_info(self,*args):return {"PriceTick":0.001}
        async def submit_strategy_order(self,owner,token,body):
            self.calls.append(body);return {"intent_id":"offline-intent","status":"UNKNOWN"}
    monkeypatch.setattr(service,"ROOT",tmp_path)
    monkeypatch.setattr(service,"datetime",Clock)
    monkeypatch.setattr(service,"QMTClient",Client)
    monkeypatch.setattr(service,"dotenv_values",lambda _: {
        "SHARED_ACCOUNT_MODE":"enforced","SHARED_ACCOUNT_ORDER_WRITES_ENABLED":"True",
        "ACCOUNT_ID":"8880656477","SHARED_ACCOUNT_TOKENS_JSON":json.dumps({"etf_probe":"x"*32})})
    args=SimpleNamespace(validation_rotation_day="20261013",validation_target="510500.SH",simulation_confirmed=True,seconds=0,once=True)
    asyncio.run(service.run(args))
    state=json.loads((tmp_path/"data/shared_etf_service.json").read_text())
    assert state["signal_winner"]=="510300.SH"
    assert state["winner"]=="510500.SH"
    if sellable==0:
        assert Client.calls==[]
        assert state["status"]=="WAITING_T_PLUS_ONE"
        assert "20261013" not in state["completed_days"]
    else:
        assert len(Client.calls)==1
        assert Client.calls[0]["direction"]==(23 if sellable is None else 24)
        assert Client.calls[0]["volume"]==100
        assert Client.calls[0]["stock_code"]==("510500.SH" if sellable is None else "510300.SH")
        assert "20261013" not in state["completed_days"]


@pytest.mark.parametrize("mode", ["done", "pending", "offline"])
def test_display_recovery_requires_authenticated_terminal_evidence(mode):
    from scripts import shared_etf_service as service
    class Client:
        async def get_health(self):
            if mode == "offline":
                raise TimeoutError("offline")
            return {"connected": True, "server_package_dir": "offline模拟"}
        async def get_strategy_pending_intents(self, *args):
            return {"intents": [{"intent_id": "one"}] if mode == "pending" else []}
        async def get_strategy_order(self, *args):
            return {"state": "DONE" if mode == "done" else "UNKNOWN"}
    state = {"last_error": "old transport fault", "consecutive_failures": 7,
             "last_submission": {"intent_id": "one", "status": "UNKNOWN"},
             "requests": {"stable-request": {"volume": 100}}, "completed_days": ["20261012"]}
    now = datetime(2026, 10, 12, 18, tzinfo=ZoneInfo("Asia/Shanghai"))
    if mode == "offline":
        with pytest.raises(TimeoutError):
            asyncio.run(service.recover_display(Client(), "x"*32, state, now))
    else:
        asyncio.run(service.recover_display(Client(), "x"*32, state, now))
    if mode == "done":
        assert "last_error" not in state
        assert state["last_recovered_error"] == "old transport fault"
        assert state["consecutive_failures"] == 0
        assert state["last_submission"]["status"] == "DONE"
    else:
        assert state["last_error"] == "old transport fault"
        assert state["consecutive_failures"] == 7
    assert state["requests"] == {"stable-request": {"volume": 100}}
    assert state["completed_days"] == ["20261012"]
