"""After-close snapshot of the Windows simulation gateway ledger only."""
from contextlib import closing
from datetime import datetime, time, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
import tempfile
from time import monotonic
from urllib.request import ProxyHandler, build_opener

DATA = Path(__file__).resolve().parents[1] / "data"
LEDGER = DATA / "shared_account.sqlite3"
ARCHIVE = DATA / "daily_ledger_backups"
CN = timezone(timedelta(hours=8))


def trading_day(source, day):
    # A confirmed fill establishes the session even during evening maintenance.
    if source.execute("SELECT 1 FROM fills WHERE trade_day=? LIMIT 1", (day,)).fetchone():
        return True
    start = (datetime.strptime(day, "%Y%m%d") - timedelta(days=14)).strftime("%Y%m%d")
    url = f"http://127.0.0.1:8001/api/v1/trading_calendar?market=SH&start_time={start}&end_time={day}"
    with build_opener(ProxyHandler({})).open(url, timeout=10) as response:
        dates = json.load(response)["calendar"]
    if not isinstance(dates, list) or not dates or not all(
        isinstance(d, str) and re.fullmatch(r"[0-9]{8}", d) for d in dates
    ):
        raise ValueError("Trading calendar unavailable")
    return day in dates


def check_copy(db):
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("Invalid ledger snapshot")
    for table in ("control", "strategies", "strategy_positions", "intents", "fills"):
        db.execute(f"SELECT 1 FROM {table} LIMIT 1")


def archive(ledger, folder, now):
    day = now.strftime("%Y%m%d")
    if now.time() < time(15, 5):
        return "BEFORE_CLOSE"
    target = folder / f"shared_account_{day}.sqlite3"
    if target.exists():
        with closing(sqlite3.connect(target.as_uri() + "?mode=ro&immutable=1", uri=True)) as saved:
            check_copy(saved)
        status = "ALREADY_VERIFIED"
    else:
        with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True)) as source:
            if not trading_day(source, day):
                return "NON_TRADING_DAY"
            folder.mkdir(parents=True, exist_ok=True)
            deadline = monotonic() + 60

            def progress(code, remaining, total):
                if code != sqlite3.SQLITE_DONE and monotonic() >= deadline:
                    raise TimeoutError("Ledger backup timed out")

            with tempfile.TemporaryDirectory(dir=folder) as work:
                tmp = Path(work) / "snapshot.sqlite3"
                with closing(sqlite3.connect(tmp)) as dest:
                    source.backup(dest, pages=1024, progress=progress)
                    dest.execute("PRAGMA journal_mode=DELETE")
                    check_copy(dest)
                # Publish once, without overwriting a concurrent successful run.
                target.hardlink_to(tmp)
        status = "VERIFIED"
    snapshots = sorted(
        p for p in folder.glob("shared_account_*.sqlite3")
        if re.fullmatch(r"shared_account_[0-9]{8}\.sqlite3", p.name)
        and p.name <= target.name and p.is_file() and not p.is_symlink()
    )
    for old in snapshots[:-30]:
        old.unlink()
    return status


if __name__ == "__main__":
    now = datetime.now(CN)
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    try:
        result = archive(LEDGER, ARCHIVE, now)
    except Exception as exc:
        result = "FAILED " + type(exc).__name__
        raise
    finally:
        with (ARCHIVE / "backup.log").open("a", encoding="utf-8") as log:
            log.write(f"{now.isoformat()} {result}\n")
