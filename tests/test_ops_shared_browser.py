"""Render real ops responses with synthetic data in an isolated headless browser."""
from datetime import datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path
import re
import subprocess
import time

import pytest

from test_ops_view import page
from test_shared_review_fixes import order


def test_shared_pages_render_readonly_in_browser(page, tmp_path, monkeypatch):
    from qmt_bridge.app.routers import ops
    # Keep even historical dashboard data synthetic; never read the real drift log.
    monkeypatch.setattr(ops, "_drift_history", lambda: [])
    candidates = (
        Path("C:/Program Files/Google/Chrome/Application/chrome.exe"),
        Path("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"),
    )
    browser = next((p for p in candidates if p.exists()), None)
    if browser is None:
        pytest.skip("headless Chrome/Edge is not installed")
    ledger, counter, gw = page.ledger, page.counter, page.gw
    ledger.enable_shared_strategy("etf_r5", ["510300.SH"], {}, counter.get_positions(), "offline UI fixture")
    ledger.add_strategy("second_shared", "ETF", 1000000, "offline UI fixture", position_mode="shared")
    monkeypatch.setattr(gw, "require_market_session", True)
    monkeypatch.setattr(gw, "_require_session", gw.market_clock)
    monkeypatch.setattr(counter, "get_instrument_detail", lambda code: {
        "InstrumentStatus": 0, "VolumeMultiple": 1, "UpStopPrice": 4.4, "DownStopPrice": 3.0})
    monkeypatch.setattr(counter, "get_tick_data", lambda code: {
        "time": int(time.time() * 1000), "stockStatus": 3, "openInt": 13, "lastPrice": 4,
        "bidPrice": [3.99], "askPrice": [4.01], "bidVol": [120], "askVol": [500]})
    for sid,qty,price in (("etf_r5",1000,"4.00"),("second_shared",2000,"3.20")):
        result=gw.submit(sid,order("ui-"+sid,"510300.SH",qty,23,price))
        counter.fill(500)
        gw.refresh(sid,result["intent_id"])
    gw.account_snapshot("etf_r5")
    today=datetime.now().strftime("%Y%m%d")
    ex=(datetime.now()+timedelta(days=1)).strftime("%Y%m%d")
    ledger.record_corporate_action("510300.SH",ex,today,Decimal(".1"),Decimal(0),Decimal(0),
                                  source="QMT_FACTOR",evidence="offline synthetic browser fixture",
                                  cash_mode="receivable")
    before=page.path.read_bytes()
    routes=("overview","strategies/second_shared","reconcile","orders","trades","journal")
    payloads={}
    for route in routes:
        response=page.client.get("/api/v1/ops/"+route)
        assert response.status_code==200, response.text
        payloads["/api/v1/ops/"+route]=response.json()
    assert page.path.read_bytes()==before
    assert payloads["/api/v1/ops/strategies/second_shared"]["strategy"]["position_mode"]=="shared"
    def unavailable():
        raise RuntimeError("synthetic broker positions unavailable")
    monkeypatch.setattr(ops.qmt_service, "get_positions", unavailable)
    monkeypatch.setattr(ops, "_cache", ops._BrokerCache())
    offline=page.client.get("/api/v1/ops/strategies/second_shared")
    assert offline.status_code==200
    payloads["_offline_strategy"]=offline.json()
    assert page.path.read_bytes()==before
    source=(Path(__file__).resolve().parents[1]/"src/qmt_bridge/app/static/ops.html").read_text(encoding="utf-8")
    injected=(
        "<script>const QA_DATA="+json.dumps(payloads,ensure_ascii=False).replace("</","<\\/")+";"
        "window.fetch=async u=>{const key=String(u).split('?')[0];"
        "const data=location.hash.includes('offline=1')&&key.endsWith('/strategies/second_shared')"
        "?QA_DATA._offline_strategy:QA_DATA[key];return new Response(JSON.stringify(data),"
        "{status:200,headers:{'Content-Type':'application/json'}});};"
        "window.addEventListener('error',e=>document.body.dataset.qaError=e.message);"
        "setTimeout(()=>document.querySelectorAll('details').forEach(d=>d.open=true),1000);"
        "</script>"
    )
    source=source.replace("<script>",injected+"<script>",1)
    source=source.replace("<body>",'<body><div style="padding:8px;background:#fff4cc">离线合成数据，仅用于页面验证</div>',1)
    fixture=tmp_path/"shared_ui.html"
    fixture.write_text(source,encoding="utf-8")
    pages={
        "overview":("overview",["second_shared","共享"]),
        "positions":("strategy/second_shared/positions",["成交均价（不含费）","3.200","6,400.00","不可相加"]),
        "reconcile":("reconcile",["共享（2 个策略）","second_shared","一致"]),
        "trades":("trades",["报单前盘口","买一 3.99 · 卖一 4.01","对手一档","盘口滑点",
                            "导出筛选结果 CSV","/api/v1/ops/trades.csv?day_from="]),
        "pending":("pending",["分红分配明细","second_shared"]),
        "unavailable":("strategy/second_shared/positions?offline=1",["柜台未核实","3.200","6,400.00"]),
    }
    for name,(fragment,expected) in pages.items():
        image=tmp_path/(name+".png")
        result=subprocess.run(
            [str(browser),"--headless=new","--disable-gpu","--no-first-run",
             "--disable-background-networking","--disable-extensions",
             "--user-data-dir="+str(tmp_path/("profile-"+name)),
             "--window-size=1600,1100","--virtual-time-budget=3500",
             "--screenshot="+str(image),"--dump-dom",fixture.as_uri()+"#/"+fragment],
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        dom=result.stdout.decode("utf-8",errors="replace")
        (tmp_path/(name+".html")).write_text(dom,encoding="utf-8")
        assert result.returncode==0,result.stderr.decode(errors="replace")[-1500:]
        assert "data-qa-error" not in dom,dom[-3000:]
        rendered=re.sub(r"<script\b[^>]*>[\s\S]*?</script>","",dom)
        assert "读取失败" not in rendered,rendered[-3000:]
        for text in expected:
            assert text in rendered,(name,text,rendered[-2500:])
        if name=="unavailable":
            assert ">正常</span>" not in rendered
        assert image.exists() and image.stat().st_size>1000
        print("BROWSER_SCREENSHOT",image)
