"""Offline migration checks; all databases are pytest temporary files."""

import sqlite3
import time

import pytest

from qmt_bridge.app.services.shared_account import OpeningHolding, SharedAccountLedger
from qmt_bridge.app.services import shared_schema


def as_legacy_fixture(db):
    """Build version-0 test input from the current initializer, never a runtime tool."""
    db.commit()
    db.execute("PRAGMA foreign_keys=OFF")
    rows = db.execute(
        "SELECT i.security,i.asset_type,i.owner,"
        "CASE WHEN i.owner='UNASSIGNED' THEN i.unassigned_quantity ELSE "
        "COALESCE((SELECT SUM(p.quantity) FROM strategy_positions p WHERE p.security=i.security),0) END,"
        "i.sellable,i.blocked FROM instruments i").fetchall()
    db.execute("BEGIN")
    db.execute("DROP TABLE corporate_action_allocations")
    db.execute("DROP TABLE strategy_positions")
    db.execute("DROP TABLE instruments")
    db.execute("CREATE TABLE instruments(security TEXT PRIMARY KEY,asset_type TEXT NOT NULL,"
               "owner TEXT NOT NULL,quantity INTEGER NOT NULL,sellable INTEGER NOT NULL,blocked INTEGER NOT NULL DEFAULT 0)")
    db.executemany("INSERT INTO instruments VALUES(?,?,?,?,?,?)",rows)
    db.execute("ALTER TABLE strategies DROP COLUMN shared_since_day")
    db.execute("ALTER TABLE strategies DROP COLUMN position_mode")
    db.execute("ALTER TABLE fills DROP COLUMN cost_removed_cents")
    db.execute("PRAGMA user_version=0")
    db.commit()


@pytest.fixture
def old_db(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    ledger = SharedAccountLedger(path, "test-account")
    ledger.initialize(
        {"policy": 1000000, "v12": 2000000}, 4000000,
        (
            OpeningHolding("600000.SH", "policy", 100, 100, "STOCK"),
            OpeningHolding("510300.SH", "v12", 2000, 1000, "ETF"),
            OpeningHolding("510500.SH", "v12", 0, 0, "ETF"),
            OpeningHolding("159915.SZ", "UNASSIGNED", 300, 300, "ETF"),
        ),
        observed_at=time.time(),
    )
    ledger.view("v12")  # establish the existing optional fee/action tables
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                   ("prior", "ACCOUNT", "v12", 2000000, "prior funding", 1))
    db = sqlite3.connect(path)
    as_legacy_fixture(db)
    yield db
    db.close()


def snapshot(db):
    return {name: db.execute("SELECT * FROM " + name).fetchall()
            for name in ("control", "strategies", "instruments", "intents",
                         "children", "fills", "fee_accounting", "transfers",
                         "corporate_actions")}


def test_preserves_money_ownership_and_unassigned_note(old_db):
    before = snapshot(old_db)
    assert shared_schema.migrate_positions(old_db)
    assert old_db.execute("PRAGMA user_version").fetchone()[0] == 1
    assert old_db.execute(
        "SELECT strategy_id,cash_cents,asset_type FROM strategies"
    ).fetchall() == before["strategies"]
    assert old_db.execute(
        "SELECT strategy_id,security,quantity,cost_cents "
        "FROM strategy_positions ORDER BY security"
    ).fetchall() == [
        ("v12", "510300.SH", 2000, None),
        ("v12", "510500.SH", 0, None),
        ("policy", "600000.SH", 100, None),
    ]
    assert old_db.execute(
        "SELECT owner,unassigned_quantity FROM instruments WHERE security='159915.SZ'"
    ).fetchone() == ("UNASSIGNED", 300)
    assert not old_db.execute(
        "SELECT 1 FROM strategies WHERE position_mode!='exclusive'"
    ).fetchall()
    for name in ("control", "intents", "children", "fee_accounting",
                 "transfers", "corporate_actions"):
        assert old_db.execute("SELECT * FROM " + name).fetchall() == before[name]
    assert not old_db.execute("PRAGMA foreign_key_check").fetchall()
    assert shared_schema.migrate_positions(old_db) is False
    assert old_db.execute("SELECT COUNT(*) FROM strategy_positions").fetchone()[0] == 3


