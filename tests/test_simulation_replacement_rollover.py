from datetime import date, datetime
import json
import sqlite3
from zoneinfo import ZoneInfo

import pytest
from scripts.simulation_replacement_rollover import capture_closed_session, check, verify_zero_fill


def test_rollover_groups_confirmed_late_fills_in_one_email(tmp_path):
    book = tmp_path / "book.sqlite3"
    with sqlite3.connect(book) as db:
        db.execute("CREATE TABLE intents(strategy_id, day, request_id)")
        db.executemany("INSERT INTO intents VALUES(?,?,?)",
                       [("v12","20261207","sim-replace:a"), ("weekly","20261207","sim-replace:b")])
    config = tmp_path / "sim.env"
    config.write_text("""SHARED_ACCOUNT_TOKENS_JSON='{"v12":"credential-v","weekly":"credential-w"}'""")
    out = tmp_path / "receipts"
    calls, mails = [], []

    def gateway(method, path, token=None):
        calls.append((method,path))
        if path.endswith("/ops/overview"):
            return {"meta":{"port":8001,"real":False}}
        if path == "/health":
            return {"simulation_order_replacement_enabled":True,"simulation_replacement_rollover_version":1}
        if path.startswith("/api/v1/trading_calendar?"):
            return {"calendar":["20261204","20261207","20261208"]}
        assert method=="POST" and path.endswith("/simulation-replacement-rollover?day=20261207")
        weekly = "/weekly/" in path
        assert token == ("credential-w" if weekly else "credential-v")
        return {"event_day":"20261207","orders":[{"original_intent_id":("a" if weekly else "b")*32,
            "security":"159980.SZ" if weekly else "513500.SH",
            "side":"SELL","late_original_filled":0 if weekly else 100,
            "replacement_filled":200,"original_state":"DONE","replacement_state":"DONE"}]}

    def mail(*params):
        mails.append(params)

    for _ in range(2):
        result=check(date(2026,12,8),book,config,out,gateway,mail)
        assert result["status"]=="CHECKED" and result["mail"]=="SENT"
    assert len(mails)==1 and "513500.SH" in mails[0][1] and "159980.SZ" not in mails[0][1]
    receipt=json.loads((out/"rollover_check_20261207_20261208.json").read_text(encoding="utf-8"))
    assert receipt["review_session"]=="20261208" and len(receipt["reviewed"])==2
    assert all("simulation-replacement-rollover" in path for method,path in calls if method=="POST")


@pytest.mark.parametrize("real_policy", [False, True])
def test_next_session_corrects_confirmed_excess_and_emails(tmp_path, real_policy):
    ledger=tmp_path/"sim.sqlite3"
    with sqlite3.connect(ledger) as db:
        db.execute("CREATE TABLE intents(strategy_id,day,request_id)")
        db.executemany("INSERT INTO intents VALUES(?,?,?)",
                       [(strategy,"20261207","sim-replace:original")
                        for strategy in (("policy","operator") if real_policy else ("v12","weekly"))])
    env=tmp_path/"sim.env"
    env.write_text("w" if real_policy else """SHARED_ACCOUNT_TOKENS_JSON='{"v12":"v","weekly":"w"}'""")
    posts=[]
    def api(method,path,token=None):
        if path.endswith("/ops/overview"):
            return {"meta":{"port":8003 if real_policy else 8001,"real":real_policy}}
        if path=="/health":
            return {"real_policy_order_replacement_enabled":True,"simulation_order_replacement_enabled":True,
                    "simulation_replacement_rollover_version":1}
        if "/trading_calendar?" in path:
            return {"calendar":["20261207","20261208"]}
        if "simulation-replacement-rollover" in path:
            assert not real_policy or "/policy/" in path
            return {"event_day":"20261207","orders":[{"original_intent_id":("a" if token=="w" else "b")*32,
                "security":"159980.SZ","side":"SELL","late_original_filled":200,"replacement_filled":300,
                "original_state":"DONE","replacement_state":"DONE","confirmed_excess":200}]}
        posts.append(path)
        assert token=="w" and method=="POST"
        if path.endswith("simulation-excess-correction"):
            return {"intent_id":"c"*32,"status":"UNKNOWN"}
        assert path.endswith("/refresh")
        return {"intent_id":"c"*32,"state":"DONE","filled":200}

    mails=[]
    report=check(date(2026,12,8),ledger,env,tmp_path/"mail",api,lambda *args:mails.append(args),
                 correct=True,real_policy=real_policy)
    assert report["status"]=="CHECKED" and report["corrections"][0]["filled"]==200
    assert len(posts)==2 and len(mails)==1 and "修正状态 DONE" in mails[0][1]
    assert ("实盘 Policy" in mails[0][0]) is real_policy


def test_close_capture_refreshes_pending_original_without_replacing_it(tmp_path):
    book=tmp_path/"sim.sqlite3"
    with sqlite3.connect(book) as db:
        db.execute("CREATE TABLE intents(strategy_id,day,request_id)")
        db.execute("INSERT INTO intents VALUES('v12','20261207','sim-replace:original')")
    settings=tmp_path/"sim.env"
    settings.write_text("""SHARED_ACCOUNT_TOKENS_JSON='{"v12":"secret"}'""")
    current={"original_intent_id":"a"*32,"replacement_intent_id":"b"*32,
             "original_state":"CANCEL_PENDING","replacement_state":"DONE",
             "original_filled":0,"replacement_filled":300}
    writes=[]

    def api(method,path,token=None):
        if path.endswith("/ops/overview"):
            return {"meta":{"port":8001,"real":False}}
        if path=="/health":
            return {"simulation_replacement_rollover_version":1}
        assert token=="secret"
        if method=="POST":
            writes.append(path)
            current.update(original_state="DONE",original_filled=300)
            return current
        assert path.endswith("?day=20261207")
        return {"event_day":"20261207","orders":[current.copy()]}

    output=capture_closed_session(datetime(2026,12,7,15,20),book,settings,tmp_path/"receipts",api)
    assert output["reviewed"][0]["original_filled"]==300
    assert writes==[f"/api/v1/strategy-accounts/v12/orders/{'a'*32}/refresh"]
    assert (tmp_path/"receipts"/"close_capture_20261207.json").is_file()


def test_deployment_evidence_rejects_prior_day_snapshot_missing_order_and_late_fill():
    cn=ZoneInfo("Asia/Shanghai")
    now=datetime(2026,12,8,17,30,tzinfo=cn)
    expected=[("v12","513500.SH","a"*32),("guosheng","159980.SZ","b"*32)]
    rows=[{"strategy":strategy,"security":code,"original_intent_id":iid,
           "original_state":"DONE","original_execution":"NO_FILL","original_filled":0}
          for strategy,code,iid in expected]
    receipt={"original_session":"20261207","review_session":"20261208",
             "observed_at":"2026-12-08T10:45:30+08:00","gateway":"http://127.0.0.1:8001",
             "errors":[],"reviewed":rows}
    assert verify_zero_fill(receipt,"20261207",expected,now)["original_count"]==2
    for invalid in (
        {**receipt,"observed_at":"2026-12-07T15:22:30+08:00"},
        {**receipt,"reviewed":rows[:1]},
        {**receipt,"reviewed":[rows[0],{**rows[1],"original_state":"CANCEL_PENDING"}]},
        {**receipt,"reviewed":[rows[0],{**rows[1],"original_filled":100}]},
        {**receipt,"errors":[{"strategy":"v12","error":"TimeoutError"}]},
    ):
        with pytest.raises(ValueError):
            verify_zero_fill(invalid,"20261207",expected,now)
