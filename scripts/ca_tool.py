"""Operator tool for corporate actions (dividends, bonus shares) on a shared ledger.

python ca_tool.py list   [--gw sim|real] [--all]
python ca_tool.py scan   [--gw ...]                       # ask the gateway to look up QMT factors now
python ca_tool.py check  EVENT_ID [--gw ...]              # recompute and show the cash evidence, changes nothing
python ca_tool.py confirm EVENT_ID --evidence TEXT [--gw ...] --yes   # credit a receivable dividend
python ca_tool.py book   EVENT_ID SHARES --evidence TEXT [--gw ...] --yes
python ca_tool.py close  EVENT_ID --evidence TEXT [--not-paid] [--gw ...] --yes
python ca_tool.py reverse EVENT_ID --evidence TEXT [--gw ...] --yes
python ca_tool.py tax --receipt PATH --evidence TEXT [--gw ...] [--yes]

Every write first copies the ledger to <ledger dir>/ca_backups/. Without --yes a write only prints what it would do.
Design: docs/upgrade/corporate_actions_design.md. Account ids are never printed.
"""
import argparse
from contextlib import closing
import json
import sqlite3
import sys
import tempfile
import urllib.request
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from qmt_bridge.app.services.shared_account import SharedAccountLedger, amount, to_cents  # noqa: E402

GATEWAYS = {"sim": (8001, ROOT / "data" / "shared_account.sqlite3"),
            "real": (8003, ROOT / "data" / "real_rw" / "shared_account.sqlite3")}
DRIFT = ROOT / "runtime" / "alert" / "cash_drift_history.json"
STATE_TEXT = {"OPEN": "待处理", "DONE": "已完成", "MANUAL": "需人工", "REVERSED": "已冲回"}
CASH_TEXT = {"NONE": "无现金", "RECEIVABLE": "应收（未入账）", "CREDITED": "已入账", "NOT_OWNED": "不归任何策略",
             "NOT_PAID": "确认未发放"}


def http(port, path, method="GET"):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, data=b"" if method == "POST" else None)
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def positions(port):
    rows = http(port, "/api/v1/positions")
    return rows.get("positions", rows) if isinstance(rows, dict) else rows


def open_ledger(path):
    db = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        account = db.execute("SELECT account_id FROM control").fetchone()[0]
    finally:
        db.close()
    return SharedAccountLedger(path, account)


def backup(path, label):
    folder = path.parent / "ca_backups"
    folder.mkdir(exist_ok=True)
    target = folder / f"{path.stem}_{datetime.now():%Y%m%d_%H%M%S_%f}_{label}.sqlite3"
    src, dst = sqlite3.connect(path), sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    print(f"已备份账本：{target}")


def describe(e):
    text = (f"{e['event_id']}  归属 {e['owner']}  登记日 {e['record_date']}  应得 {e['entitled_qty']} 股\n"
            f"    每股现金 {e['cash_per_share']} 元 → {amount(e['cash_cents'])} 元（{CASH_TEXT.get(e['cash_state'], e['cash_state'])}）")
    if Decimal(e["shares_expected"]) > 0:
        booked = "未到账" if e["shares_booked"] is None else f"已入账 {e['shares_booked']} 股"
        text += f"\n    送股 {e['bonus_per_share']} 转增 {e['gift_per_share']} /股 → 应得 {e['shares_expected']} 股（{booked}）"
    text += f"\n    状态：{STATE_TEXT.get(e['state'], e['state'])}"
    for row in e.get("allocations", []):
        text += f"\n    {row['strategy_id']}：登记日 {row['entitled_qty']} 份，分配 {amount(row['cash_cents'])} 元"
    if e["note"]:
        text += f"\n    备注：{e['note']}"
    return text


