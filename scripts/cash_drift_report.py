"""Daily read-only cash reconciliation: how far the broker's cash drifts from the ledger's strategy cash.

python cash_drift_report.py      # prints one line per gateway and appends to runtime/alert/cash_drift_history.json

The two never match in absolute terms (unallocated broker cash, fee rule vs real fees, dividends, interest), so the
report tracks  broker cash - sum(strategy cash) + (cash handed to strategies - cash handed back)  and its change since
the previous report. On the real account a change above 50 yuan is flagged for a look (fee rule off, a dividend
arrived, a manual trade...); the simulated counter's fees differ from the rule by design, so it is only recorded.
Nothing is written to any ledger.

Formula 2 (2026-11-09): cash handed back (a retired strategy, the operator's leftovers) is subtracted too, so it no
longer looks like drift. A row is only compared with an earlier row of the same formula; the first formula-2 row of
each account is a new baseline.
"""
import json
import sqlite3
import urllib.request
from datetime import datetime
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HISTORY = ROOT / "runtime" / "alert" / "cash_drift_history.json"
GATEWAYS = {
    "sim": ("模拟盘", 8001, ROOT / "data" / "shared_account.sqlite3", None),
    "real": ("实盘", 8003, ROOT / "data" / "real_rw" / "shared_account.sqlite3", Decimal("50")),
}
FORMULA = 2
# Known cash moves between the strategies and the cash no strategy owns, by transfer prefix: +1 handed to a strategy
# or the operator, -1 handed back. Same table as ops_view.POOL_FLOWS (a test keeps them equal).
POOL_FLOWS = {"add-strategy": 1, "op-fund": 1, "retire": -1, "op-ret": -1, "usale-ret": -1}


def pool_net_cents(db) -> int:
    return sum(POOL_FLOWS.get(tid.split(":", 1)[0], 0) * cents
               for tid, cents in db.execute("SELECT transfer_id, amount_cents FROM transfers"))


def main() -> None:
    history = json.loads(HISTORY.read_text(encoding="utf-8")) if HISTORY.exists() else {}
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    for key, (label, port, ledger, flag_above) in GATEWAYS.items():
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/assets", timeout=15) as r:
                broker = Decimal(str(json.load(r)["cash"])).quantize(Decimal("0.01"))
            db = sqlite3.connect(f"file:{ledger.as_posix()}?mode=ro", uri=True)
            try:
                strategies = Decimal(db.execute("SELECT COALESCE(SUM(cash_cents),0) FROM strategies").fetchone()[0]) / 100
                # Cash handed to a strategy, or back, moves cash between the two sides on purpose.
                allocated = Decimal(pool_net_cents(db)) / 100
                # Dividends credited / dividend tax booked since the previous report move both sides together, so
                # they leave the difference unchanged; a receivable that already arrived raises it.
                since = datetime.strptime(history[key][-1]["at"], "%Y-%m-%d %H:%M").timestamp() if history.get(key) else 0
                booked = db.execute("SELECT COALESCE(SUM(CASE WHEN source='DIVIDEND' THEN amount_cents ELSE 0 END),0),"
                                    "COALESCE(SUM(CASE WHEN destination='DIVIDEND_TAX' THEN amount_cents WHEN source='DIVIDEND_TAX' THEN -amount_cents ELSE 0 END),0) "
                                    "FROM transfers WHERE created_at>?", (since,)).fetchone()
                has_ca = db.execute("SELECT 1 FROM sqlite_master WHERE name='corporate_actions'").fetchone()
                receivable = Decimal(db.execute("SELECT COALESCE(SUM(cash_cents),0) FROM corporate_actions WHERE "
                                                "state='OPEN' AND cash_state='RECEIVABLE'").fetchone()[0]
                                     if has_ca else 0) / 100
            finally:
                db.close()
        except Exception as exc:
            print(f"{label}: 无法读取（{type(exc).__name__}），本次不记录")
            continue
        diff = broker - strategies + allocated
        rows = history.setdefault(key, [])
        same = rows and rows[-1].get("formula") == FORMULA
        change = diff - Decimal(rows[-1]["diff"]) if same else None
        flagged = flag_above is not None and change is not None and abs(change) > flag_above
        rows.append({"at": now, "broker_cash": str(broker), "strategy_cash": str(strategies), "diff": str(diff),
                     "change": None if change is None else str(change), "flagged": flagged, "formula": FORMULA})
        del rows[:-60]
        text = (f"比上次变化 {change:+} 元" if same else
                "口径已改为按净额抵销清退和操作员归还，本次作为新基准" if rows[:-1] else "首次记录（作为基准）")
        mark = "  ⚠️ 超过 50 元，请看一眼（费用规则偏差、分红到账或手动交易）" if flagged else ""
        print(f"{label}: 柜台现金 {broker} - 策略现金合计 {strategies} + 拨入减退回 {allocated} = 差值 {diff}；{text}{mark}")
        if booked[0] or booked[1] or receivable:
            print(f"    分红送转：上次以来入账分红 {Decimal(booked[0]) / 100} 元、扣红利税 {Decimal(booked[1]) / 100} 元；"
                  f"待确认的应收分红 {receivable} 元（到账后会让差值上跳这么多）")
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    HISTORY.write_text(json.dumps(history, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
