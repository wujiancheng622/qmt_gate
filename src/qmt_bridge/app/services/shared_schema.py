"""Explicit shared-position schema migration; never invoked on import or reads.

The caller owns the maintenance window and backup. This module performs no
broker access and does not open a database path itself.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from . import corporate_actions as ca

SCHEMA_VERSION = 1

INSTRUMENTS_SQL = """
CREATE TABLE instruments_new (
    security TEXT PRIMARY KEY,
    asset_type TEXT NOT NULL,
    position_mode TEXT NOT NULL DEFAULT 'exclusive'
        CHECK(position_mode IN ('exclusive','shared')),
    owner TEXT,
    sellable INTEGER NOT NULL DEFAULT 0,
    blocked INTEGER NOT NULL DEFAULT 0,
    unassigned_quantity INTEGER NOT NULL DEFAULT 0
)"""

POSITIONS_SQL = """
CREATE TABLE strategy_positions (
    strategy_id TEXT NOT NULL REFERENCES strategies(strategy_id),
    security TEXT NOT NULL REFERENCES instruments(security),
    quantity INTEGER NOT NULL CHECK(quantity >= 0),
    cost_cents INTEGER CHECK(cost_cents IS NULL OR cost_cents >= 0),
    PRIMARY KEY(strategy_id, security)
)"""

ALLOCATIONS_SQL = """
CREATE TABLE corporate_action_allocations (
    event_id TEXT NOT NULL REFERENCES corporate_actions(event_id),
    strategy_id TEXT NOT NULL REFERENCES strategies(strategy_id),
    entitled_qty INTEGER NOT NULL,
    cash_cents INTEGER NOT NULL,
    PRIMARY KEY(event_id, strategy_id)
)"""


def ensure_fee_schema(db: sqlite3.Connection) -> None:
    """Preserve the existing legacy-fee semantics; unknown paid fees stay unknown."""
    db.execute("""CREATE TABLE IF NOT EXISTS fee_accounting (
        intent_id TEXT PRIMARY KEY REFERENCES intents(intent_id),
        booked_cents INTEGER, final_cents INTEGER,
        source_id TEXT, source_key TEXT UNIQUE, receipt_json TEXT, booking_source TEXT
    )""")
    db.execute("""INSERT OR IGNORE INTO fee_accounting(intent_id,booked_cents,final_cents)
        SELECT intent_id,CASE WHEN state='DONE' AND filled>0 THEN NULL ELSE 0 END,
            CASE WHEN state='DONE' AND filled=0 THEN 0 ELSE NULL END FROM intents""")


def ensure_accounting_schema(db: sqlite3.Connection) -> None:
    ensure_fee_schema(db)
    db.execute(ca.SCHEMA)
    db.execute(ca.META)
    db.execute(ca.START, (datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d"),))


def create_position_tables(db: sqlite3.Connection) -> None:
    """Create the two new detail tables inside the caller's transaction."""
    db.execute(POSITIONS_SQL)
    db.execute("CREATE INDEX strategy_positions_security ON strategy_positions(security)")
    db.execute(ALLOCATIONS_SQL)


def migrate_positions(db: sqlite3.Connection) -> bool:
    """Atomically move version-0 quantities; retain all existing modes as exclusive.

    Returns False for an already migrated database. Requires an idle connection
    so a failure cannot accidentally commit or roll back the caller's work.
    """
    if db.in_transaction:
        raise ValueError("schema migration requires an idle connection")
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("BEGIN IMMEDIATE")
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == SCHEMA_VERSION:
            db.rollback()
            return False
        if version != 0:
            raise ValueError(f"unsupported shared-account schema version: {version}")
        rows = db.execute(
            "SELECT security,asset_type,owner,quantity,sellable,blocked FROM instruments"
        ).fetchall()
        db.execute(
            "ALTER TABLE strategies ADD COLUMN position_mode TEXT NOT NULL "
            "DEFAULT 'exclusive' CHECK(position_mode IN ('exclusive','shared'))"
        )
        db.execute("ALTER TABLE strategies ADD COLUMN shared_since_day TEXT")
        db.execute(INSTRUMENTS_SQL)
        db.executemany(
            "INSERT INTO instruments_new "
            "(security,asset_type,owner,sellable,blocked,unassigned_quantity) "
            "VALUES(?,?,?,?,?,?)",
            [(code, kind, owner, sellable, blocked, qty if owner == "UNASSIGNED" else 0)
             for code, kind, owner, qty, sellable, blocked in rows],
        )
        db.execute("DROP TABLE instruments")
        db.execute("ALTER TABLE instruments_new RENAME TO instruments")
        # These use the existing optional company-action schema, unchanged.
        ensure_accounting_schema(db)
        create_position_tables(db)
        db.executemany(
            "INSERT INTO strategy_positions(strategy_id,security,quantity,cost_cents) "
            "VALUES(?,?,?,NULL)",
            [(owner, code, qty) for code, _, owner, qty, _, _ in rows
             if owner != "UNASSIGNED"],
        )
        db.execute("ALTER TABLE fills ADD COLUMN cost_removed_cents INTEGER")
        db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        db.commit()
        return True
    except BaseException:
        db.rollback()
        raise
