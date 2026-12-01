"""Small explicit maintenance CLI for the shared position ledger.

No service control or order submission. Without --yes all account changes run
against a temporary copy only. Stop the relevant writers before applying.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager, closing
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from qmt_bridge.app.services import shared_schema
from qmt_bridge.app.services.shared_account import SharedAccountLedger
from ca_tool import GATEWAYS, backup, http, open_ledger, positions


def readonly(path):
    db = sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return db


@contextmanager
def working_file(path, apply, label):
    if apply:
        backup(path, label)
        yield path
    else:
        with tempfile.TemporaryDirectory(prefix="shared-mode-preview-") as folder:
            target = Path(folder)/"preview.sqlite3"
            source = readonly(path)
            destination = sqlite3.connect(target)
            try:
                source.backup(destination)
            finally:
                source.close()
                destination.close()
            yield target


def cost_candidates(book, strategy):
    """Replay only this strategy's accepted fills; uncertain history stays null."""
    with book.read_only() as db:
        if not db.execute("SELECT 1 FROM strategies WHERE strategy_id=?", (strategy,)).fetchone():
            raise ValueError("unknown strategy")
        rows = book._strategy_position_rows(db,strategy)
        result = []
        for row in rows:
            code, held = row["security"], row["quantity"]
            if held == 0:
                continue
            q, cost, problem = 0, 0, None
            adopted = db.execute("SELECT 1 FROM transfers WHERE destination=? AND transfer_id LIKE ?",
                                 (strategy,"adopt:"+code+":%")).fetchone()
            altered = db.execute("SELECT 1 FROM corporate_actions WHERE security=? AND COALESCE(shares_booked,0)!=0",
                                 (code,)).fetchone()
            voided = db.execute("SELECT 1 FROM transfers t JOIN intents i ON t.transfer_id='void-lost:'||i.intent_id "
                                "WHERE i.strategy_id=? AND i.security=?",(strategy,code)).fetchone()
            if adopted or altered or voided:
                problem = "包含领养、份额变化或冲销，请人工确认成本"
            for fill in db.execute(
                    "SELECT i.side,f.quantity,f.amount_cents FROM fills f JOIN intents i ON i.intent_id=f.intent_id "
                    "WHERE i.strategy_id=? AND i.security=? ORDER BY f.trade_day,i.created_at,f.rowid",
                    (strategy,code)):
                n = fill["quantity"]
                if fill["side"] == "BUY":
                    q += n
                    cost += fill["amount_cents"]
                elif n > q:
                    problem = "成交历史不能从零还原"
                    break
                else:
                    removed = cost if n == q else int((Decimal(cost)*n/q).to_integral_value(rounding=ROUND_HALF_UP))
                    cost -= removed
                    q -= n
            if q != held:
                problem = "成交还原数量与当前持仓不符"
            result.append({"security":code,"quantity":held,
                           "cost_cents":None if problem else cost,
                           "source":problem or "由本策略已接纳成交按不含费移动加权还原"})
        return {"strategy_id":strategy,"positions":result}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("inspect","migrate","costs","enable","register","refresh"))
    parser.add_argument("--gw", choices=tuple(GATEWAYS), default="sim")
    parser.add_argument("--ledger", type=Path, help="explicit offline copy instead of configured ledger")
    parser.add_argument("--strategy")
    parser.add_argument("--codes", default="")
    parser.add_argument("--costs", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--intent")
    parser.add_argument("--token-file", type=Path)
    parser.add_argument("--reason", default="manual shared position maintenance")
    parser.add_argument("--yes", action="store_true")
    args = parser.parse_args(argv)
    port, default = GATEWAYS[args.gw]
    path = (args.ledger or default).resolve()
    with closing(readonly(path)) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if args.command == "inspect":
            print(json.dumps({"schema_version":version,
                              "strategies":[dict(r) for r in db.execute("SELECT * FROM strategies")],
                              "positions":SharedAccountLedger._instrument_rows(db) if version==1
                              else [dict(r) for r in db.execute("SELECT * FROM instruments")],
                              "execution_pending":db.execute("SELECT COUNT(*) FROM intents WHERE "
                                  "state NOT IN ('DONE','SELL_SETTLEMENT_PENDING')").fetchone()[0]},
                             ensure_ascii=False,indent=2))
            return
    if args.command == "migrate":
        if version == 1:
            print("结构已经是 1，无需重复迁移")
            return
        with working_file(path,args.yes,"schema") as target:
            db = sqlite3.connect(target.as_uri()+"?mode=rw",uri=True)
            try:
                if db.execute("SELECT 1 FROM intents WHERE state NOT IN ('DONE','SELL_SETTLEMENT_PENDING')").fetchone():
                    raise ValueError("先核对未结束执行，再在停止网关的窗口迁移")
                shared_schema.migrate_positions(db)
            finally:
                db.close()
        print("结构迁移已应用" if args.yes else "副本迁移预演成功；原账本未改变。停止写入方后加 --yes 应用。")
        return
    if version != 1:
        raise ValueError("账本需先显式迁移到结构 1")
    book = open_ledger(path)
    if args.command == "costs":
        if not args.strategy or not args.out:
            parser.error("costs requires --strategy and --out")
        result = cost_candidates(book,args.strategy)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        print(f"成本候选已写入 {args.out}；原账本未改变")
        return
    if args.command == "refresh":
        if not args.intent:
            parser.error("refresh requires --intent")
        with book.read_only() as db:
            row = db.execute("SELECT strategy_id,state FROM intents WHERE intent_id=?", (args.intent,)).fetchone()
            if row is None:
                raise ValueError("unknown intent")
            sid, state = row["strategy_id"], row["state"]
        if not args.yes:
            print(f"预演：复查 {sid} / {args.intent}，当前 {state}，不提交或撤销订单")
            return
        if args.ledger:
            raise ValueError("refresh targets the configured live gateway; do not use --ledger")
        if not args.token_file:
            parser.error("refresh --yes requires the original strategy --token-file")
        token = args.token_file.read_text(encoding="utf-8").strip()
        backup(path,"refresh")
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/v1/strategy-accounts/{sid}/orders/{args.intent}/refresh",
            data=b"",method="POST",headers={"x-strategy-token":token})
        with urllib.request.urlopen(request,timeout=120) as response:
            result=json.load(response)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return
    codes = [c.strip().upper() for c in args.codes.split(",") if c.strip()]
    if not codes:
        parser.error("enable/register require --codes")
    costs = {}
    if args.command == "enable":
        if not args.strategy or not args.costs:
            parser.error("enable requires --strategy and --costs")
        candidate = json.loads(args.costs.read_text(encoding="utf-8"))
        if candidate["strategy_id"] != args.strategy:
            raise ValueError("cost file belongs to another strategy")
        costs = {r["security"]:r for r in candidate["positions"]}
    with book.read_only() as db:
        token = book._observation_token(db)
    broker_positions = positions(port)
    if broker_positions == []:
        # Position rows carry the account ID. Verify an empty one through the
        # selected gateway and its configured ledger before trusting absence.
        ops = http(port, "/api/v1/ops/overview")
        meta, status = ops["meta"], ops["positions_info"]
        if (meta.get("port") != port or meta.get("real") is not (args.gw == "real")
                or not ops["account"].get("connected") or status.get("error") or not status.get("at")
                or open_ledger(default).broker_account != book.broker_account
                or Decimal(str(http(port, "/api/v1/assets")["market_value"])) != 0):
            raise ValueError("empty broker positions cannot be verified for this ledger")
    with working_file(path,args.yes,args.command) as target:
        working = open_ledger(target)
        if args.command == "enable":
            result = working.enable_shared_strategy(args.strategy,codes,costs,broker_positions,args.reason,
                                                    expected_token=token)
        else:
            result = working.register_shared_securities(
                codes, broker_positions, args.reason, expected_token=token)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    print("已应用" if args.yes else "预演完成，原账本未改变；加 --yes 应用")


if __name__ == "__main__":
    main()
