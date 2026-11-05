"""How the cost of one ledger transaction grows with the number of intents (review item P2-3).

    python ledger_timing.py                      # synthetic ledger, no real file touched
    python ledger_timing.py --snapshot PATH      # read-only snapshot copy of a real ledger (sqlite backup API)

Every SharedAccountLedger transaction is BEGIN IMMEDIATE and runs a table-wide INSERT OR IGNORE over intents;
the optimistic observation token reads every intent. Copies live in a temp directory and are deleted afterwards.
"""
import argparse
import os
import sqlite3
import sys
import tempfile
import time
import uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # also works under python -I
from fake_counter import ACCOUNT  # noqa: E402

from qmt_bridge.app.services.shared_account import OpeningHolding, SharedAccountLedger  # noqa: E402


def bench(ledger, strategy, label):
    for name, fn in (("observation_token", ledger.observation_token),
                     ("view", lambda: ledger.view(strategy)),
                     ("owns_order_remark", lambda: ledger.owns_order_remark(strategy, "x"))):
        start = time.perf_counter()
        for _ in range(20):
            fn()
        print(f"{label:>16}  {name:<18} {(time.perf_counter() - start) / 20 * 1000:8.2f} ms/call")


def grow(path, factor):
    """Append (factor - 1) copies of every intent (fresh ids, remarks, past days) plus their fee rows."""
    db = sqlite3.connect(path)
    cols = [c[1] for c in db.execute("PRAGMA table_info(intents)")]
    rows = db.execute("SELECT * FROM intents").fetchall()
    at = {name: cols.index(name) for name in ("intent_id", "request_id", "order_remark", "day")}
    for k in range(factor - 1):
        batch = []
        for row in rows:
            row, new = list(row), uuid.uuid4().hex
            row[at["intent_id"]], row[at["request_id"]], row[at["order_remark"]] = new, new, "grow:" + new
            row[at["day"]] = "2025%04d" % k
            batch.append(row)
        db.executemany(f"INSERT INTO intents VALUES({','.join('?' * len(cols))})", batch)
        db.executemany("INSERT INTO fee_accounting(intent_id,booked_cents,final_cents) VALUES(?,0,0)",
                       [(r[at["intent_id"]],) for r in batch])
    db.commit()
    count = db.execute("SELECT COUNT(*) FROM intents").fetchone()[0]
    db.close()
    return count


def synthetic(path, intents):
    ledger = SharedAccountLedger(path, ACCOUNT)
    ledger.initialize({"policy": 10_000_000}, 10_000_000, (OpeningHolding("600036.SH", "policy", 100, 100),),
                      observed_at=time.time() - 1)
    ledger.observation_token()           # creates the fee/corporate-action tables
    db = sqlite3.connect(path)
    for i in range(intents):
        iid = uuid.uuid4().hex
        db.execute("INSERT INTO intents(intent_id,strategy_id,request_id,request_body,security,side,quantity,"
                   "price_cap_cents,fee_cap_cents,remaining_reserve,filled,state,send_done,child_set_verified,day,"
                   "created_at,order_remark) VALUES(?,?,?,?,?,?,?,?,?,0,0,'DONE',1,1,?,?,?)",
                   (iid, "policy", iid, '{"submission": null}', "600036.SH", "BUY", 100, 4000, 500,
                    "2026%04d" % (i % 9999), time.time(), "syn:" + iid))
        db.execute("INSERT INTO fee_accounting(intent_id,booked_cents,final_cents) VALUES(?,0,0)", (iid,))
    db.commit()
    db.close()
    return ledger, "policy"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", help="real ledger to copy read-only (sqlite backup API); default: synthetic")
    ap.add_argument("--intents", type=int, default=2658, help="synthetic ledger size before growing")
    ap.add_argument("--factor", type=int, default=12, help="grow the ledger to this multiple")
    args = ap.parse_args()
    folder = tempfile.mkdtemp()
    path = Path(folder) / "ledger_copy.sqlite3"
    if args.snapshot:
        src = sqlite3.connect(f"file:{Path(args.snapshot).resolve().as_posix()}?mode=ro", uri=True, timeout=2)
        dst = sqlite3.connect(path)
        src.backup(dst)
        src.close()
        account = dst.execute("SELECT account_id FROM control").fetchone()[0]
        strategy = dst.execute("SELECT strategy_id FROM strategies ORDER BY strategy_id LIMIT 1").fetchone()[0]
        dst.close()
        ledger = SharedAccountLedger(path, account)
    else:
        ledger, strategy = synthetic(path, args.intents)
    count = sqlite3.connect(path).execute("SELECT COUNT(*) FROM intents").fetchone()[0]
    bench(ledger, strategy, f"{count} intents")
    bench(ledger, strategy, f"{grow(path, args.factor)} intents")
    for name in os.listdir(folder):
        os.remove(os.path.join(folder, name))
    os.rmdir(folder)


if __name__ == "__main__":
    main()
