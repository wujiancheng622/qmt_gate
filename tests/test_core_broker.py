import copy
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from qmt_bridge.core_broker import CoreRpcClient
from qmt_bridge.pipe_control import PipeControlError


ACCOUNT = "12345678"
DAY = "20261015"
ORDER = dict(account_id=ACCOUNT, account_type="STOCK", stock_code="002236.SZ",
             order_type=23, order_volume=100, price_type=11, price=15.01,
             strategy_name="policy", order_remark="original-coordinator-intent")


class Control:
    account_id = ACCOUNT
    def __init__(self):
        self.calls = []
        self.error = None
        self.response = {"native": "unchanged"}
    def call(self, method, params, request_id=None):
        self.calls.append((method, copy.deepcopy(params), request_id))
        if self.error:
            raise self.error
        return self.response


def test_sdk_aliases_types_and_dict_positions_preserved_without_input_mutation():
    control = Control()
    seen = []
    client = CoreRpcClient(control, ACCOUNT, DAY, observe=lambda method, raw: seen.append((method, raw)))
    raw = {"002236.SZ": {"volume": 100, "available": 0}}
    control.response = raw
    assert client.call("query_stock_positions", {"account_id": ACCOUNT}) is raw
    assert control.calls[-1][0] == "get_positions"
    assert seen[-1] == ("get_positions", raw)
    for alias, canonical in (("query_stock_asset", "get_asset"), ("query_stock_orders", "query_orders"),
                             ("query_stock_trades", "query_trades")):
        client.call(alias)
        assert control.calls[-1][0] == canonical
    before = copy.deepcopy(ORDER)
    client.call("order_stock", ORDER, account_id=ACCOUNT)
    assert ORDER == before and control.calls[-1][0] == "submit_order"
    assert control.calls[-1][1]["price"] == 15.01
    assert type(control.calls[-1][1]["order_volume"]) is int
    assert not hasattr(client, "call_tracked")


def test_financial_request_identity_stable_but_day_and_contract_bound():
    first, second = Control(), Control()
    a, b = CoreRpcClient(first, ACCOUNT, DAY), CoreRpcClient(second, ACCOUNT, DAY)
    a.call("order_stock", ORDER)
    b.call("order_stock", ORDER)
    assert first.calls[-1][2] == second.calls[-1][2]
    CoreRpcClient(second, ACCOUNT, "20261016").call("order_stock", ORDER)
    assert first.calls[-1][2] != second.calls[-1][2]
    with pytest.raises(ValueError, match="changed parameters"):
        a.call("order_stock", dict(ORDER, price=15.02))
    assert len(first.calls) == 1
    cancel = dict(account_id=ACCOUNT, account_type="STOCK", market="", order_sysid="3819")
    a.call("cancel_order_stock_sysid", cancel)
    assert first.calls[-1][0] == "cancel_order" and "market" not in first.calls[-1][1]
    assert first.calls[-1][2] != first.calls[0][2] and cancel["market"] == ""


@pytest.mark.parametrize("params", [
    {"market": "SH", "order_sysid": "3819"}, {"market": None, "order_sysid": "3819"},
    {"order_sysid": "3819", "order_id": "different"}, {"order_sysid": 3819},
])
def test_unsupported_or_ambiguous_cancel_fails_before_controller(params):
    control = Control()
    with pytest.raises(ValueError):
        CoreRpcClient(control, ACCOUNT, DAY).call("cancel_order_stock_sysid", params)
    assert not control.calls


@pytest.mark.parametrize("field", ["order_volume", "order_type", "price_type", "price"])
def test_boolean_economic_values_rejected_before_controller(field):
    control = Control()
    with pytest.raises(ValueError):
        CoreRpcClient(control, ACCOUNT, DAY).call("order_stock", dict(ORDER, **{field: True}))
    assert not control.calls