def test_ddl_failure_rolls_back_original_schema_and_data(old_db, monkeypatch):
    before = snapshot(old_db)

    def fail_after_rename(db):
        raise RuntimeError("simulated interruption after table rename")

    monkeypatch.setattr(shared_schema, "create_position_tables", fail_after_rename)
    with pytest.raises(RuntimeError, match="simulated interruption"):
        shared_schema.migrate_positions(old_db)
    assert snapshot(old_db) == before
    assert old_db.execute("PRAGMA user_version").fetchone()[0] == 0
    assert "position_mode" not in {
        row[1] for row in old_db.execute("PRAGMA table_info(strategies)")
    }


def test_real_ledger_fill_and_fee_history_survive(old_db):
    path = old_db.execute("PRAGMA database_list").fetchone()[2]
    shared_schema.migrate_positions(old_db)
    ledger = SharedAccountLedger(path, "test-account")
    ledger.set_trading(True)
    ledger.reserve(
        "v12", "migration-order", "510300.SH", "BUY", 100, 400, 500,
        intent_id="migration-intent", trade_day="20261116", broker_held=2000,
    )
    assert ledger.claim_dispatch("migration-intent")
    ledger.bind_child("migration-intent", "20261116", "SH", "123", 100)
    ledger.fill("20261116", "SH", "123", "fill-1", 100, 30000)
    ledger.observe_child("20261116", "SH", "123", 56, 100)
    ledger.mark_send_complete("migration-intent", full_child_set_verified=True)
    ledger.settle("migration-intent", 500)
    as_legacy_fixture(old_db)
    before = snapshot(old_db)
    shared_schema.migrate_positions(old_db)
    for name in ("intents", "children", "fee_accounting", "transfers"):
        assert old_db.execute("SELECT * FROM " + name).fetchall() == before[name]
    assert [row[:-1] for row in old_db.execute("SELECT * FROM fills")] == before["fills"]
    assert old_db.execute(
        "SELECT quantity,cost_cents FROM strategy_positions "
        "WHERE strategy_id='v12' AND security='510300.SH'"
    ).fetchone() == (2100, None)
    assert old_db.execute(
        "SELECT cash_cents FROM strategies WHERE strategy_id='v12'"
    ).fetchone()[0] == 1969500


def test_does_not_commit_callers_transaction(old_db):
    old_db.execute("UPDATE strategies SET cash_cents=cash_cents+1")
    with pytest.raises(ValueError, match="idle connection"):
        shared_schema.migrate_positions(old_db)
    assert old_db.in_transaction
    old_db.rollback()


def test_unknown_schema_version_is_left_untouched(old_db):
    old_db.execute("PRAGMA user_version=9")
    before = snapshot(old_db)
    with pytest.raises(ValueError, match="unsupported"):
        shared_schema.migrate_positions(old_db)
    assert snapshot(old_db) == before
    assert old_db.execute("PRAGMA user_version").fetchone()[0] == 9


def test_new_ledger_can_be_read_by_dashboard_before_any_write_call(tmp_path):
    from qmt_bridge.app.services import ops_view
    ledger=SharedAccountLedger(tmp_path/"new.sqlite3","test-account")
    ledger.initialize({"v12":1000000},2000000,(),observed_at=time.time())
    before=ledger.path.read_bytes()
    with ledger.read_only() as db:
        rows=ops_view.strategies(db,"20261116")
        assert rows[0]["strategy_id"]=="v12"
        assert rows[0]["dividend_receivable"]=="0"
    assert ledger.path.read_bytes()==before


def test_migration_completes_optional_accounting_tables(old_db):
    old_db.execute("DROP TABLE fee_accounting")
    old_db.execute("DROP TABLE corporate_actions")
    old_db.execute("DROP TABLE ca_meta")
    old_db.commit()
    assert shared_schema.migrate_positions(old_db)
    assert old_db.execute("SELECT COUNT(*) FROM fee_accounting").fetchone()[0]==0
    assert old_db.execute("SELECT COUNT(*) FROM corporate_actions").fetchone()[0]==0
    assert old_db.execute("SELECT value FROM ca_meta WHERE key='start_day'").fetchone()
