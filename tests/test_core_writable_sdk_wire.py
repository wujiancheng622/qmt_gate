"""Writable core service through the actual pinned .65 SDK, fake pipe only.

Proves what reaches the wire for the coordinator's broker calls: session
calendar, tick, instrument, one signed submit and one signed cancel.
"""
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
PINNED = ROOT / "data/demo_pipe_20261014/upstream/src"

CODE = r'''
import json,pathlib,sys,threading,types
root=pathlib.Path(sys.argv[1]);sys.path.insert(0,str(root/'src'));sys.path.insert(0,sys.argv[2])
config=types.ModuleType('bigqmt_signal_trader_client_config')
config.BIGQMT_ACCOUNT_ID='12345678';config.BIGQMT_REDIS_CONFIG={}
sys.modules[config.__name__]=config
from bigqmt_signal_trader import xtquant_compat as sdk
from qmt_bridge.core_provider import CoreProvider,SOURCE_COMMIT
from qmt_bridge.app.services import qmt_handler
from qmt_bridge.app.services.qmt_handler import QMTService
from qmt_bridge.app.schemas.models import Direction,OrderRequest
qmt_handler.settings.TRADING_ENABLED=True
DAY=qmt_handler._today()
class T:
 def __init__(self):self.calls=[];self._client_handles=[]
 def _client_handle(self):return 1
 def _write(self,h,b):self.r=json.loads(b);self.calls.append((self.r['method'],self.r['params']))
 def _read_with_watchdog(self,h,t):
  r=self.r;m=r['method']
  if m=='get_deployment_info':d=dict(bridge_family='qmt-gate-core-pipe-v1',core_protocol=1,native_sdk_enabled=False,business_in_qmt=False,version='0.3.71',source_commit=SOURCE_COMMIT,execution_authorization=dict(account_id=r['account_id'],auth_scheme='hmac-sha256-v1',auth_enabled=True,max_ttl=120,session_id='offline-session-123456789'))
  elif m=='ping':d={'pong':True}
  elif m=='get_trading_calendar':d=[DAY]
  elif m=='get_ticks':d={'600875.SH':{'lastPrice':22.0,'time':1,'openInt':13,'stockStatus':3}}
  elif m=='get_instrument':
   assert set(r['params'])=={'code'} and r['params']['code']=='600875.SH',r['params']
   d={'InstrumentName':'x','UpStopPrice':24.2}
  elif m=='submit_order':d={'order_sys_id':'3061'}
  elif m=='cancel_order':d={'success':True}
  else:raise AssertionError(m)
  return json.dumps(dict(schema_version=1,request_id=r['request_id'],account_id=r['account_id'],method=m,ok=True,data=d)).encode()
 def _drop_client_handle(self):pass
 def stop(self):pass
class C:
 _running=False;_client_handle=None
 def start_subscriber(self,topics,cb):
  self._running=True;self._client_handle=2
  self._subscriber_stop=threading.Event();self._sub_thread=types.SimpleNamespace(is_alive=lambda:self._running)
 def active_subscribers(self):return int(self._running)
 def stop(self):self._running=False;self._client_handle=None
made=[]
def factory(*,account_id,trade_day):
 p=CoreProvider(sdk=sdk,sdk_version='0.3.71',transport=T(),event_channel=C(),account_id=account_id,trade_day=trade_day,pipe_name='offline',secret='offline-test-secret-0123456789abcdef')
 made.append(p);return p
s=QMTService.for_core_writable(provider_factory=factory,account_id='12345678')
s._start_heartbeat=lambda:None
s.start()
assert s.write_ready,s.write_block_reason
assert s.get_trading_calendar('SH',DAY,DAY)==[DAY]
assert s.get_tick_data('600875.SH')['stockStatus']==3
assert s.get_instrument_detail('600875.SH')['UpStopPrice']==24.2
order=OrderRequest(stock_code='600875.SH',volume=100,price=22.01,direction=Direction.BUY,strategy_id='policy',order_remark='POLICY:BUY:600875.SH|tid=offline')
assert str(s.submit_order(order))=='3061'
assert s.cancel_order('3061')==0
calls=made[0]._transport.calls
methods=[m for m,_ in calls]
assert methods.count('submit_order')==1 and methods.count('cancel_order')==1,methods
sub=[p for m,p in calls if m=='submit_order'][0];can=[p for m,p in calls if m=='cancel_order'][0]
assert sub['order_remark']=='POLICY:BUY:600875.SH|tid=offline' and sub['order_type']==23 and sub['order_volume']==100
assert '__qmt_gate_auth__' in sub and '__qmt_gate_auth__' in can,'financial calls must be signed'
assert can.get('order_sysid')=='3061'
assert [p for m,p in calls if m=='get_ticks'][0]=={'codes':['600875.SH']}
s.stop()
print('WRITABLE_WIRE_OK')
'''


def test_writable_core_service_wire_through_actual_sdk():
    if not (PINNED / "bigqmt_signal_trader/xtquant_compat.py").exists():
        pytest.skip("pinned .65 SDK is not available")
    run = subprocess.run([sys.executable, "-c", CODE, str(ROOT), str(PINNED)], cwd=ROOT,
                         env=dict(os.environ, PYTHONIOENCODING="utf-8", ACCOUNT_ID="12345678",
                                  LOG_TO_FILE="False", SHARED_ACCOUNT_MODE="off"),
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert "WRITABLE_WIRE_OK" in run.stdout, run.stdout[-3000:] + run.stderr[-5000:]