def test_account_identity_is_immutable_and_checked_every_call():
    control = Control()
    client = CoreRpcClient(control, ACCOUNT, DAY)
    with pytest.raises(AttributeError):
        client.account_id = "other"
    with pytest.raises(PipeControlError):
        client.call("query_stock_positions", account_id="other")
    with pytest.raises(PipeControlError):
        client.call("query_stock_positions", {"account_id": "other"})
    control.account_id = "other"
    with pytest.raises(PipeControlError):
        client.call("ping")
    assert not control.calls


@pytest.mark.parametrize("error", [TimeoutError("unknown"), PipeControlError("bad response envelope")])
def test_response_failures_propagate_without_automatic_retry(error):
    control = Control()
    control.error = error
    client = CoreRpcClient(control, ACCOUNT, DAY)
    with pytest.raises(type(error)):
        client.call("order_stock", ORDER)
    assert len(control.calls) == 1


@pytest.mark.parametrize("message", [
    "cancel was not confirmed after 63 lookup(s): order example is still status 50",
    "  Cancel was not confirmed after 1 lookup(s): no terminal status  ",
    "cancel status lookup failed after 63 lookup(s): unavailable",
    "cancel was not confirmed: order example was not found after 63 lookup(s)",
])
def test_unconfirmed_cancel_response_is_unknown_and_never_retried(message):
    control = Control()
    control.response = {"success": False, "message": message}
    observed = []
    client = CoreRpcClient(control, ACCOUNT, DAY,
                           observe=lambda method, result: observed.append((method, result)))
    with pytest.raises(TimeoutError, match="unconfirmed; reconcile without retry"):
        client.call("cancel_order_stock_sysid", {"market": "", "order_sysid": "example"})
    assert len(control.calls) == 1 and control.calls[0][0] == "cancel_order"
    assert observed == [("cancel_order", control.response)]


@pytest.mark.parametrize("response", [
    {"success": True, "message": "terminal cancel confirmed"},
    {"success": False, "message": "native cancel explicitly refused"},
    {"success": False, "message": "cancel returned false"},
    {"success": False, "message": "order is terminal status 56"},
    {"success": False, "message": "order is terminal status 57"},
    {"success": False, "message": "cancel was not confirmed: order example reached status 56"},
    {"success": False, "message": "cancel was not confirmed: order example reached status 57"},
])
def test_confirmed_or_explicitly_refused_cancel_keeps_sdk_contract(response):
    control = Control()
    control.response = response
    client = CoreRpcClient(control, ACCOUNT, DAY)
    assert client.call("cancel_order_stock_sysid", {"market": "", "order_sysid": "example"}) is response
    assert len(control.calls) == 1


