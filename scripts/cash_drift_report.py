"""Daily read-only cash reconciliation: how far the broker's cash drifts from the ledger's strategy cash.

python cash_drift_report.py      # prints one line per gateway and appends to runtime/alert/cash_drift_history.json

The two never match in absolute terms (unallocated broker cash, fee rule vs real fees, dividends, interest), so the
report tracks  broker cash - sum(strategy cash) + capital allocated to strategies  and its change since the previous report. On the real
account a change above 50 yuan is flagged for a look (fee rule off, a dividend arrived, a manual trade...); the
simulated counter's fees differ from the rule by design, so it is only recorded. Nothing is written to any ledger.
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
                # Capital handed to a strategy out of unallocated cash moves cash between the two sides on purpose.
                allocated = Decimal(db.execute("SELECT COALESCE(SUM(amount_cents),0) FROM transfers "
                                               "WHERE source='UNALLOCATED'").fetchone()[0]) / 100
                # Dividends credited / dividend tax booked since the previous report move both sides together, so
                # they leave the difference unchanged; a receivable that already arrived raises it.
                since = datetime.strptime(history[key][-1]["at"], "%Y-%m-%d %H:%M").timestamp() if history.get(key) else 0
                booked = db.execute("SELECT COALESCE(SUM(CASE WHEN source='DIVIDEND' THEN amount_cents ELSE 0 END),0),"
                                    "COALESCE(SUM(CASE WHEN destination='DIVIDEND_TAX' THEN amount_cents ELSE 0 END),0) "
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
        change = diff - Decimal(rows[-1]["diff"]) if rows else None
        flagged = flag_above is not None and change is not None and abs(change) > flag_above
        rows.append({"at": now, "broker_cash": str(broker), "strategy_cash": str(strategies), "diff": str(diff),
                     "change": None if change is None else str(change), "flagged": flagged})
        del rows[:-60]
        text = "首次记录（作为基准）" if change is None else f"比上次变化 {change:+} 元"
        mark = "  ⚠️ 超过 50 元，请看一眼（费用规则偏差、分红到账或手动交易）" if flagged else ""
        print(f"{label}: 柜台现金 {broker} - 策略现金合计 {strategies} + 已分配本金 {allocated} = 差值 {diff}；{text}{mark}")
        if booked[0] or booked[1] or receivable:
            print(f"    分红送转：上次以来入账分红 {Decimal(booked[0]) / 100} 元、扣红利税 {Decimal(booked[1]) / 100} 元；"
                  f"待确认的应收分红 {receivable} 元（到账后会让差值上跳这么多）")
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    HISTORY.write_text(json.dumps(history, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
