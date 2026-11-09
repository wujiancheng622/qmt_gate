"""Public bar query semantics are independent of account write permission."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pandas as pd
import pytest

from qmt_bridge.bar_queries import BAR_PERIODS, ADJUSTMENTS, BarReadLimits
from qmt_bridge.pipe_control import PipeControlError
from test_core_provider import make, ORDER


@pytest.mark.parametrize("period", sorted(BAR_PERIODS - {"1mon"}))
@pytest.mark.parametrize("read_only", [False,True])
def test_default_query_scope_is_general_for_all_api_periods(period, read_only):
    p,t,c=make(secret=None,read_only=read_only);p.start(object())
    seen=[]
    def data(**kwargs):
        seen.append(kwargs)
        return {"IF.CFFEX":pd.DataFrame([{"close":22}],index=pd.to_datetime(["20100115100000"]))}
    p.xtdata._data.get_market_data_ex=data
    args=dict(stock_list=["IF.CFFEX"],period=period,start_time="20100101",end_time="",count=11,
              dividend_type="back_ratio",fill_data=True,subscribe=True)
    result=p.xtdata.get_market_data_ex(**args)
    assert len(result["IF.CFFEX"])==1
    assert all(seen[0][k]==v for k,v in args.items())
    assert all(seen[0][k] is False for k in ("heal","use_formula","backfill_pre_close","resynth_ongoing_multiday"))
    p.stop()


@pytest.mark.parametrize("mode", sorted(ADJUSTMENTS))
@pytest.mark.parametrize("count", [1,11,5000])
def test_counts_and_adjustments_preserved_without_added_scope(mode,count):
    p,t,c=make(secret=None);p.start(object())
    p.xtdata.get_market_data_ex(stock_list=["AAPL.US"],period="1d",count=count,
                               dividend_type=mode,fill_data=False)
    got=p.xtdata._data.calls[-1]
    assert got["count"]==count and got["dividend_type"]==mode and got["fill_data"] is False
    p.stop()


@pytest.mark.parametrize("flag", [None,False,True])
def test_subscription_option_is_not_a_business_permission(flag):
    p,t,c=make(secret=None);p.start(object())
    p.xtdata.get_market_data_ex(stock_list=["FUTURE.MKT"],period="15m",count=11,
        start_time="20100101",end_time="",subscribe=flag,fill_data=True)
    got=p.xtdata._data.calls[-1]
    if flag is None:assert "subscribe" not in got
    else:assert got["subscribe"] is flag
    assert got["fill_data"] is True
    p.stop()


def test_explicit_read_only_and_compatibility_alias_only_change_financial_permission():
    plain,_,_=make(secret=None)
    readonly,_,_=make(secret=None,read_only=True)
    alias,_,_=make(secret=None,research_readonly=True)
    params=dict(stock_list=["SYMBOL.MARKET"],period="30m",count=5000,start_time="20000101",end_time="",fill_data=True)
    assert plain.validate_bar_request(params)==readonly.validate_bar_request(params)==alias.validate_bar_request(params)
    for p in (readonly,alias):
        p.start(object())
        with pytest.raises(PipeControlError):p.arm_writes()
        with pytest.raises(AttributeError):p.read_only=False
        p._armed=True
        with pytest.raises(PipeControlError):p.trader.client.call("order_stock",ORDER)
        p.stop()
    plain.stop()


@pytest.mark.parametrize("field,value", [("max_symbols",21),("max_count",5001),
    ("max_all_symbols",5),("max_all_intraday_days",8),("max_all_daily_days",3661)])
def test_config_cannot_exceed_actual_deployed_core_capability(field,value):
    with pytest.raises(ValueError):make(secret=None,query_limits=BarReadLimits(**{field:value}))


def test_custom_query_limits_tighten_resources_without_dates_or_market_assumptions():
    p,t,c=make(secret=None,query_limits=BarReadLimits(max_symbols=2,max_count=12,max_all_symbols=1))
    good=dict(stock_list=["OTHER.EXCHANGE"],period="5m",count=12,start_time="20000101",end_time="")
    assert p.validate_bar_request(good)==good
    with pytest.raises(PipeControlError):p.validate_bar_request(dict(good,count=13))
    with pytest.raises(PipeControlError):p.validate_bar_request(dict(good,stock_list=["A","B","C"]))
    p.stop()


def test_provider_returns_fifteen_year_query_from_two_native_pages():
    p,t,c=make(secret=None);p.start(object())
    seen=[]
    def data(**kwargs):
        seen.append(kwargs)
        index=["20100104","20200101"] if len(seen)==1 else ["20200101","20251016"]
        values=[1.,2.] if len(seen)==1 else [2.,3.]
        return {"old.stock":pd.DataFrame({"close":values,"volume":[100,100]},index=index)}
    p.xtdata._data.get_market_data_ex=data
    result=p.xtdata.get_market_data_ex(stock_list=["old.stock"],period="1d",count=-1,
            start_time="20100104",end_time="20251016",dividend_type="back_ratio",fill_data=True)
    assert len(seen)==2 and len(result["old.stock"])==3
    assert list(result["old.stock"].index)==["20100104","20200101","20251016"]
    assert all(call["count"]==-1 and call["fill_data"] is True for call in seen)
    p.stop()


def test_page_request_budget_is_checked_before_native_data_dispatch():
    p,t,c=make(secret=None,query_limits=BarReadLimits(max_requests=1));p.start(object())
    with pytest.raises(PipeControlError,match="max_requests"):
        p.xtdata.get_market_data_ex(stock_list=["old.stock"],period="1d",count=-1,start_time="20100101",end_time="20261016")
    assert not p.xtdata._data.calls
    p.stop()


def test_received_rows_across_pages_enforce_configured_budget():
    p,t,c=make(secret=None,query_limits=BarReadLimits(max_response_rows=3));p.start(object())
    p.xtdata._data.get_market_data_ex=lambda **kw:{"old.stock":pd.DataFrame({"close":[1.,2.]},index=["20200101","20200102"])}
    with pytest.raises(PipeControlError,match="row budget"):
        p.xtdata.get_market_data_ex(stock_list=["old.stock"],period="1d",count=-1,start_time="20100101",end_time="20261016")
    p.stop()


def test_provider_conflicting_page_overlap_rejects_logical_result():
    p,t,c=make(secret=None);p.start(object())
    n=[0]
    def data(**kw):
        n[0]+=1
        return {"old.stock":pd.DataFrame({"close":[float(n[0])]},index=["20200101"])}
    p.xtdata._data.get_market_data_ex=data
    with pytest.raises(PipeControlError,match="overlapping"):
        p.xtdata.get_market_data_ex(stock_list=["old.stock"],period="1d",count=-1,start_time="20100101",end_time="20261016")
    p.stop()


def test_row_budget_counts_all_securities_not_each_code_independently():
    p,t,c=make(secret=None,query_limits=BarReadLimits(max_response_rows=10));p.start(object())
    frame=pd.DataFrame({"close":[22.]*6},index=pd.date_range("20260101",periods=6))
    p.xtdata._data.get_market_data_ex=lambda **kw:{"A":frame,"B":frame.copy()}
    with pytest.raises(PipeControlError,match="row budget"):
        p.xtdata.get_market_data_ex(stock_list=["A","B"],period="1d",count=6)
    p.stop()


def test_actual_sdk_subprocess_retains_none_false_true_and_never_heals_or_downloads():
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
def denied(*a,**k):raise AssertionError('live transport/implicit healing forbidden')
NamedPipeTransport._client_handle=denied
sdk.BigQmtXtTrader.start=sdk.BigQmtXtTrader.connect=sdk.BigQmtXtTrader.subscribe=denied
from test_core_provider import make
p,t,c=make(sdk=sdk,secret=None,read_only=True)
original=t._read_with_watchdog
def response(h,timeout):
 r=t.request
 if r['method']!='get_market_data_ex':return original(h,timeout)
 data={'OTHER.EXCHANGE':{'__bigqmt_type__':'DataFrame','records':{'stime':['20100115100000'],'open':[20.],'high':[22.],'low':[19.],'close':[21.],'volume':[123],'amount':[258300.]}}}
 return json.dumps(dict(schema_version=1,request_id=r['request_id'],account_id='12345678',method=r['method'],ok=True,data=data)).encode()
t._read_with_watchdog=response
p.xtdata._data._heal_adjusted=denied
try:
 p.start(object())
 for flag in (None,False,True):
  result=p.xtdata.get_market_data_ex(stock_list=['OTHER.EXCHANGE'],field_list=['time','open','high','low','close','volume','amount'],period='15m',start_time='20100101',end_time='',count=11,dividend_type='back_ratio',fill_data=True,subscribe=flag)
  f=result['OTHER.EXCHANGE'];assert len(f)==1 and f['volume'].iloc[0]==123 and f['amount'].iloc[0]==258300.
  sent=t.calls[-1]['params'];assert sent['count']==11 and sent['period']=='15m' and sent['start_time']=='20100101' and sent['end_time']==''
  assert sent['fill_data'] is True and sent['dividend_type']=='back_ratio'
  if flag is None:assert 'subscribe' not in sent
  else:assert sent['subscribe'] is flag
 assert [r['method'] for r in t.calls]==['get_deployment_info']+['get_market_data_ex']*3
finally:p.stop()
print('ACTUAL_GENERIC_QUERY_OK')
'''
    run=subprocess.run([sys.executable,'-c',code,str(root)],cwd=root,
        env=dict(os.environ,PYTHONIOENCODING='utf-8'),capture_output=True,text=True,encoding='utf-8',timeout=30)
    assert run.returncode==0,run.stdout[-2000:]+run.stderr[-4000:]
    assert 'ACTUAL_GENERIC_QUERY_OK' in run.stdout
