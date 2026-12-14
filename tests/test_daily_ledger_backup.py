from datetime import datetime, timedelta
import sqlite3
from contextlib import closing

import pytest
from scripts import daily_ledger_backup as backup


def test_snapshot_retention_and_failure(tmp_path, monkeypatch):
    source = tmp_path / "ledger.db"
    folder = tmp_path / "daily"
    now = datetime(2026, 12, 14, 15, 10)
    assert backup.archive(source, folder, now.replace(hour=14)) == "BEFORE_CLOSE"
    with closing(sqlite3.connect(source)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        for table in ("control", "strategies", "strategy_positions", "intents", "fills"):
            db.execute(f"CREATE TABLE {table} (trade_day TEXT)")
        db.execute("INSERT INTO fills VALUES ('20261214')")
        db.commit()
        folder.mkdir()
        special = folder / "manual.sqlite3"
        special.touch()
        days = [now - timedelta(days=i) for i in range(1, 51)]
        prior = [d for d in days if d.weekday() < 5][:30]
        for d in prior:
            (folder / f"shared_account_{d:%Y%m%d}.sqlite3").touch()
        with monkeypatch.context() as m:
            m.setattr(backup, "trading_day", lambda *_: False)
            assert backup.archive(source, folder, now) == "NON_TRADING_DAY"
            m.setattr(backup, "trading_day", lambda *_: True)
            m.setattr(backup, "check_copy", lambda _: pytest.fail("bad backup"))
            with pytest.raises(pytest.fail.Exception):
                backup.archive(source, folder, now)
            assert len(list(folder.glob("shared_account*"))) == 30
        assert backup.archive(source, folder, now) == "VERIFIED"
        assert backup.archive(source, folder, now) == "ALREADY_VERIFIED"
        assert special.exists()
        assert len(list(folder.glob("shared_account*"))) == 30
        assert not (folder / f"shared_account_{prior[-1]:%Y%m%d}.sqlite3").exists()
        with closing(sqlite3.connect(folder / "shared_account_20261214.sqlite3")) as saved:
            assert saved.execute("SELECT * FROM fills").fetchall() == [("20261214",)]