def test_real_065_sdk_field_mapping_uses_canonical_facade_in_disposable_process():
    root = Path(__file__).resolve().parents[1]
    upstream = root / "data/demo_pipe_20261014/upstream/src"
    if not (upstream / "bigqmt_signal_trader/xtquant_compat.py").is_file():
        pytest.skip("private pinned .65 SDK source is unavailable")
    child = r'''
import copy,json,pathlib,sys,types
root=pathlib.Path(sys.argv[1]);upstream=root/'data/demo_pipe_20261014/upstream/src'
sys.path.insert(0,str(root/'src'));sys.path.insert(0,str(upstream))
config=types.ModuleType('bigqmt_signal_trader_client_config')
config.BIGQMT_ACCOUNT_ID='12345678'
config.BIGQMT_REDIS_CONFIG={'transport':'pipe','redis_enabled':False,'pipe':{'pipe_name':'offline-no-connect'},'local_cache_enabled':False,'formula_server':{'enabled':False}}
sys.modules[config.__name__]=config
from bigqmt_signal_trader.xtquant_compat import BigQmtXtTrader,StockAccount
from bigqmt_signal_trader.transports.pipe_transport import NamedPipeTransport
def forbidden(*a,**k):raise AssertionError('actual pipe connection forbidden')
NamedPipeTransport._client_handle=forbidden
from qmt_bridge.core_broker import CoreRpcClient
class Control:
 account_id='12345678'
 def __init__(self):self.calls=[];self.cancel_response={'success':True}
 def call(self,method,params,request_id=None):
  self.calls.append((method,copy.deepcopy(params),request_id))
  if method=='get_asset':return {'cash':1000,'total_asset':2501,'frozen_cash':0,'market_value':1501}
  if method=='get_positions':return {'002236.SZ':{'stock_code':'002236.SZ','volume':100,'available':0,'cost':15.01,'market_value':1501}}
  if method=='query_orders':return [{'order_sys_id':'3819','stock_code':'002236.SZ','volume':100,'traded_volume':100,'status':56,'price':15.01,'action':'BUY'}]
  if method=='query_trades':return [{'order_sys_id':'3819','stock_code':'002236.SZ','trade_id':'actual-wire-id','volume':100,'price':15.01,'amount':1501,'commission':0.31521,'action':'BUY'}]
  if method=='submit_order':return {'order_sys_id':'offline-3819'}
  if method=='cancel_order':return self.cancel_response
  raise AssertionError(method)
c=Control();facade=CoreRpcClient(c,c.account_id,'20261015')
t=BigQmtXtTrader(account_id=c.account_id,redis_config=config.BIGQMT_REDIS_CONFIG)
t.client=facade;a=StockAccount(c.account_id,'STOCK')
assert t.query_stock_asset(a).cash==1000
p=t.query_stock_positions(a);assert len(p)==1 and p[0].volume==100 and p[0].can_use_volume==0
o=t.query_stock_orders(a);assert len(o)==1 and o[0].order_volume==100 and o[0].traded_volume==100
tr=t.query_stock_trades(a);assert len(tr)==1 and tr[0].traded_amount==1501 and tr[0].commission==0.31521
oid=t.order_stock(a,'002236.SZ',23,100,11,15.01,'policy','original-intent')
assert str(oid)=='offline-3819'
assert t.cancel_order_stock_sysid(a,'',str(oid))==0
assert [m for m,p,r in c.calls]==['get_asset','get_positions','query_orders','query_trades','submit_order','cancel_order']
assert not hasattr(facade,'call_tracked') and 'market' not in c.calls[-1][1]
assert c.calls[-2][1]['order_volume']==100 and c.calls[-2][1]['price']==15.01
c.cancel_response={'success':False,'message':'native cancel explicitly refused'}
before=len(c.calls)
assert t.cancel_order_stock_sysid(a,'','explicit-refusal')==-1
assert len(c.calls)==before+1
for index,message in enumerate((
 'cancel was not confirmed after 63 lookup(s): order example is still status 50',
 'cancel status lookup failed after 63 lookup(s): unavailable',
 'cancel was not confirmed: order example was not found after 63 lookup(s)')):
 c.cancel_response={'success':False,'message':message}
 before=len(c.calls)
 try:t.cancel_order_stock_sysid(a,'','unknown-contract-'+str(index))
 except TimeoutError:pass
 else:raise AssertionError('unconfirmed native cancel collapsed into SDK -1')
 assert len(c.calls)==before+1 and c.calls[-1][0]=='cancel_order'
print('ACTUAL_065_OK')
'''
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    completed = subprocess.run([sys.executable, "-c", child, str(root)], cwd=root, env=env,
        capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert completed.returncode == 0, completed.stdout[-4000:] + completed.stderr[-6000:]
    assert "ACTUAL_065_OK" in completed.stdout


def test_hk_connect_account_types_only_on_position_reads():
    control = Control()
    client = CoreRpcClient(control, ACCOUNT, DAY)
    for kind in ("HUGANGTONG", "SHENGANGTONG"):
        client.call("query_stock_positions", {"account_id": ACCOUNT, "account_type": kind})
        assert control.calls[-1][:2] == ("get_positions", {"account_id": ACCOUNT, "account_type": kind})
        for method, params in (("query_stock_asset", {}), ("query_stock_orders", {}),
                               ("order_stock", dict(ORDER))):
            with pytest.raises(PipeControlError, match="cash-stock"):
                client.call(method, dict(params, account_id=ACCOUNT, account_type=kind))
    with pytest.raises(PipeControlError, match="cash-stock"):
        client.call("query_stock_positions", {"account_id": ACCOUNT, "account_type": "CREDIT"})
