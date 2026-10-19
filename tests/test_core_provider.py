"""Opt-in provider tests never connect, start the SDK or submit native calls."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from qmt_bridge.core_provider import CoreProvider, EXEC_TOPICS, SOURCE_COMMIT
from qmt_bridge.pipe_control import PipeControlError

ACCOUNT, DAY = "12345678", "20261016"
ORDER = dict(stock_code="600875.SH", order_type=23, order_volume=100,
             price_type=11, price=22.08, order_remark="original-intent")


def deployment():
    return dict(bridge_family="qmt-gate-core-pipe-v1", core_protocol=1,
                native_sdk_enabled=False, business_in_qmt=False,
                source_commit=SOURCE_COMMIT, version="0.3.65", account_id=ACCOUNT,
                execution_authorization=dict(account_id=ACCOUNT,
                    auth_scheme="hmac-sha256-v1", auth_enabled=True,
                    max_ttl=120, session_id="original-session-12345678"))


class Transport:
    def __init__(self):
        self.info, self.calls, self.opens = deployment(), [], 0
        self.stops, self.drops = 0, 0
        self.error = None

    def _client_handle(self):
        self.opens += 1
        return 77

    def _write(self, handle, payload):
        self.request = json.loads(payload)
        self.calls.append(self.request)
        if self.error and self.request["method"] == "submit_order":
            raise self.error

    def _read_with_watchdog(self, handle, timeout):
        req = self.request
        data = self.info if req["method"] == "get_deployment_info" else {"pong": True}
        if req["method"] == "submit_order":
            data = {"order_sys_id": "offline-only"}
        return json.dumps(dict(schema_version=1, request_id=req["request_id"],
                    account_id=ACCOUNT, method=req["method"], ok=True, data=data)).encode()

    def _drop_client_handle(self):
        self.drops += 1

    def stop(self):
        self.stops += 1


class Channel:
    def __init__(self):
        self._running, self._client_handle = False, None
        self.started, self.stops, self.live = 0, 0, 0

    def start_subscriber(self, topics, callback):
        self.started += 1
        self.topics, self.callback = tuple(topics), callback
        self._running, self._client_handle, self.live = True, 99, 1
        self._subscriber_stop = threading.Event()
        self._sub_thread = SimpleNamespace(is_alive=lambda: bool(self.live))

    def active_subscribers(self):
        return self.live

    def stop(self):
        self.stops += 1
        self._running, self._client_handle, self.live = False, None, 0


class Trader:
    def __init__(self, **kwargs):
        self.config, self.received = kwargs, []

    def register_callback(self, callback):
        self.callback = callback

    def _dispatch_event(self, data):
        self.received.append(data)

    def start(self):
        raise AssertionError("SDK lifecycle must not start")


class Data:
    def __init__(self, client):
        self.client = client
        self.calls = []

    def get_market_data_ex(self, **kwargs):
        import pandas as pd
        self.calls.append(kwargs)
        return {code:pd.DataFrame([{"close":22.0,"time":1792134000000}],
            index=pd.to_datetime(["20261016150000"])) for code in kwargs.get("stock_list",[])}


SDK = SimpleNamespace(BigQmtXtTrader=Trader, BigQmtXtData=Data,
                      StockAccount=lambda *args: args, _restore_jsonable=lambda x: x)


def make(*, secret=b"a" * 32, sdk=SDK, **changes):
    t, c = Transport(), Channel()
    options = dict(sdk=sdk, sdk_version="0.3.65", transport=t, event_channel=c,
                   account_id=ACCOUNT, trade_day=DAY, pipe_name="offline-core",
                   secret=secret, day_clock=lambda: DAY)
    options.update(changes)
    return CoreProvider(**options), t, c


def test_construct_is_no_io_and_sdk_clients_are_explicit_pipe():
    p, t, c = make()
    assert not t.calls and not t.opens and not c.started
    for client in (p.trader.client, p.xtdata._data.client):
        assert client.transport_name == "pipe" and client._redis_explicit is False
        assert client.pipe_config == {"pipe_name": "offline-core"}
        assert client.local_cache_config == {"enabled": False}
        assert not hasattr(client, "call_tracked")
    with pytest.raises(PipeControlError, match="not started"):
        p.trader.client.call("order_stock", ORDER)
    assert not t.calls
    with pytest.raises(AttributeError):
        p.trade_day = "20261019"


def test_start_owns_exact_exec_channel_no_sdk_start_and_root_arms_once():
    p, t, c = make()
    p.start(object())
    assert c.topics == EXEC_TOPICS and p.events_ready()
    p.arm_writes()
    assert p.trader.client.call("order_stock", ORDER)["order_sys_id"] == "offline-only"
    assert [r["method"] for r in t.calls] == ["get_deployment_info"] * 3 + ["submit_order"]
    sent = t.calls[-1]
    assert "__qmt_gate_auth__" in sent["params"]
    assert all("__qmt_gate_auth__" not in r["params"] for r in t.calls[:-1])
    raw = dict(account_id=ACCOUNT, event_type="order")
    c.callback("exec:order", raw)
    assert p.trader.received == [raw]
    with pytest.raises(PipeControlError, match="already started"):
        p.start(object())
    p.stop(); p.stop()
    assert c.stops == t.stops == 1


@pytest.mark.parametrize("field,value", [
    ("source_commit", "different"), ("version", "0.3.68"),
    ("native_sdk_enabled", True), ("business_in_qmt", True),
    ("account_id", "87654321"), ("core_protocol", 2),
])
def test_deployment_mismatch_refuses_before_event_start(field, value):
    p, t, c = make()
    t.info[field] = value
    with pytest.raises(PipeControlError):
        p.start(object())
    assert not c.started and all(r["method"] == "get_deployment_info" for r in t.calls)
    p.stop()


@pytest.mark.parametrize("change", ["boot", "day", "source", "events", "authorization"])
def test_armed_write_rechecks_and_does_not_rebind_after_change(change):
    day = [DAY]
    p, t, c = make(day_clock=lambda: day[0])
    p.start(object()); p.arm_writes()
    bound = copy.deepcopy(p._control._deployment)
    if change == "boot":
        t.info["execution_authorization"]["session_id"] = "changed-session-12345678"
    elif change == "day":
        day[0] = "20261019"
    elif change == "source":
        t.info["source_commit"] = "other"
    elif change == "events":
        c._client_handle = None
    else:
        t.info["execution_authorization"]["auth_enabled"] = False
    with pytest.raises(PipeControlError):
        p.trader.client.call("order_stock", ORDER)
    assert not any(r["method"] == "submit_order" for r in t.calls)
    assert p._control._deployment == bound and not p._armed
    p.stop()


def test_changed_boot_latches_even_if_old_metadata_returns():
    p, t, c = make(); p.start(object()); p.arm_writes()
    original = copy.deepcopy(t.info)
    t.info["execution_authorization"]["session_id"] = "new-session-1234567890"
    with pytest.raises(PipeControlError):
        p.trader.client.call("order_stock", ORDER)
    t.info = original
    with pytest.raises(PipeControlError):
        p.arm_writes()
    p.stop()


def test_keyless_and_not_ready_cannot_arm():
    p, t, c = make(secret=None); p.start(object())
    with pytest.raises(PipeControlError):
        p.arm_writes()
    c._client_handle = None
    assert not p.events_ready()
    with pytest.raises(PipeControlError):
        p.xtdata._data.client.call("submit_order", ORDER)
    p.stop()


@pytest.mark.parametrize("handle", [None, 0, -1, 2**32-1, 2**64-1, True])
def test_invalid_event_handles_are_not_ready(handle):
    p, t, c = make(); p.start(object())
    c._client_handle = handle
    assert not p.events_ready()
    with pytest.raises(PipeControlError):
        p.arm_writes()
    p.stop()


@pytest.mark.parametrize("state", ["no_thread", "dead_thread", "no_stop", "stopped"])
def test_event_thread_and_its_own_stop_event_must_be_live(state):
    p, t, c = make(); p.start(object())
    if state == "no_thread":
        c._sub_thread = None
    elif state == "dead_thread":
        c._sub_thread = SimpleNamespace(is_alive=lambda: False)
    elif state == "no_stop":
        c._subscriber_stop = None
    else:
        c._subscriber_stop.set()
    assert not p.events_ready()
    with pytest.raises(PipeControlError):
        p.arm_writes()
    p.stop()


def test_prestart_read_does_not_bypass_deployment_check():
    p, t, c = make()
    t.info["source_commit"] = "bad"
    with pytest.raises(PipeControlError, match="not started"):
        p.trader.client.call("get_asset")
    assert not t.calls
    with pytest.raises(PipeControlError, match="source/version"):
        p.start(object())
    assert all(r["method"] == "get_deployment_info" for r in t.calls)


@pytest.mark.parametrize("changes", [
    {"_native_source": {"m_strAccountID": "87654321", "m_strTradeDate": DAY}},
    {"_native_source": {"m_strAccountID": ACCOUNT, "m_strTradeDate": "20261015"}},
    {"_native_source": {"m_strAccountID": ACCOUNT, "m_strInsertDate": "20261015"}},
    {"traded_time": 1792029033},
    {"trade_date": "20261015"},
])
def test_wrong_native_account_or_old_day_event_never_dispatches(changes):
    p, t, c = make(); p.start(object()); p.arm_writes()
    raw = dict(account_id=ACCOUNT, event_type="trade", **changes)
    with pytest.raises(PipeControlError, match="account/day"):
        c.callback("exec:trade", raw)
    assert not p.trader.received and p._latched and not p._armed
    p.stop()


def test_native_sell_direction_conflict_is_preserved_for_original_dispatcher():
    p, t, c = make(); p.start(object())
    raw = dict(account_id=ACCOUNT, event_type="order", action="SELL", direction=49,
               _native_source=dict(m_strAccountID=ACCOUNT, m_strInsertDate=DAY,
                   m_nDirection=48, m_nOffsetFlag=49, m_nOpType=24))
    c.callback("exec:order", raw)
    assert p.trader.received == [raw]
    assert raw["_native_source"]["m_nDirection"] == 48
    assert p.last_event_evidence == dict(role="hint_only", native_account_observed=True,
                                        native_date_observed=True, boot_authenticated=False)
    p.stop()


def test_foreign_event_never_reaches_sdk_and_latches_writes():
    p, t, c = make(); p.start(object()); p.arm_writes()
    with pytest.raises(PipeControlError, match="event identity"):
        c.callback("exec:trade", {"account_id": "87654321"})
    assert not p.trader.received
    with pytest.raises(PipeControlError):
        p.arm_writes()
    p.stop()


def test_read_data_disables_hidden_modification_but_preserves_bar_scope():
    p, t, c = make()
    p.start(object())
    p.xtdata.get_market_data_ex(stock_list=["600875.SH"], count=3)
    kwargs = p.xtdata._data.calls[-1]
    assert all(kwargs[k] is False for k in
               ("heal", "use_formula", "backfill_pre_close", "resynth_ongoing_multiday"))
    for options in ({"heal": True}, {"use_formula": True}, {"period": "7m"}):
        with pytest.raises(PipeControlError):
            p.xtdata.get_market_data_ex(**options)
    with pytest.raises(PipeControlError):
        p.xtdata._data.client.call("download_history_data", {})
    p.stop()


def test_current_minute_mapping_bounded_today_no_padding_or_hidden_calls():
    import pandas as pd
    p, t, c = make(); p.start(object())
    calls = []
    def data(**kwargs):
        calls.append(kwargs)
        return {"600875.SH":pd.DataFrame([{"close":22}],index=pd.to_datetime([DAY+"141500"]))}
    p.xtdata._data.get_market_data_ex = data
    result = p.xtdata.get_market_data_ex(stock_list=["600875.SH"],period="1m",count=1,fill_data=False)
    assert len(result["600875.SH"]) == 1 and len(calls)==1
    assert all(calls[0][key] is False for key in ("heal","use_formula","backfill_pre_close","resynth_ongoing_multiday"))
    p.stop()


@pytest.mark.parametrize("changes", [
    {"count":5001},{"count":-1},{"count":True},{"count":0},{"fill_data":"True"},
    {"period":"7m"},{"subscribe":0},
    {"start_time":DAY+"145900","end_time":DAY+"093000"},
    {"start_time":DAY+"246000"},{"stock_list":["x"]*21},
    {"start_time":False},{"end_time":0},
])
def test_general_bar_invalid_query_rejects_before_sdk_or_rpc(changes):
    p, t, c = make(); p.start(object())
    args=dict(stock_list=["600875.SH"],period="1m",count=1,fill_data=False)
    args.update(changes)
    with pytest.raises(PipeControlError):
        p.xtdata.get_market_data_ex(**args)
    assert all(r["method"]=="get_deployment_info" for r in t.calls)
    p.stop()


def test_general_reader_keeps_native_historical_labels_without_today_assumption():
    import pandas as pd
    p, t, c = make(); p.start(object())
    p.xtdata._data.get_market_data_ex = lambda **kw: {"600875.SH":pd.DataFrame([{"close":22}],index=pd.to_datetime(["20261015145900"]))}
    result=p.xtdata.get_market_data_ex(stock_list=["600875.SH"],period="1m",count=1,fill_data=False)
    assert result["600875.SH"].index[0].strftime("%Y%m%d")=="20261015"
    p.stop()


def test_current_minute_numpy_integer_timestamp_remains_native_date():
    import pandas as pd
    import numpy as np
    p, t, c = make(); p.start(object())
    frame = pd.DataFrame({"time":np.array([1792134000000],dtype=np.int64),
                          "volume":np.array([100],dtype=np.int64)})
    assert isinstance(next(frame.iterrows())[1]["time"],np.int64)
    p.xtdata._data.get_market_data_ex=lambda **kw:{"600875.SH":frame}
    result=p.xtdata.get_market_data_ex(stock_list=["600875.SH"],period="1m",count=1,fill_data=False)
    assert result["600875.SH"]["time"].iloc[0]==1792134000000
    p.stop()


@pytest.mark.parametrize("value", [True,False,float('nan'),float('inf'),float('-inf'),0,-1])
def test_current_minute_bad_numeric_timestamp_still_rejected(value):
    import pandas as pd
    p, t, c = make(); p.start(object())
    p.xtdata._data.get_market_data_ex=lambda **kw:{"600875.SH":pd.DataFrame({"time":[value],"volume":[100]})}
    with pytest.raises(PipeControlError):
        p.xtdata.get_market_data_ex(stock_list=["600875.SH"],period="1m",count=1,fill_data=False)
    p.stop()


def test_factor_full_list_without_dates_is_passed_through():
    import pandas as pd
    p, t, c = make(); p.start(object())
    seen = []
    def factors(*args):
        seen.append(args)
        return pd.DataFrame([{"interest": 2.}, {"interest": 1.}], index=["20230711", "20250711"])
    p.xtdata._data.get_divid_factors = factors
    assert len(p.xtdata.get_divid_factors("600036.SH")) == 2
    assert seen == [("600036.SH", "", "")]
    p.stop()


@pytest.mark.parametrize("start,end", [("20250711",""),("","20250711"),
    ("20250710","20250711"),("20260230","20260230"),("20261017","20261017")])
def test_factor_scope_rejected_before_any_query(start,end):
    p, t, c = make(); p.start(object())
    with pytest.raises(PipeControlError):
        p.xtdata.get_divid_factors("600036.SH",start,end)
    with pytest.raises(PipeControlError):
        p.trader.client.call("get_divid_factors",dict(stock_code="600036.SH",start_time=start,end_time=end))
    assert all(r["method"]=="get_deployment_info" for r in t.calls)
    p.stop()


def test_factor_response_does_not_silently_accept_another_date():
    import pandas as pd
    p, t, c = make(); p.start(object())
    p.xtdata._data.get_divid_factors = lambda *args: pd.DataFrame([{"interest":2.}],index=["20250710"])
    with pytest.raises(PipeControlError,match="another date"):
        p.xtdata.get_divid_factors("600036.SH","20250711","20250711")
    p.stop()


def test_financial_transport_error_is_single_attempt_and_disarms():
    p, t, c = make(); p.start(object()); p.arm_writes()
    t.error = TimeoutError("uncertain response")
    with pytest.raises(TimeoutError):
        p.trader.client.call("order_stock", ORDER)
    assert sum(r["method"] == "submit_order" for r in t.calls) == 1
    assert t.drops == 1 and not p._armed
    before = len(t.calls)
    with pytest.raises(PipeControlError, match="not armed"):
        p.trader.client.call("order_stock", ORDER)
    assert len(t.calls) == before
    p.stop()


def test_subscriber_start_failure_cleans_only_owned_resources():
    p, t, c = make()
    def broken(*_):
        raise RuntimeError("start failed")
    c.start_subscriber = broken
    with pytest.raises(RuntimeError, match="start failed"):
        p.start(object())
    assert c.stops == t.stops == 1 and p._closed


def test_stop_reports_live_subscriber_but_still_closes_rpc():
    p, t, c = make(); p.start(object())
    c.stop = lambda: None
    with pytest.raises(PipeControlError, match="has not stopped"):
        p.stop()
    assert t.stops == 1
    with pytest.raises(PipeControlError, match="closed"):
        p.trader.client.call("ping")
    c.live = 0
    p.stop()
    assert p._cleanup_complete


def test_actual_pinned_sdk_mapping_and_dispatch_in_disposable_offline_process():
    root = Path(__file__).resolve().parents[1]
    upstream = root / "data/demo_pipe_20261014/upstream/src"
    if not (upstream / "bigqmt_signal_trader/xtquant_compat.py").exists():
        pytest.skip("pinned .65 SDK is not available")
    code = r'''
import json,pathlib,sys,types
root=pathlib.Path(sys.argv[1]);sys.path.insert(0,str(root/'src'))
sys.path.insert(0,str(root/'data/demo_pipe_20261014/upstream/src'))
config=types.ModuleType('bigqmt_signal_trader_client_config')
config.BIGQMT_ACCOUNT_ID='12345678'
config.BIGQMT_REDIS_CONFIG={'transport':'pipe','redis_enabled':False,'pipe':{'pipe_name':'offline-no-connect'},'local_cache_enabled':False,'formula_server':{'enabled':False}}
sys.modules[config.__name__]=config
from bigqmt_signal_trader import xtquant_compat as sdk
from qmt_bridge.core_provider import CoreProvider,SOURCE_COMMIT
def forbidden(*a,**k):raise AssertionError('SDK start/network/auto sync forbidden')
sdk.BigQmtXtTrader.start=forbidden;sdk.BigQmtXtTrader.connect=forbidden
sdk.BigQmtXtTrader.subscribe=forbidden
class T:
 def __init__(self):self.calls=[]
 def _client_handle(self):return 1
 def _write(self,h,b):self.r=json.loads(b);self.calls.append(self.r['method'])
 def _read_with_watchdog(self,h,t):
  r=self.r;m=r['method']
  if m=='get_deployment_info':d=dict(bridge_family='qmt-gate-core-pipe-v1',core_protocol=1,native_sdk_enabled=False,business_in_qmt=False,version='0.3.65',source_commit=SOURCE_COMMIT,execution_authorization=dict(account_id=r['account_id'],auth_scheme='hmac-sha256-v1',auth_enabled=True,max_ttl=120,session_id='offline-session-123456789'))
  elif m=='get_asset':d={'cash':1000,'total_asset':2500,'frozen_cash':0,'market_value':1500}
  elif m=='get_instrument':d={'InstrumentName':'example'}
  elif m=='get_market_data_ex':d={'600875.SH':{'__bigqmt_type__':'DataFrame','records':[{'stime':'20261016141500' if r['params'].get('period')=='1m' else '20261015150000','open':21,'high':23,'low':20,'close':22,'volume':1000,'amount':22000}]}}
  elif m=='get_divid_factors':
   assert r['params']['start_time']==r['params']['end_time']=='20250711'
   d={'1752163200000':[2.,0,0,0,0,0,1.043252]}
  else:raise AssertionError(m)
  return json.dumps(dict(schema_version=1,request_id=r['request_id'],account_id=r['account_id'],method=m,ok=True,data=d)).encode()
 def _drop_client_handle(self):pass
 def stop(self):pass
class C:
 _running=False;_client_handle=None
 def start_subscriber(self,topics,cb):
  import threading,types
  self.topics=topics;self.cb=cb;self._running=True;self._client_handle=2
  self._subscriber_stop=threading.Event();self._sub_thread=types.SimpleNamespace(is_alive=lambda:self._running)
 def active_subscribers(self):return int(self._running)
 def stop(self):self._running=False;self._client_handle=None
t=T();c=C();p=CoreProvider(sdk=sdk,sdk_version='0.3.65',transport=t,event_channel=c,account_id='12345678',trade_day='20261016',pipe_name='offline-no-connect',day_clock=lambda:'20261016')
assert not t.calls
class Callback:
 def __init__(self):self.orders=[]
 def on_stock_order(self,o):self.orders.append(o)
callback=Callback();p.start(callback)
assert p.trader._exec_events_redis_or_none() is None
assert p.trader._exec_transport_uses_push_channel()
assert p.trader.query_stock_asset(p.account).cash==1000
assert p.xtdata.get_instrument_detail('600875.SH')['InstrumentName']=='example'
data=p.xtdata.get_market_data_ex(stock_list=['600875.SH'],field_list=['open','high','low','close','volume','amount'],count=1,subscribe=False)
frame=data['600875.SH'];assert len(frame)==1 and float(frame.iloc[0]['close'])==22
minute=p.xtdata.get_market_data_ex(stock_list=['600875.SH'],period='1m',count=1,fill_data=False,subscribe=False)
assert str(minute['600875.SH'].index[0]).startswith('20261016')
factors=p.xtdata.get_divid_factors('600036.SH','20250711','20250711')
assert len(factors)==1 and float(factors.iloc[0]['interest'])==2.
# Prove the fixed server's single-day branch invokes ContextInfo directly;
# its range expansion/download routes are forbidden test doubles.
from bigqmt_signal_trader.adapters.market_bigqmt import BigQmtMarketDataProvider
market=object.__new__(BigQmtMarketDataProvider);native=[]
market._call_context=lambda name,*args:(native.append((name,args)) or {'day':[2,0,0,0,0,0,1]})
market._expand_divid_factors=forbidden;market._download_daily_window=forbidden
assert market.get_divid_factors('600036.SH','20250711','20250711')
assert native==[('get_divid_factors',('600036.SH','20250711'))]
c.cb('exec:order',dict(event_type='order',account_id='12345678',order_sys_id='sample',stock_code='600875.SH',volume=100,traded_volume=0,status=50,price=22,action='BUY',order_remark='original'))
assert len(callback.orders)==1 and callback.orders[0].order_volume==100
assert t.calls==['get_deployment_info','get_asset','get_instrument','get_market_data_ex','get_market_data_ex','get_divid_factors']
p.stop()
# Optional saved real native SELL sample; no identity/side/date is invented or
# replaced. It remains offline replay, not another live acceptance case.
saved=root/'data/morning_sell_retry_20261016/gateway-events.jsonl'
if saved.exists():
 rows=[json.loads(line) for line in saved.read_text(encoding='utf-8').splitlines() if line.strip()]
 rows=[r for r in rows if r.get('kind')=='raw_native_pipe_event_before_sdk' and r.get('topic')=='exec:order' and r.get('data',{}).get('order_sys_id')=='4526']
 assert rows
 raw=rows[-1]['data'];assert raw['_native_source']['m_nDirection']==48 and raw['_native_source']['m_nOffsetFlag']==49
 c2=C();t2=T();p2=CoreProvider(sdk=sdk,sdk_version='0.3.65',transport=t2,event_channel=c2,account_id=raw['account_id'],trade_day='20261016',pipe_name='offline-no-connect',day_clock=lambda:'20261016')
 cb2=Callback();p2.start(cb2);c2.cb('exec:order',raw)
 assert len(cb2.orders)==1 and cb2.orders[0].order_type==24
 assert str(cb2.orders[0].order_sysid)=='4526'
 assert t2.calls==['get_deployment_info']
 p2.stop()
 print('SAVED_NATIVE_SELL_PROVIDER_OK')
print('ACTUAL_PROVIDER_OK')
'''
    run = subprocess.run([sys.executable, "-c", code, str(root)], cwd=root,
                         env=dict(os.environ, PYTHONIOENCODING="utf-8"),
                         capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert run.returncode == 0, run.stdout[-3000:] + run.stderr[-5000:]
    assert "ACTUAL_PROVIDER_OK" in run.stdout


def test_prepare_history_splits_native_windows_and_signs_each_once():
    p, t, c = make(day_clock=lambda: "20261016")
    p.start(object())
    p.prepare_history("600036.SH", "1d", "20111016", "20261015")
    p.prepare_history("510300.SH", "1m", "20261001", "20261012")
    prep = [r["params"] for r in t.calls if r["method"] == "prepare_history"]
    windows = [(x["stock_code"], x["period"], x["start_time"], x["end_time"]) for x in prep]
    assert windows == [("600036.SH", "1d", "20111016", "20211023"),
                       ("600036.SH", "1d", "20211024", "20261015"),
                       ("510300.SH", "1m", "20261001", "20261008"),
                       ("510300.SH", "1m", "20261009", "20261012")]
    assert all("__qmt_gate_auth__" in x for x in prep)
    assert not p._armed  # preparation never arms financial writes
    p.stop()


@pytest.mark.parametrize("kwargs,args,error", [
    (dict(secret=None, read_only=True), ("600875.SH", "1d", "20261001", "20261016"), NotImplementedError),
    ({}, ("600875.SH", "5m", "20261001", "20261016"), NotImplementedError),
    ({}, ("600875.SH", "1d", "20261016", "20261001"), ValueError),
    ({}, ("600875.SH", "1d", "20261001", "20261019"), ValueError),
])
def test_prepare_history_refusals_send_nothing(kwargs, args, error):
    p, t, c = make(**kwargs)
    p.start(object())
    before = len(t.calls)
    with pytest.raises(error):
        p.prepare_history(*args)
    assert len(t.calls) == before
    p.stop()


def test_core_sector_list_is_the_measured_known_names():
    from qmt_bridge.core_provider import _CoreMarketData
    names = _CoreMarketData.KNOWN_SECTORS
    assert "沪深300" in names and "沪深A股" in names and len(set(names)) == len(names) > 20
