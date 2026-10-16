"""Explicit historical research read scope; no live QMT or download calls."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import os

import pandas as pd
import pytest

from qmt_bridge.core_provider import validate_research_read
from qmt_bridge.pipe_control import PipeControlError
from test_core_provider import make, ORDER
from test_core_service_readonly import Provider
from qmt_bridge.app.services.qmt_handler import QMTService

DAY = "20261016"
BASE = dict(stock_list=["600875.SH"], period="1m", start_time="20260416",
            end_time="20260422", count=5000, dividend_type="none", fill_data=True, subscribe=True)


def research():
    return make(secret=None, research_readonly=True)


@pytest.mark.parametrize("period,count,mode", [("1m",1,"front"),("5m",-1,"back"),
    ("1d",5000,"none"),("1d",-1,"front"),("1d",3,"back"),
    ("1d",4,"front_ratio"),("1d",5,"back_ratio")])
def test_explicit_research_read_force_no_padding_subscription_or_heal(period,count,mode):
    p,t,c=research();p.start(object())
    seen=[]
    def data(**kwargs):
        seen.append(kwargs)
        return {"600875.SH":pd.DataFrame([{"close":22}],index=pd.to_datetime(["20260416100000"]))}
    p.xtdata._data.get_market_data_ex=data
    args=dict(BASE,period=period,count=count,dividend_type=mode)
    out=p.xtdata.get_market_data_ex(**args)
    assert len(out["600875.SH"])==1
    assert seen[0]["count"]==count and seen[0]["start_time"]=="20260416"
    assert all(seen[0][k] is False for k in ("fill_data","subscribe","heal","use_formula","backfill_pre_close","resynth_ongoing_multiday"))
    p.stop()


@pytest.mark.parametrize("change", [
    {"start_time":"20260415"},{"end_time":"20260424"},{"end_time":"20261017"},
    {"start_time":""},{"end_time":""},{"start_time":False},{"start_time":"20260230"},
    {"count":0},{"count":5001},{"count":True},{"count":-2},
    {"stock_list":["600875.SH"]*5},{"stock_list":["SH"]},{"period":"7m"},
    {"period":"15m"},{"dividend_type":"mystery"},{"download":True},
])
def test_research_invalid_requests_reject_at_both_layers_before_rpc(change):
    p,t,c=research();p.start(object())
    params=dict(BASE,**change)
    for call in (lambda:p.xtdata.get_market_data_ex(**params),
                 lambda:p.trader.client.call("get_market_data_ex",params)):
        before=len(t.calls)
        with pytest.raises(PipeControlError):call()
        assert len(t.calls)==before
    p.stop()


def test_six_calendar_months_clamps_month_end_and_daily3660_limit():
    # 2026-08-31 minus six calendar months is2026-02-28, not fixed180days.
    good=dict(BASE,start_time="20260228",end_time="20260301")
    validate_research_read(good,"20260831")
    with pytest.raises(PipeControlError):
        validate_research_read(dict(good,start_time="20260227"),"20260831")
    validate_research_read(dict(BASE,period="1d",start_time="20161016",end_time=DAY),DAY)
    with pytest.raises(PipeControlError):
        validate_research_read(dict(BASE,period="1d",start_time="20100101",end_time=DAY),DAY)


@pytest.mark.parametrize("stamp", ["20260415150000","20260423100000","20260416100000"])
def test_research_response_respects_requested_dates_and_exact_intraday_end(stamp):
    p,t,c=research();p.start(object())
    p.xtdata._data.get_market_data_ex=lambda **kw:{"600875.SH":pd.DataFrame([{"close":22}],index=pd.to_datetime([stamp]))}
    with pytest.raises(PipeControlError):
        p.xtdata.get_market_data_ex(**dict(BASE,start_time="20260416093000",end_time="20260416095900"))
    p.stop()


def test_research_cannot_receive_key_arm_or_mutate_scope():
    with pytest.raises(PipeControlError):make(research_readonly=True)
    p,t,c=research();p.start(object())
    with pytest.raises(PipeControlError):p.arm_writes()
    with pytest.raises(AttributeError):p.research_readonly=False
    p._armed=True
    before=len(t.calls)
    with pytest.raises(PipeControlError):p.trader.client.call("order_stock",ORDER)
    assert len(t.calls)==before
    p.stop()


def test_default_scope_still_refuses_old_minutes_and5m():
    p,t,c=make(secret=None);p.start(object())
    for args in (BASE,dict(BASE,period="5m")):
        with pytest.raises(PipeControlError):p.xtdata.get_market_data_ex(**args)
    p.stop()


@pytest.mark.parametrize("single", [False,True])
def test_service_research_preserves_exact_counts_and_never_auto_download(single):
    made=[]
    def factory(**kwargs):
        p=Provider(**kwargs);p.research_readonly=True;made.append(p);return p
    s=QMTService.for_core_readonly(provider_factory=factory,account_id="12345678")
    s._start_heartbeat=s._start_reconnect=lambda:None;s.start()
    for period,count in (("1d",5000),("1m",-1),("5m",3)):
        if single:s.get_market_data("600875.SH",period=period,count=count,start_time="20260416",end_time="20260422",dividend_type="back_ratio")
        else:s.get_market_data_ex(stock_list=["600875.SH"],period=period,count=count,start_time="20260416",end_time="20260422",dividend_type="back_ratio")
        call=made[0].xtdata.calls[-1]
        assert call["count"]==count and call["start_time"]=="20260416" and call["end_time"]=="20260422"
        assert call["fill_data"] is False and call["dividend_type"]=="back_ratio"
    before=len(made[0].xtdata.calls)
    with pytest.raises(NotImplementedError):
        s.get_market_data("600875.SH",period="1m",count=3,start_time="20260416",end_time="20260422",download=True)
    assert len(made[0].xtdata.calls)==before
    s.stop()


def test_actual_pinned_sdk_research_scope_in_offline_subprocess():
    root=Path(__file__).resolve().parents[1]
    if not (root/'data/demo_pipe_20261014/upstream/src/bigqmt_signal_trader/xtquant_compat.py').exists():
        pytest.skip("pinned SDK unavailable")
    code=r'''
import sys,json,types,pathlib
root=pathlib.Path(sys.argv[1]);sys.path[:0]=[str(root/'src'),str(root/'tests'),str(root/'data/demo_pipe_20261014/upstream/src')]
cfg=types.ModuleType('bigqmt_signal_trader_client_config');cfg.BIGQMT_ACCOUNT_ID='12345678'
cfg.BIGQMT_REDIS_CONFIG={'transport':'pipe','redis_enabled':False,'pipe':{'pipe_name':'offline'},'local_cache_enabled':False,'formula_server':{'enabled':False}}
sys.modules[cfg.__name__]=cfg
from bigqmt_signal_trader import xtquant_compat as sdk
from bigqmt_signal_trader.transports.pipe_transport import NamedPipeTransport
def denied(*a,**k):raise AssertionError('live transport forbidden')
NamedPipeTransport._client_handle=denied
sdk.BigQmtXtTrader.start=sdk.BigQmtXtTrader.connect=sdk.BigQmtXtTrader.subscribe=denied
from test_core_provider import make
p,t,c=make(sdk=sdk,secret=None,research_readonly=True)
original=t._read_with_watchdog
def response(h,timeout):
 r=t.request
 if r['method']!='get_market_data_ex':return original(h,timeout)
 data={'600875.SH':{'__bigqmt_type__':'DataFrame','records':{'stime':['20260416100000'],'time':[1776304800000],'open':[20.],'high':[22.],'low':[19.],'close':[21.],'volume':[123],'amount':[258300.]}}}
 return json.dumps(dict(schema_version=1,request_id=r['request_id'],account_id='12345678',method=r['method'],ok=True,data=data)).encode()
t._read_with_watchdog=response
try:
 p.start(object())
 for period,count,adjust in [('1m',-1,'front'),('5m',5000,'none'),('1d',5000,'back_ratio')]:
  result=p.xtdata.get_market_data_ex(stock_list=['600875.SH'],field_list=['time','open','high','low','close','volume','amount'],period=period,start_time='20260416',end_time='20260422',count=count,dividend_type=adjust,fill_data=True,subscribe=True)
  f=result['600875.SH'];assert len(f)==1 and f['volume'].iloc[0]==123 and f['amount'].iloc[0]==258300.
  sent=t.calls[-1]['params'];assert sent['count']==count and sent['period']==period and sent['dividend_type']==adjust
  assert sent['fill_data'] is False and sent['subscribe'] is False
 assert all(r['method'] in ('get_deployment_info','get_market_data_ex') for r in t.calls)
finally:p.stop()
print('ACTUAL_RESEARCH_SDK_OK')
'''
    run=subprocess.run([sys.executable,'-c',code,str(root)],cwd=root,
        env=dict(os.environ,PYTHONIOENCODING='utf-8'),capture_output=True,text=True,encoding='utf-8',timeout=30)
    assert run.returncode==0,run.stdout[-2000:]+run.stderr[-4000:]
    assert 'ACTUAL_RESEARCH_SDK_OK' in run.stdout