def drift_since(gw, ex_date):
    """Cash-drift report rows from the day before the ex-date on: a dividend that arrived shows as a rise."""
    if not DRIFT.exists():
        return []
    rows = json.loads(DRIFT.read_text(encoding="utf-8")).get(gw, [])
    day = f"{ex_date[:4]}-{ex_date[4:6]}-{ex_date[6:]}"
    before = [r for r in rows if r["at"] < day]
    return before[-1:] + [r for r in rows if r["at"] >= day]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["list", "scan", "check", "confirm", "book", "close", "reverse", "tax"])
    ap.add_argument("event_id", nargs="?")
    ap.add_argument("shares", nargs="?", type=int)
    ap.add_argument("--gw", choices=list(GATEWAYS), default="real")
    ap.add_argument("--evidence", default="")
    ap.add_argument("--not-paid", action="store_true")
    ap.add_argument("--receipt", type=Path, help="identified broker dividend tax settlement JSON")
    ap.add_argument("--actual-cash", help="shared dividend actual received yuan")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--ledger", type=Path, help="work on this ledger file instead (e.g. a copy)")
    a = ap.parse_args()
    port, path = GATEWAYS[a.gw]
    path = a.ledger or path
    if a.command == "scan":
        recorded = http(port, "/api/v1/corporate-actions/scan", "POST")["recorded"]
        print(f"新记录 {len(recorded)} 个事件")
        for e in recorded:
            print(describe(e))
        return
    ledger = open_ledger(path)
    if a.command == "tax":
        if a.receipt is None:
            ap.error("tax requires --receipt")
        receipt = json.loads(a.receipt.read_text(encoding="utf-8-sig"))
        if a.yes:
            backup(path,"stock-tax")
            changed = ledger.confirm_shared_stock_tax(receipt,a.evidence)
        else:
            with tempfile.TemporaryDirectory(prefix="shared-tax-preview-") as tmp:
                preview = Path(tmp)/"ledger.sqlite3"
                with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True)) as source:
                    with closing(sqlite3.connect(preview)) as dest:
                        source.backup(dest)
                changed = open_ledger(preview).confirm_shared_stock_tax(receipt,a.evidence)
            print("预演完成，原账本未改变。")
        print("凭证已核验，需按实扣调整。" if changed and not a.yes else
              "已记录实扣。" if changed else "同一份凭证已经确认。")
        return
    if a.command == "list":
        events = ledger.corporate_action_list(since="" if a.all else datetime.now().strftime("%Y%m01"))
        print(f"{a.gw}: {len(events)} 个事件" + ("" if a.all else "（本月及未完成的）"))
        for e in events:
            print(describe(e))
        return
    events = {e["event_id"]: e for e in ledger.corporate_action_list()}
    e = events.get(a.event_id)
    if e is None:
        sys.exit(f"没有这个事件或它已不在待处理列表：{a.event_id}")
    print(describe(e))
    if a.command == "check" or a.command == "confirm":
        expected = (Decimal(e["entitled_qty"]) * Decimal(e["cash_per_share"])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        print(f"    复算：{e['entitled_qty']} 股 × {e['cash_per_share']} 元 = {expected} 元")
        print("    现金差值报告（分红到账时差值会上跳约这个金额；已入账的分红不会再让差值变化）：")
        for r in (drift_since(a.gw, e["ex_date"]) if a.ledger is None else []):
            print(f"      {r['at']}  差值 {r['diff']}  变化 {r['change']}")
        if a.command == "check":
            return
    if len(a.evidence.strip()) < 20:
        sys.exit("--evidence 至少 20 个字：写清楚依据（到账核对结果、公告编号、用户同意的时间）")
    actual = to_cents(a.actual_cash) if a.actual_cash is not None else None
    if a.command == "confirm" and e["owner"] == "__SHARED__":
        if actual is None or actual <= 0:
            sys.exit("共享分红确认需 --actual-cash 实收总额")
        weights = {r["strategy_id"]:r["entitled_qty"] for r in e["allocations"]}
        allocation = ledger._allocate_cash(actual,weights)
        print(f"实收 {amount(actual)} 元；与原应收差额 {amount(actual-e['cash_cents'])} 元")
        for sid,cents in allocation.items():
            print(f"    {sid}: {amount(cents)} 元")
    if not a.yes:
        print("（预演：加 --yes 才会写入账本）")
        return
    backup(path, a.command)
    if a.command == "confirm":
        result = ledger.confirm_dividend_paid(a.event_id, a.evidence, actual_cash_cents=actual)
    elif a.command == "book":
        if a.shares is None:
            sys.exit("book 需要股数")
        token = ledger.observation_token()
        result = ledger.book_corporate_shares(
            a.event_id, a.shares, a.evidence, positions(port), expected_token=token)
    elif a.command == "close":
        result = ledger.close_corporate_action(a.event_id, a.evidence, cash_not_paid=a.not_paid)
    else:
        result = ledger.reverse_corporate_action(a.event_id, a.evidence, positions(port))
    print("已写入：")
    print(describe(result))


if __name__ == "__main__":
    main()
