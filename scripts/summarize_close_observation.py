import json,collections,datetime,urllib.request
from pathlib import Path
p=Path('docs/test-evidence/2026-09-11-close-interfaces.jsonl');rs=[json.loads(x) for x in p.read_text(encoding='utf8').splitlines()];ss=[r for r in rs if r['kind']=='sample'];issues=[];codes=['300468.SZ','600875.SH','603259.SH'];lat=[]
for s in ss:
 g=s['gate']
 for scope in ['gate','policy']:
  for k,v in s[scope].items():
   if v.get('status')!=200:issues.append([s['at'],scope,k,v.get('error')])
   lat.append(v['ms'])
 if not g['health']['data']['connected']:issues.append([s['at'],'disconnected'])
 if g['orders']['data']!=ss[0]['gate']['orders']['data']:issues.append([s['at'],'orders_changed'])
 if g['trades']['data']!=ss[0]['gate']['trades']['data']:issues.append([s['at'],'trades_changed'])
 positions={x['stock_code']:x for x in g['positions']['data']['positions']}
 if abs(g['assets']['data']['market_value']-sum(x['market_value'] for x in positions.values()))>.01:issues.append([s['at'],'position_asset_mismatch'])
 for c in codes:
  st=s['policy'][c]['data'][0]['snapshot_json'];q=positions[c]['volume']
  fills=[x for x in g['trades']['data']['trades'] if x['stock_code']==c and x['side']=='BUY']
  if q!=st['shares_total'] or q!=sum(x['traded_volume'] for x in fills):issues.append([s['at'],c,'qty_mismatch'])
  if abs(st['cost_total']-sum(x['traded_amount'] for x in fills))>.01:issues.append([s['at'],c,'cost_mismatch'])
  if abs(st['cost_total']+st['frozen_budget_remaining']-st['plan_total_budget'])>.01:issues.append([s['at'],c,'budget_mismatch'])
  if st['order_inflight'] or st['active_buy_task'] or st['active_sell_task']:issues.append([s['at'],c,'active_task'])
  for period in ['1m','1d']:
   bars=g['batch_'+period]['data'][c]
   if len(bars)!=3 or [b['time'] for b in bars]!=sorted(set(b['time'] for b in bars)):issues.append([s['at'],c,period,'bar_count_or_time'])
   for b in bars:
    if not b['low']<=min(b['open'],b['close'])<=max(b['open'],b['close'])<=b['high']:issues.append([s['at'],c,period,'ohlc'])
last=ss[-1]; finals={}
for c in codes:
 g=last['gate'];st=last['policy'][c]['data'][0]['snapshot_json'];prices=[g['tick_'+c]['data']['lastPrice'],g['batch_1m']['data'][c][-1]['close'],g['batch_1d']['data'][c][-1]['close'],st['last_close_for_adj']]
 finals[c]={'prices_tick_minute_day_policy':prices,'close_day':st['last_close_for_adj_day'],'qty':st['shares_total'],'equal':max(prices)-min(prices)<1e-8}
summary={'start':ss[0]['at'],'end':last['at'],'samples':len(ss),'http_requests':len(lat),'max_http_ms':max(lat),'invariant_failures':issues,'final_prices':finals,'asset_equation_differences':sorted(set(round(s['gate']['assets']['data']['total_asset']-s['gate']['assets']['data']['cash']-s['gate']['assets']['data']['market_value'],2) for s in ss)),'ws_kinds':dict(collections.Counter(r['kind'] for r in rs if r['kind']!='sample')),'limitations':['14:57 boundary missed; sampler started 14:59:14','No real order placement or cancellation probes','Asset equation discrepancy unresolved upstream','Future calendar returns empty/incomplete dates','Download acknowledgement alone does not prove an uncached historical download']}
Path('docs/test-evidence/2026-09-11-close-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps(summary,ensure_ascii=False,indent=2))
