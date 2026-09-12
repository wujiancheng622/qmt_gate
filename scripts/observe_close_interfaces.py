import json,time,datetime,urllib.request,threading,asyncio
from pathlib import Path
ROOT=Path(r'D:\src\qmt_gate\docs\test-evidence'); ROOT.mkdir(exist_ok=True)
OUT=ROOT/'2026-09-11-close-interfaces.jsonl'
lock=threading.Lock()
codes=['300468.SZ','600875.SH','603259.SH']
end=datetime.datetime(2026,9,11,15,5,45).timestamp()
def save(x):
 with lock:
  with OUT.open('a',encoding='utf-8') as f: f.write(json.dumps(x,ensure_ascii=False,default=str)+'\n')
def req(base,path,body=None):
 t=time.monotonic()
 try:
  r=urllib.request.Request(base+path,data=json.dumps(body).encode() if body else None,headers={'Content-Type':'application/json'})
  with urllib.request.urlopen(r,timeout=5) as f: data=json.load(f); status=f.status
  return {'status':status,'ms':round((time.monotonic()-t)*1000),'data':data}
 except Exception as e: return {'error':str(e),'ms':round((time.monotonic()-t)*1000)}
def ws():
 async def run():
  try:
   import websockets
   async with websockets.connect('ws://127.0.0.1:8001/api/v1/ws/events',ping_interval=20,ping_timeout=10) as sock:
    save({'kind':'ws_connected','at':datetime.datetime.now().isoformat()})
    while time.time()<end:
     try:
      msg=await asyncio.wait_for(sock.recv(),timeout=5)
      save({'kind':'ws_event','at':datetime.datetime.now().isoformat(),'message':msg})
     except asyncio.TimeoutError: pass
    save({'kind':'ws_alive_at_end','at':datetime.datetime.now().isoformat()})
  except Exception as e: save({'kind':'ws_error','error':str(e),'at':datetime.datetime.now().isoformat()})
 asyncio.run(run())
thread=threading.Thread(target=ws,daemon=True);thread.start()
while time.time()<end:
 started=time.time(); row={'kind':'sample','at':datetime.datetime.now().isoformat(),'gate':{},'policy':{}}
 for key,path in [('health','/health'),('orders','/api/v1/orders'),('trades','/api/v1/trades'),('positions','/api/v1/positions'),('assets','/api/v1/assets')]: row['gate'][key]=req('http://127.0.0.1:8001',path)
 for code in codes:
  row['gate']['tick_'+code]=req('http://127.0.0.1:8001','/api/v1/tick?stock_code='+code)
  row['policy'][code]=req('http://127.0.0.1:8765','/api/snapshots?symbol='+code+'&limit=1')
 for period in ['1m','1d']:
  row['gate']['batch_'+period]=req('http://127.0.0.1:8001','/api/v1/market_data/batch',{'stock_list':codes,'field_list':['time','open','high','low','close','volume','amount','preClose'],'period':period,'count':3,'dividend_type':'none','fill_data':False,'download':False})
 row['policy']['runtime']=req('http://127.0.0.1:8765','/api/runtime-status')
 save(row)
 print(row['at'],'sample saved', 'errors='+str([(k,v.get('error',v.get('status'))) for k,v in row['gate'].items() if v.get('status')!=200]),flush=True)
 time.sleep(max(0,min(15-(time.time()-started),end-time.time())))
thread.join(timeout=7)
print('DONE '+str(OUT),flush=True)
