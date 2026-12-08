"""Small, durable strategy-ownership ledger for one broker account.

This module deliberately has no QMT imports. It is a single-host SQLite
transaction boundary, not a broker simulator or an alternative order gateway.
Amounts are integer cents and quantities are whole broker units.

An unknown dispatched order remains reserved until authoritative reconciliation.
Callers must never treat an HTTP timeout, a cancel acknowledgement, or an
absent broker query row as proof that an order did not execute.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_HALF_UP
from pathlib import Path
import hashlib
import json
import math
import sqlite3
import time
import uuid
from typing import Iterator
from datetime import datetime
from zoneinfo import ZoneInfo

from . import corporate_actions as ca
from . import shared_schema
from .fees import is_bond, is_fund


OPERATOR = "operator"
SIM_REPLACEMENT_PREFIX = "sim-replace:"
SIM_CORRECTION_PREFIX = "sim-fix:"
"""Orders that belong to no strategy (user's decision, 2026-11-09): tests and hand-style trades sent through the
gateway. They use cash and holdings that belong to no strategy; see reserve() and release_operator()."""


class AccountBlocked(RuntimeError):
    """No trading authority can be inferred from the available facts."""


class AdmissionRejected(AccountBlocked):
    """A durable terminal decision proving this request was never dispatched."""

    def __init__(self, request_id: str, intent_id: str, reason: str):
        super().__init__(reason)
        self.request_id, self.intent_id = request_id, intent_id


def to_cents(value: object, *, round_up: bool = False) -> int:
    """Convert a nonnegative amount to exact cents (or a conservative ceiling)."""
    if isinstance(value, bool) or value is None:
        raise ValueError("amount must be an explicit nonnegative number")
    try:
        v = Decimal(str(value)) * 100
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("invalid monetary amount") from exc
    if not v.is_finite() or v < 0 or (not round_up and v != v.to_integral_value()):
        raise ValueError("amount must be finite and expressed in cents")
    return int(v.to_integral_value(rounding=ROUND_CEILING)) if round_up else int(v)


def amount(cents: int) -> str:
    """Render cents without passing account money through binary floats."""
    return str(Decimal(cents) / 100)


def broker_amount_cents(value: object) -> int:
    """Accept only sub-microcent binary-float tails in native DEAL amounts.

    Client allocations and request prices retain their exact conversion rule.
    A real fractional cent (e.g. 12.001 CNY) is never silently rounded here.
    """
    if type(value) is not float:
        return to_cents(value)
    raw = Decimal(str(value)) * 100
    if not raw.is_finite() or raw < 0:
        raise ValueError("invalid native broker amount")
    nearest = raw.to_integral_value(rounding=ROUND_HALF_UP)
    if abs(raw - nearest) > Decimal("0.000001"):
        raise ValueError("broker amount contains a material fractional cent")
    return int(nearest)


def rounded_broker_fee_cents(value: object) -> int:
    """Book aggregate native QMT fees to cents, never round every fill up.

    Sub-cent broker fee evidence is kept verbatim with each fill for auditing;
    the cash ledger itself intentionally uses cents. The rounding residual
    is therefore a known accounting precision limit, not a missing fee.
    """
    if isinstance(value, bool):
        raise ValueError("invalid broker fee")
    try:
        fee = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("invalid broker fee") from exc
    if not fee.is_finite() or fee < 0:
        raise ValueError("invalid broker fee")
    return int((fee * 100).to_integral_value(rounding=ROUND_HALF_UP))


def same_native_fee(prior: Decimal, incoming: Decimal, raw: object) -> bool:
    """Ignore only bounded binary-float representation tails, never fee revisions.

    Exact broker text/Decimal remains exact. Preserve the already stored raw
    fee instead of rewriting it or rounding every fill to cents.
    """
    if prior == incoming:
        return True
    if type(raw) is not float or not math.isfinite(raw):
        return False
    tolerance = Decimal(str(min(1e-12, 2 * math.ulp(raw))))
    return abs(prior - incoming) <= tolerance


@dataclass(frozen=True)
class OpeningHolding:
    security: str
    owner: str
    quantity: int
    sellable: int
    asset_type: str = "STOCK"


class SharedAccountLedger:
    """One physical account, many strategy cash/position sub-ledgers."""

    def __init__(self, path: str | Path, broker_account: str):
        if not broker_account:
            raise ValueError("broker identity is mandatory")
        self.path = Path(path)
        self.broker_account = broker_account

    @contextmanager
    def _transaction(self, *, initializing: bool = False, readonly: bool = False) -> Iterator[sqlite3.Connection]:
        # Only initialize() may create a database. Reads/updates must not turn
        # a typo, removed file or changed account configuration into an empty DB.
        try:
            db = sqlite3.connect(self.path.resolve().as_uri() + ("?mode=ro" if readonly else "?mode=rw"),
                                 uri=True, timeout=8, isolation_level=None)
        except sqlite3.OperationalError as exc:
            raise AccountBlocked("shared account ledger is unavailable") from exc
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=8000")
        try:
            db.execute("BEGIN" if readonly else "BEGIN IMMEDIATE")
            if not initializing and db.execute("PRAGMA user_version").fetchone()[0] != shared_schema.SCHEMA_VERSION:
                raise AccountBlocked("shared account schema requires explicit migration")
            if readonly:
                self._control(db)
            elif not initializing:
                self._control(db)
                self._ensure_fee_schema(db)
                db.execute(ca.SCHEMA)
                db.execute(ca.META)
                db.execute(ca.START, (datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d"),))
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def read_only(self):
        """Read one consistent snapshot without reserving the write lock or initializing schema."""
        return self._transaction(readonly=True)

    @staticmethod
    def _total_quantity(db: sqlite3.Connection, security: str) -> int:
        return db.execute("SELECT COALESCE(SUM(quantity),0) FROM strategy_positions WHERE security=?",
                          (security,)).fetchone()[0]

    @staticmethod
    def _instrument_rows(db: sqlite3.Connection) -> list[dict]:
        return [dict(r) for r in db.execute(
            "SELECT i.*,CASE WHEN i.owner='UNASSIGNED' THEN i.unassigned_quantity ELSE "
            "COALESCE((SELECT SUM(p.quantity) FROM strategy_positions p WHERE p.security=i.security),0) "
            "END AS quantity FROM instruments i ORDER BY i.security")]

    @staticmethod
    def _instrument(db: sqlite3.Connection, security: str) -> dict | None:
        row = db.execute("SELECT * FROM instruments WHERE security=?", (security,)).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["quantity"] = (row["unassigned_quantity"] if row["owner"] == "UNASSIGNED"
                              else SharedAccountLedger._total_quantity(db, security))
        return result

    @staticmethod
    def _position(db: sqlite3.Connection, strategy: str, security: str):
        return db.execute("SELECT * FROM strategy_positions WHERE strategy_id=? AND security=?",
                          (strategy, security)).fetchone()

    @staticmethod
    def _strategy_position_rows(db: sqlite3.Connection, strategy: str) -> list[dict]:
        return [dict(r) for r in db.execute(
            "SELECT p.*,i.asset_type,i.position_mode,i.sellable AS account_sellable,i.blocked,"
            "COALESCE((SELECT SUM(q.quantity) FROM strategy_positions q WHERE q.security=p.security),0) "
            "AS account_quantity FROM strategy_positions p JOIN instruments i ON i.security=p.security "
            "WHERE p.strategy_id=? ORDER BY p.security", (strategy,))]

    @staticmethod
    def _security_execution_pending(db: sqlite3.Connection, security: str) -> bool:
        return db.execute("SELECT 1 FROM intents WHERE security=? AND state NOT IN "
                          "('DONE','SELL_SETTLEMENT_PENDING') LIMIT 1", (security,)).fetchone() is not None

    @staticmethod
    def _put_exclusive(db, security, asset_type, owner, quantity, sellable):
        old = db.execute("SELECT position_mode FROM instruments WHERE security=?", (security,)).fetchone()
        if old and old["position_mode"] != "exclusive":
            raise AccountBlocked("POSITION_MODE_CONFLICT: shared security cannot be adopted or reassigned")
        if owner != "UNASSIGNED" and db.execute(
            "SELECT 1 FROM strategies WHERE strategy_id=? AND position_mode='shared'", (owner,),
        ).fetchone():
            raise AccountBlocked("POSITION_MODE_CONFLICT: shared strategy requires shared registration or migration")
        db.execute("INSERT INTO instruments(security,asset_type,owner,sellable,unassigned_quantity) "
                   "VALUES(?,?,?,?,?) ON CONFLICT(security) DO UPDATE SET owner=excluded.owner,"
                   "sellable=excluded.sellable,unassigned_quantity=excluded.unassigned_quantity",
                   (security, asset_type, owner, sellable, quantity if owner == "UNASSIGNED" else 0))
        db.execute("DELETE FROM strategy_positions WHERE security=? AND strategy_id!=? AND quantity=0",
                   (security, owner))
        if owner != "UNASSIGNED":
            db.execute("INSERT INTO strategy_positions(strategy_id,security,quantity,cost_cents) "
                       "VALUES(?,?,?,NULL) ON CONFLICT(strategy_id,security) "
                       "DO UPDATE SET quantity=excluded.quantity", (owner, security, quantity))

    @staticmethod
    def _exclusive_only(db, security):
        row = db.execute("SELECT position_mode FROM instruments WHERE security=?", (security,)).fetchone()
        if row and row["position_mode"] == "shared":
            raise AccountBlocked("shared security requires specific manual maintenance for this operation")

    @staticmethod
    def _adjust_exclusive(db, security, delta, owner=None):
        SharedAccountLedger._exclusive_only(db, security)
        row = db.execute("SELECT owner FROM instruments WHERE security=?", (security,)).fetchone()
        if row is None or row["owner"] in (None, "UNASSIGNED") or (owner is not None and row["owner"] != owner):
            raise AccountBlocked("exclusive holding ownership changed; manual reconciliation needed")
        changed = db.execute("UPDATE strategy_positions SET quantity=quantity+? "
                             "WHERE strategy_id=? AND security=?", (delta, row["owner"], security))
        if changed.rowcount != 1:
            raise AccountBlocked("exclusive position row is missing")

    @staticmethod
    def _strategy_corporate_rows(db, strategy):
        rows = [dict(r) for r in db.execute("SELECT * FROM corporate_actions WHERE owner=?", (strategy,))]
        for r in db.execute("SELECT e.*,a.entitled_qty AS allocated_qty,a.cash_cents AS allocated_cash "
                            "FROM corporate_actions e JOIN corporate_action_allocations a USING(event_id) "
                            "WHERE e.owner='__SHARED__' AND a.strategy_id=?", (strategy,)):
            row = dict(r)
            row.update(owner=strategy, entitled_qty=row.pop("allocated_qty"), cash_cents=row.pop("allocated_cash"))
            rows.append(row)
        return sorted(rows, key=lambda r: (r["ex_date"], r["security"]))

    def initialize(
        self, allocations: dict[str, int], broker_available_cents: int,
        holdings: tuple[OpeningHolding, ...], *,
        observed_at: float, trading_enabled: bool = False,
    ) -> None:
        """Explicit one-time migration; never overwrites an existing ledger.

        The operator has to reconcile these opening cash/holding facts first.
        This does not query or modify the broker or the Policy database.
        """
        if not allocations or not all(
            key and key not in ("UNASSIGNED", "__SHARED__") and type(value) is int and value >= 0
            for key, value in allocations.items()
        ):
            raise ValueError("invalid strategy allocation")
        if (type(broker_available_cents) is not int or broker_available_cents < 0
                or sum(allocations.values()) > broker_available_cents):
            raise AccountBlocked("opening strategy cash is not backed by broker cash")
        if not isinstance(observed_at, (int, float)) or not 0 < observed_at <= time.time() + 1:
            raise ValueError("valid observed_at required")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive creation is essential: a second initializer cannot truncate
        # or claim a half-initialized physical-account database.
        try:
            with self.path.open("xb"):
                pass
        except FileExistsError as exc:
            raise AccountBlocked("ledger already exists; never recreate or reset it") from exc
        try:
            with self._transaction(initializing=True) as db:
                db.executescript("""
                    BEGIN IMMEDIATE;
                    CREATE TABLE control (
                        id INTEGER PRIMARY KEY CHECK(id=1), account_id TEXT NOT NULL,
                        broker_available INTEGER NOT NULL, headroom INTEGER NOT NULL,
                        observed_at REAL NOT NULL, blocked INTEGER NOT NULL,
                        trading_enabled INTEGER NOT NULL
                    );
                    CREATE TABLE strategies (
                        strategy_id TEXT PRIMARY KEY, cash_cents INTEGER NOT NULL,
                        asset_type TEXT NOT NULL CHECK(asset_type IN ('STOCK','ETF')),
                        position_mode TEXT NOT NULL DEFAULT 'exclusive' CHECK(position_mode IN ('exclusive','shared')),
                        shared_since_day TEXT
                    );
                    CREATE TABLE intents (
                        intent_id TEXT PRIMARY KEY, strategy_id TEXT NOT NULL
                            REFERENCES strategies(strategy_id),
                        request_id TEXT NOT NULL, request_body TEXT NOT NULL,
                        security TEXT NOT NULL, side TEXT NOT NULL,
                        quantity INTEGER NOT NULL, price_cap_cents INTEGER NOT NULL,
                        fee_cap_cents INTEGER NOT NULL, remaining_reserve INTEGER NOT NULL,
                        filled INTEGER NOT NULL DEFAULT 0,
                        state TEXT NOT NULL, send_done INTEGER NOT NULL DEFAULT 0,
                        child_set_verified INTEGER NOT NULL DEFAULT 0,
                        day TEXT NOT NULL, created_at REAL NOT NULL,
                        provisional_ack TEXT,
                        order_remark TEXT NOT NULL DEFAULT '',
                        UNIQUE(strategy_id,request_id),
                        UNIQUE(day,order_remark)
                    );
                    CREATE TABLE children (
                        trade_day TEXT NOT NULL, exchange TEXT NOT NULL,
                        broker_order_id TEXT NOT NULL, intent_id TEXT NOT NULL
                            REFERENCES intents(intent_id),
                        quantity INTEGER NOT NULL, status INTEGER NOT NULL,
                        reported_filled INTEGER NOT NULL DEFAULT 0,
                        event_json TEXT,
                        PRIMARY KEY(trade_day,exchange,broker_order_id)
                    );
                    CREATE TABLE fills (
                        trade_day TEXT NOT NULL, exchange TEXT NOT NULL,
                        broker_order_id TEXT NOT NULL, broker_trade_id TEXT NOT NULL,
                        intent_id TEXT NOT NULL REFERENCES intents(intent_id),
                        quantity INTEGER NOT NULL, amount_cents INTEGER NOT NULL,
                        commission_raw TEXT,
                        event_json TEXT,
                        cost_removed_cents INTEGER,
                        PRIMARY KEY(trade_day,exchange,broker_order_id,broker_trade_id)
                    );
                    CREATE TABLE transfers (
                        transfer_id TEXT PRIMARY KEY, source TEXT NOT NULL,
                        destination TEXT NOT NULL, amount_cents INTEGER NOT NULL,
                        reason TEXT NOT NULL, created_at REAL NOT NULL
                    );
                """)
                db.execute(shared_schema.INSTRUMENTS_SQL.replace("instruments_new", "instruments"))
                shared_schema.ensure_accounting_schema(db)
                shared_schema.create_position_tables(db)
                db.execute(f"PRAGMA user_version={shared_schema.SCHEMA_VERSION}")
                db.execute("INSERT INTO control VALUES(1,?,?,?,?,?,?)", (
                    self.broker_account, broker_available_cents, broker_available_cents,
                    observed_at, 0, int(trading_enabled),
                ))
                for name, capital in allocations.items():
                    kind = "STOCK" if name == "policy" else "ETF"
                    db.execute("INSERT INTO strategies(strategy_id,cash_cents,asset_type) VALUES(?,?,?)", (name, capital, kind))
                seen = set()
                for h in holdings:
                    if (not h.security or h.security in seen or h.owner not in allocations
                            and h.owner != "UNASSIGNED"
                            or h.asset_type not in ("STOCK", "ETF")
                            or type(h.quantity) is not int or type(h.sellable) is not int
                            or not 0 <= h.sellable <= h.quantity):
                        raise ValueError("opening position requires explicit ownership and shares")
                    if h.owner != "UNASSIGNED":
                        kind = db.execute("SELECT asset_type FROM strategies WHERE strategy_id=?", (h.owner,)).fetchone()[0]
                        if not self._can_own(kind, h.asset_type):
                            raise AccountBlocked("opening holding asset kind conflicts with strategy")
                    seen.add(h.security)
                    self._put_exclusive(db, h.security, h.asset_type, h.owner, h.quantity, h.sellable)
        except BaseException:
            # A failed first migration must not leave a misleading empty DB.
            if self.path.exists():
                self.path.unlink()
            raise

    def _control(self, db: sqlite3.Connection) -> sqlite3.Row:
        row = db.execute("SELECT * FROM control WHERE id=1").fetchone()
        if row is None or row["account_id"] != self.broker_account:
            raise AccountBlocked("uninitialized or wrong physical account")
        return row

    @staticmethod
    def _ensure_fee_schema(db: sqlite3.Connection) -> None:
        # Missing historical DONE metadata is deliberately NOT inferred from
        # today's DEAL fields: those values may not be the fees already booked.
        shared_schema.ensure_fee_schema(db)

    @staticmethod
    def _has_table(db: sqlite3.Connection, name: str) -> bool:
        return db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone() is not None

    @staticmethod
    def _fee_accounting_source(db: sqlite3.Connection) -> str:
        if SharedAccountLedger._has_table(db, "fee_accounting"):
            return "fee_accounting"
        return (
            "(SELECT NULL AS intent_id, NULL AS booked_cents, NULL AS final_cents, "
            "NULL AS source_id, NULL AS source_key, NULL AS receipt_json, "
            "NULL AS booking_source WHERE 0)"
        )

    @staticmethod
    def _observation_token(db: sqlite3.Connection) -> tuple:
        """An optimistic read guard, not a broker timestamp or file signature.

        Broker reads happen outside SQLite transactions. Compare the local
        state before/after that read so a concurrently settled fill cannot make
        an old balance look fresh or an old position look like external damage.
        No schema change or extra worker is needed for the small local ledger.
        """
        fees = SharedAccountLedger._fee_accounting_source(db)
        actions = ("SELECT event_id,state,cash_state,shares_booked,updated_at FROM corporate_actions ORDER BY event_id"
                   if SharedAccountLedger._has_table(db, "corporate_actions") else "SELECT 1 WHERE 0")
        return tuple(tuple(tuple(row) for row in db.execute(query)) for query in (
            "SELECT * FROM control ORDER BY id",
            "SELECT strategy_id,cash_cents,asset_type,position_mode,shared_since_day FROM strategies ORDER BY strategy_id",
            "SELECT * FROM instruments ORDER BY security",
            "SELECT * FROM strategy_positions ORDER BY strategy_id,security",
            "SELECT intent_id,state,filled,remaining_reserve,send_done,child_set_verified "
            "FROM intents ORDER BY intent_id",
            "SELECT COUNT(*),COALESCE(MAX(rowid),0) FROM fills",
            actions,
            # Compare logical fees so a write transaction's legacy backfill
            # alone cannot invalidate a read-only observation.
            f"SELECT intent_id,booked_cents,final_cents,source_id,source_key,receipt_json,booking_source FROM {fees} "
            "UNION ALL SELECT i.intent_id,CASE WHEN i.state='DONE' AND i.filled>0 THEN NULL ELSE 0 END,"
            "CASE WHEN i.state='DONE' AND i.filled=0 THEN 0 ELSE NULL END,NULL,NULL,NULL,NULL FROM intents i "
            f"WHERE NOT EXISTS (SELECT 1 FROM {fees} f WHERE f.intent_id=i.intent_id) ORDER BY intent_id",
        ))

    def observation_token(self) -> tuple:
        with self.read_only() as db:
            return self._observation_token(db)

    @staticmethod
    def _same_submission(stored: str, submitted: str) -> bool:
        saved = json.loads(stored)
        return isinstance(saved, dict) and saved.get("submission") == submitted

    def find_request(self, strategy: str, request_id: str, submission: str) -> dict | None:
        """Look up the original request without asking a now-offline broker.

        Pre-review intents without exact submission data remain queryable and
        reconcilable, but cannot be silently reinterpreted as a new send.
        """
        with self.read_only() as db:
            row = db.execute("SELECT * FROM intents WHERE strategy_id=? AND request_id=?",
                             (strategy, request_id)).fetchone()
            if row is None:
                return None
            if not self._same_submission(row["request_body"], submission):
                raise AccountBlocked("idempotency identity differs or legacy request requires reconciliation")
            return {"intent_id": row["intent_id"], "request_id": row["request_id"], "state": row["state"],
                    "provisional_ack": row["provisional_ack"],
                    "local_rejection": json.loads(row["request_body"]).get("local_rejection")}

    def reject_unsubmitted(self, strategy: str, request_id: str, submission: str,
                           *, intent_id: str, security: str, side: str,
                           quantity: int, trade_day: str, remark: str, reason: str) -> dict:
        """Terminal local rejection, distinct from an unknown broker outcome.

        The same transaction fences a concurrently arriving duplicate. If a
        dispatcher has already claimed the request, do NOT assert rejection.
        No synthetic broker order, execution, tax or fill is generated here.
        """
        with self._transaction() as db:
            if strategy == OPERATOR:      # its first order may be the refused one
                self._operator_row(db)
            existing = db.execute("SELECT * FROM intents WHERE strategy_id=? AND request_id=?",
                                  (strategy, request_id)).fetchone()
            if existing:
                if not self._same_submission(existing["request_body"], submission):
                    raise AccountBlocked("cannot reject a different idempotent request")
                old_body = json.loads(existing["request_body"])
                if existing["state"] != "PREPARED":
                    return {"intent_id": existing["intent_id"], "request_id": request_id, "state": existing["state"],
                            "provisional_ack": existing["provisional_ack"],
                            "local_rejection": old_body.get("local_rejection")}
                intent_id = existing["intent_id"]
                if existing["side"] == "BUY":
                    db.execute("UPDATE control SET headroom=headroom+? WHERE id=1",
                               (existing["remaining_reserve"],))
                else:
                    db.execute("UPDATE instruments SET sellable=sellable+? WHERE security=?",
                               (existing["quantity"], existing["security"]))
                old_body["local_rejection"] = reason
                db.execute("UPDATE intents SET state='DONE',remaining_reserve=0,request_body=? WHERE intent_id=?",
                           (json.dumps(old_body), intent_id))
                db.execute('UPDATE fee_accounting SET booked_cents=0,final_cents=0 WHERE intent_id=?',
                           (intent_id,))
            else:
                body = json.dumps({"submission": submission, "local_rejection": reason})
                sql = """INSERT INTO intents(intent_id,strategy_id,request_id,request_body,
                    security,side,quantity,price_cap_cents,fee_cap_cents,remaining_reserve,state,day,
                    created_at,order_remark) VALUES(?,?,?,?,?,?,?,0,0,0,'DONE',?,?,?)"""
                args = (intent_id, strategy, request_id, body, security, side, quantity, trade_day, time.time())
                try:
                    with db:  # savepoint: a duplicate remark must not poison the transaction
                        db.execute(sql, args + (remark,))
                except sqlite3.IntegrityError:
                    # Same (day, remark) as an earlier order: keep the refusal on record under a derived remark.
                    db.execute(sql, args + (f"{remark}|rejected:{intent_id[:8]}",))
                db.execute('INSERT INTO fee_accounting(intent_id,booked_cents,final_cents) VALUES(?,0,0)',
                           (intent_id,))
            return {"intent_id": intent_id, "request_id": request_id, "state": "DONE", "provisional_ack": None,
                    "local_rejection": reason}

    @staticmethod
    def _intent(db: sqlite3.Connection, intent_id: str) -> sqlite3.Row:
        row = db.execute("SELECT * FROM intents WHERE intent_id=?", (intent_id,)).fetchone()
        if row is None:
            raise AccountBlocked("unknown order intent")
        return row

    @staticmethod
    def _unsettled_sale_proceeds(db: sqlite3.Connection, strategy: str) -> int:
        """Nonterminal sold value is equity, but not yet spendable buying power.

        A partially filled/cancel-pending/UNKNOWN SELL still needs brokerage
        finality. Terminal sales instead retain their separate fee budget.
        """
        return db.execute(
            "SELECT COALESCE(SUM(f.amount_cents),0) FROM fills f "
            "JOIN intents i ON i.intent_id=f.intent_id "
            "WHERE i.strategy_id=? AND i.side='SELL' AND i.state NOT IN ('DONE','SELL_SETTLEMENT_PENDING')",
            (strategy,),
        ).fetchone()[0]

    @staticmethod
    def _terminal_fee_reserve(db: sqlite3.Connection, strategy: str, side: str) -> int:
        """Terminal executions retain an unconfirmed fee budget.

        No fee is booked or declared final here. A missing/invalid budget or
        fees already above it retains all proceeds until reconciliation.
        This also works for existing terminal sales without a DB migration.
        """
        reserved = 0
        fees = SharedAccountLedger._fee_accounting_source(db)
        for intent in db.execute(
                "SELECT i.intent_id,i.fee_cap_cents,f.booked_cents FROM intents i "
                f"LEFT JOIN {fees} f ON f.intent_id=i.intent_id WHERE i.strategy_id=? "
                "AND i.side=? AND i.state IN ('DONE','SELL_SETTLEMENT_PENDING') "
                "AND i.filled>0 AND f.final_cents IS NULL", (strategy,side)):
            rows = db.execute("SELECT amount_cents,commission_raw FROM fills WHERE intent_id=?",
                              (intent['intent_id'],)).fetchall()
            gross = sum(row['amount_cents'] for row in rows)
            fee = sum((Decimal(row['commission_raw'] or '0') for row in rows), Decimal(0))
            cap = intent['fee_cap_cents']
            booked = intent['booked_cents'] or 0
            reserved += max(0, (max(gross, rounded_broker_fee_cents(fee), booked)
                         if cap <= 0 or rounded_broker_fee_cents(fee) > cap or booked > cap else cap) - booked)
        return reserved

    @staticmethod
    def _sale_fee_reserve(db: sqlite3.Connection, strategy: str) -> int:
        return SharedAccountLedger._terminal_fee_reserve(db,strategy,'SELL')

    @staticmethod
    def _buy_fee_reserve(db: sqlite3.Connection, strategy: str) -> int:
        return SharedAccountLedger._terminal_fee_reserve(db,strategy,'BUY')

    @staticmethod
    def _closed_buy_execution(db: sqlite3.Connection, intent: sqlite3.Row) -> bool:
        """Only a complete terminal BUY may stop blocking risk-reducing sales.

        Its cash/fee reservation is retained. No absence-of-order inference.
        """
        if intent['side'] != 'BUY' or not intent['send_done'] or not intent['child_set_verified']:
            return False
        children = db.execute('SELECT * FROM children WHERE intent_id=?', (intent['intent_id'],)).fetchall()
        if not children or sum(c['quantity'] for c in children) != intent['quantity']:
            return False
        total = 0
        for child in children:
            filled = db.execute('SELECT COALESCE(SUM(quantity),0) FROM fills WHERE intent_id=? '
                                'AND trade_day=? AND exchange=? AND broker_order_id=?',
                                (intent['intent_id'],child['trade_day'],child['exchange'],child['broker_order_id'])).fetchone()[0]
            if child['status'] not in (53,54,56,57) or filled != child['reported_filled']:
                return False
            total += filled
        return total == intent['filled']

    def set_trading(self, enabled: bool) -> None:
        """Explicit operator-controlled gate; never automatically enabled."""
        if type(enabled) is not bool:
            raise ValueError("boolean required")
        with self._transaction() as db:
            self._control(db)
            db.execute("UPDATE control SET trading_enabled=? WHERE id=1", (int(enabled),))

    def set_blocked(self, security: str | None = None) -> None:
        with self._transaction() as db:
            self._control(db)
            db.execute("UPDATE control SET blocked=1 WHERE id=1")
            if security:
                db.execute("UPDATE instruments SET blocked=1 WHERE security=?", (security,))

    @staticmethod
    def _can_own(strategy_kind: str, asset_type: str) -> bool:
        """A stock strategy may also hold ETFs (Policy does, user's decision 2026-11-02); an ETF strategy holds only ETFs."""
        return strategy_kind == asset_type or (strategy_kind == "STOCK" and asset_type == "ETF")

    @staticmethod
    def _asset_type(security: str) -> str | None:
        """STOCK or ETF of a Shanghai/Shenzhen code seen for the first time; None for anything else, which stays refused.

        Convertible bonds count as ETF: the ledger table only allows STOCK/ETF, and like an ETF a bond has three-decimal
        prices and no stamp tax, so a stock strategy (Policy) or an ETF strategy may own it."""
        code, _, market = security.partition(".")
        if market not in ("SH", "SZ"):
            return None
        if is_fund(code) or is_bond(security):
            return "ETF"
        return "STOCK" if code.startswith(("60", "68") if market == "SH" else ("00", "30")) else None

    def register_security(self, security: str, asset_type: str, owner: str) -> None:
        """Preassign an instrument. Not needed in daily use: a strategy's first buy claims it (reserve())."""
        if not security or asset_type not in ("STOCK", "ETF"):
            raise ValueError("verified security and asset class required")
        with self._transaction() as db:
            self._control(db)
            kind = db.execute("SELECT asset_type FROM strategies WHERE strategy_id=?", (owner,)).fetchone()
            if kind is None or not self._can_own(kind[0], asset_type):
                raise AccountBlocked("strategy cannot own this asset class")
            old = db.execute("SELECT owner,asset_type FROM instruments WHERE security=?", (security,)).fetchone()
            if old:
                if (old["owner"], old["asset_type"]) != (owner, asset_type):
                    raise AccountBlocked("security already reserved by another owner")
                return
            self._put_exclusive(db, security, asset_type, owner, 0, 0)

    def expire_past_day_order(
        self, intent_id: str, evidence: str, broker_positions: list[dict], today: str, *,
        broker_orders: list[dict] | None = None,
        broker_trades: list[dict] | None = None,
        expected_token: tuple | None = None,
        related_zero_fill_intent: str | None = None,
    ) -> dict:
        """Close an order of an earlier trading day that never reached a terminal status here.

        A-share orders live one day; the simulated counter no longer reports a previous day's orders, so such an
        intent can stay ACTIVE forever (e.g. 4482, placed after the close on 2026-10-15). Allowed only with zero
        fills, every child from before `today`, the broker's position equal to the ledger's for the security, and
        written evidence. Shared simulation recovery also requires current native orders, trades and
        sellable positions observed against the same ledger state. The audit records local expiration."""
        if not evidence or len(evidence.strip()) < 20 or len(today) != 8 or not today.isdigit():
            raise ValueError("written evidence and today's trade day required")
        actual: dict[str, int] = {}
        for row in broker_positions:
            actual[str(row["stock_code"])] = actual.get(str(row["stock_code"]), 0) + int(row["volume"])
        with self._transaction() as db:
            self._control(db)
            intent = self._intent(db, intent_id)
            security = intent["security"]
            instrument = self._instrument(db, security)
            intents = [intent]
            if related_zero_fill_intent is not None:
                related = self._intent(db, related_zero_fill_intent)
                def replaces(row, parent):
                    body = json.loads(row["request_body"])
                    return (isinstance(body, dict) and body.get("simulation_replaces") == parent["intent_id"]
                            and row["request_id"] == SIM_REPLACEMENT_PREFIX + parent["intent_id"])
                if (not instrument or instrument["position_mode"] != "shared" or instrument["asset_type"] not in ("ETF", "STOCK")
                        or any(intent[k] != related[k] for k in ("strategy_id", "security", "side", "day"))
                        or not (replaces(intent, related) or replaces(related, intent))):
                    raise AccountBlocked("only a verified shared replacement pair can expire together")
                intents.append(related)
            children = []
            for row in intents:
                if row["state"] == "DONE" or row["filled"]:
                    raise AccountBlocked("only an unfinished order without fills can expire")
                if db.execute("SELECT 1 FROM fills WHERE intent_id=?", (row["intent_id"],)).fetchone():
                    raise AccountBlocked("order has fills")
                own_children = db.execute("SELECT * FROM children WHERE intent_id=?", (row["intent_id"],)).fetchall()
                if not own_children or any(c["trade_day"] >= today or c["reported_filled"] for c in own_children):
                    raise AccountBlocked("only orders of an earlier trading day with nothing reported filled can expire")
                children.extend(own_children)
            held = self._total_quantity(db, intent["security"])
            if actual.get(intent["security"], 0) != held:
                raise AccountBlocked("broker position differs from the ledger; the order may have traded")
            if instrument and instrument["position_mode"] == "shared":
                if (not isinstance(broker_orders, list) or not isinstance(broker_trades, list)
                        or expected_token is None or expected_token != self._observation_token(db)):
                    raise AccountBlocked("shared expiration requires a fresh, consistent broker observation")
                selected = {row["intent_id"] for row in intents}
                unfinished = {row["intent_id"] for row in db.execute(
                    "SELECT intent_id FROM intents WHERE security=? AND state!='DONE'", (security,))}
                if (any(row["state"] not in ("ACTIVE", "CANCEL_PENDING") for row in intents)
                        or len({child["trade_day"] for child in children}) != 1
                        or any(child["status"] == 56 for child in children)
                        or instrument["blocked"] or unfinished != selected):
                    raise AccountBlocked("shared order identity or security state requires reconciliation")
                remarks = {row["order_remark"] for row in intents}
                if any(row.get("order_remark") in remarks or row.get("stock_code") == security
                       for row in broker_orders + broker_trades):
                    raise AccountBlocked("native order or trade still exists for the shared security")
                position = [row for row in broker_positions if row.get("stock_code") == security]
                if held or position:
                    if (len(position) != 1 or position[0].get("account_id") != self.broker_account
                            or type(position[0].get("volume")) is not int
                            or type(position[0].get("can_use_volume")) is not int
                            or position[0]["can_use_volume"] != held):
                        raise AccountBlocked("shared broker position is still frozen or unverified")
                if intent["side"] == "SELL" and instrument["sellable"] + sum(r["quantity"] for r in intents) > held:
                    raise AccountBlocked("shared expiration would over-release sellable shares")
            for row in intents:
                iid = row["intent_id"]
                db.execute("UPDATE children SET status=54 WHERE intent_id=? AND status NOT IN (53,54,56,57)", (iid,))
                db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                           ("expire:" + iid, row["strategy_id"], row["strategy_id"], 0, evidence.strip(), time.time()))
                self._settle_fee(db, iid, 0)
            result = {"intent_id": intent_id, "security": security,
                      "released_reserve_cents": sum(row["remaining_reserve"] for row in intents)}
            if related_zero_fill_intent is not None:
                result["related_intent_id"] = related_zero_fill_intent
            return result

    def reassign_security(self, security: str, owner: str, reason: str) -> bool:
        """Move an emptied security to another strategy of the same asset class (e.g. test leftovers to etf_r5).

        Only when the current owner holds none of it and nothing about it is in flight, so no shares or cash move.
        Audited in `transfers` with amount 0. Idempotent: already owned by `owner` returns False."""
        if not security or not owner or not reason:
            raise ValueError("security, new owner and reason required")
        with self._transaction() as db:
            self._control(db)
            row = self._instrument(db, security)
            if row is None:
                raise AccountBlocked("security not registered")
            if row["owner"] == owner:
                return False
            kind = db.execute("SELECT asset_type FROM strategies WHERE strategy_id=?", (owner,)).fetchone()
            if kind is None or not self._can_own(kind[0], row["asset_type"]):
                raise AccountBlocked("strategy cannot own this asset class")
            if row["quantity"] or row["sellable"] or row["blocked"]:
                raise AccountBlocked("only an empty, unblocked security can change owner")
            if db.execute("SELECT 1 FROM intents WHERE security=? AND state!='DONE'", (security,)).fetchone():
                raise AccountBlocked("security has orders in flight")
            if self._bonus_shares_due(db, security):
                raise AccountBlocked("bonus shares are still due to the current owner")
            self._put_exclusive(db, security, row["asset_type"], owner, 0, 0)
            db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                       ("reassign:%s:%s" % (security, time.time_ns()), row["owner"], owner, 0, reason, time.time()))
            return True

    def adopt_holding(self, security: str, owner: str, quantity: int, broker_held: int, broker_sellable: int,
                      reason: str) -> bool:
        """Hand shares the user bought by hand to a strategy, so it can manage them.

        No cash moves: the strategy did not pay for them, and it receives the proceeds when it sells. The whole broker
        holding moves at once: a stated quantity that differs is refused here instead of locking the ledger at the next
        reconcile. Audited with amount 0. Idempotent: already owned by `owner` at that quantity returns False."""
        if not security or not owner or not reason:
            raise ValueError("security, new owner and reason required")
        if quantity <= 0 or quantity != broker_held:
            raise AccountBlocked(f"stated {quantity} shares differ from the {broker_held} held at the broker")
        with self._transaction() as db:
            self._control(db)
            row = self._instrument(db, security)
            if row is not None and row["owner"] == owner and row["quantity"] == quantity:
                return False
            if row is not None and (row["owner"] != "UNASSIGNED" or row["blocked"]):
                raise AccountBlocked("only an unblocked unowned holding can be adopted")
            asset_type = row["asset_type"] if row is not None else self._asset_type(security)
            kind = db.execute("SELECT asset_type FROM strategies WHERE strategy_id=?", (owner,)).fetchone()
            if asset_type is None or kind is None or not self._can_own(kind[0], asset_type):
                raise AccountBlocked("strategy cannot own this asset class")
            if db.execute("SELECT 1 FROM intents WHERE security=? AND state!='DONE'", (security,)).fetchone():
                raise AccountBlocked("security has orders in flight")
            self._put_exclusive(db, security, asset_type, owner, quantity, broker_sellable)
            db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                       ("adopt:%s:%s" % (security, time.time_ns()), "UNASSIGNED", owner, 0, reason, time.time()))
            return True

    def _lend_unowned_holding(self, db: sqlite3.Connection, security: str, position: sqlite3.Row | None,
                              broker_held: int | None, broker_sellable: int | None) -> sqlite3.Row | None:
        """Lend a security that belongs to no strategy (absent or UNASSIGNED) to OPERATOR for one order.

        The whole broker holding moves with it, possibly none; release_operator() hands it back once the operator has
        nothing open. Returns the row now owned by OPERATOR, or None when it cannot be lent (a blocked holding, an
        order in flight, an unsupported code, no broker evidence): the caller refuses. The quantity recorded on an
        unowned row is only a note (reconcile and the ops pages go by the broker's), so the broker's quantity is lent."""
        if (type(broker_held) is not int or type(broker_sellable) is not int
                or not 0 <= broker_sellable <= broker_held):
            return None
        if position is None:
            asset_type = self._asset_type(security)
            if asset_type is None:
                return None
        else:
            if position["blocked"]:
                return None
            asset_type = position["asset_type"]
        if db.execute("SELECT 1 FROM intents WHERE security=? AND state!='DONE'", (security,)).fetchone():
            return None
        self._put_exclusive(db, security, asset_type, OPERATOR, broker_held, broker_sellable)
        return self._instrument(db, security)

    @staticmethod
    def _operator_row(db: sqlite3.Connection) -> None:
        """OPERATOR is an account with no cash of its own: created on first use, empty between orders."""
        db.execute("INSERT OR IGNORE INTO strategies(strategy_id,cash_cents,asset_type) VALUES(?,0,'STOCK')",
                   (OPERATOR,))

    def release_operator(self) -> int:
        """Hand back what the orders of no strategy (OPERATOR) borrowed, once none is open or awaiting its final fee.

        Its holdings go back to UNASSIGNED, and its cash (what is left of the advances, or sale proceeds) goes back to
        the cash that belongs to no strategy, audited as `op-ret:`. Idempotent. Returns the cents handed back."""
        with self._transaction() as db:
            self._control(db)
            if not db.execute("SELECT 1 FROM strategies WHERE strategy_id=?", (OPERATOR,)).fetchone():
                return 0
            if db.execute("SELECT 1 FROM intents i LEFT JOIN fee_accounting f ON f.intent_id=i.intent_id "
                          "WHERE i.strategy_id=? AND (i.state!='DONE' OR (i.filled>0 AND f.final_cents IS NULL))",
                          (OPERATOR,)).fetchone():
                return 0
            for row in self._strategy_position_rows(db, OPERATOR):
                db.execute("UPDATE instruments SET owner='UNASSIGNED',unassigned_quantity=? WHERE security=?",
                           (row["quantity"], row["security"]))
            db.execute("DELETE FROM strategy_positions WHERE strategy_id=?", (OPERATOR,))
            cash = db.execute("SELECT cash_cents FROM strategies WHERE strategy_id=?", (OPERATOR,)).fetchone()[0]
            if cash:
                db.execute("UPDATE strategies SET cash_cents=0 WHERE strategy_id=?", (OPERATOR,))
                db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                           ("op-ret:%s" % time.time_ns(), OPERATOR, "ACCOUNT", cash,
                            "策略外买卖了结，余款或回款归入不属于任何策略的现金", time.time()))
            return cash

    @staticmethod
    def _bonus_shares_due(db: sqlite3.Connection, security: str) -> bool:
        """A recorded bonus/transfer of shares has not arrived yet: they belong to the owner on the record date."""
        return any(Decimal(e["shares_expected"]) > 0 for e in db.execute(
            "SELECT shares_expected FROM corporate_actions WHERE security=? AND shares_booked IS NULL "
            "AND state IN ('OPEN','MANUAL')", (security,)))

    @staticmethod
    def _shared_stock_action_pending(db: sqlite3.Connection, security: str) -> bool:
        return db.execute(
            "SELECT 1 FROM corporate_actions WHERE security=? AND (state='MANUAL' OR "
            "(state='OPEN' AND shares_booked IS NULL AND CAST(shares_expected AS REAL)>0)) LIMIT 1", (security,),
        ).fetchone() is not None

    def _claim_on_first_buy(self, db: sqlite3.Connection, strategy: str, security: str,
                            position: sqlite3.Row | None, broker_held: int | None) -> sqlite3.Row | None:
        """The first buyer owns an empty security (user's decision, 2026-11-02); selling out releases it.

        Returns the instrument row, unchanged when something still holds the security: ledger shares, an unsettled
        order, bonus shares due, or shares at the broker the ledger does not know (bought by hand, not yet adopted)."""
        if broker_held != 0 or (position is not None and position["owner"] == strategy):
            return position
        if position is None:
            asset_type = self._asset_type(security)
            if asset_type is None:
                return None
            self._put_exclusive(db, security, asset_type, strategy, 0, 0)
        else:
            if (position["quantity"] or position["blocked"]
                    or db.execute("SELECT 1 FROM intents WHERE security=? AND state!='DONE'", (security,)).fetchone()
                    or self._bonus_shares_due(db, security)):
                return position
            self._put_exclusive(db, security, position["asset_type"], strategy, 0, 0)
        db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                   ("claim:%s:%s" % (security, time.time_ns()),
                    position["owner"] if position is not None else "UNASSIGNED", strategy, 0, "first buy", time.time()))
        return self._instrument(db, security)

    @staticmethod
    def _shared_maintenance_ready(db, security):
        inst = SharedAccountLedger._instrument(db, security)
        if inst and inst["blocked"]:
            raise AccountBlocked("security is blocked; reconcile before changing mode")
        if SharedAccountLedger._security_execution_pending(db, security):
            raise AccountBlocked("security has unfinished execution")
        if (SharedAccountLedger._bonus_shares_due(db, security)
                or db.execute("SELECT 1 FROM corporate_actions WHERE security=? AND state='MANUAL'",
                              (security,)).fetchone()):
            raise AccountBlocked("security has unresolved share entitlements")

    @staticmethod
    def _check_shared_stock_cutover(db, security, asset_type):
        if asset_type != "STOCK":
            return
        today = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
        if db.execute("SELECT 1 FROM fills f JOIN intents i USING(intent_id) WHERE i.security=? "
                      "AND f.trade_day=? AND f.cost_removed_cents IS NULL AND NOT EXISTS "
                      "(SELECT 1 FROM transfers t WHERE t.transfer_id='void-lost:'||i.intent_id)",
                      (security,today)).fetchone():
            raise AccountBlocked("stock already traded in exclusive mode today; enable shared mode on a later day")

    @staticmethod
    def _shared_code(security):
        asset_type = SharedAccountLedger._asset_type(security)
        if (asset_type is None or len(security) != 9 or not security[:6].isascii()
                or not security[:6].isdigit() or is_bond(security)):
            raise AccountBlocked("shared mode supports explicitly selected Shanghai/Shenzhen stocks and ETFs only")
        return asset_type

    @staticmethod
    def _register_shared_security(db, security, asset_type, broker_held, reason):
        inst = SharedAccountLedger._instrument(db, security)
        ledger_held = SharedAccountLedger._total_quantity(db, security)
        if inst and inst["position_mode"] == "shared":
            if inst["asset_type"] != asset_type or broker_held != ledger_held:
                raise AccountBlocked("existing shared security conflicts with broker or asset class; reconcile first")
            return False
        SharedAccountLedger._shared_maintenance_ready(db, security)
        SharedAccountLedger._check_shared_stock_cutover(db, security, asset_type)
        if broker_held or ledger_held or (inst and inst["unassigned_quantity"]):
            raise AccountBlocked("use enable_shared_strategy to preserve an existing holding")
        db.execute("DELETE FROM strategy_positions WHERE security=? AND quantity=0", (security,))
        db.execute("INSERT INTO instruments(security,asset_type,position_mode,owner) VALUES(?,?,'shared',NULL) "
                   "ON CONFLICT(security) DO UPDATE SET asset_type=excluded.asset_type,position_mode='shared',"
                   "owner=NULL,sellable=0,unassigned_quantity=0", (security,asset_type))
        db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                   ("share-register:"+security+":"+str(time.time_ns()),"UNASSIGNED","SHARED",0,reason,time.time()))
        return True

    def register_shared_security(self, security: str, broker_held: int, reason: str) -> bool:
        asset_type = self._shared_code(security)
        if not reason or type(broker_held) is not int or broker_held < 0:
            raise ValueError("broker quantity and registration reason required")
        with self._transaction() as db:
            return self._register_shared_security(db, security, asset_type, broker_held, reason)

    def _broker_position_rows(self, rows: list[dict]) -> dict[str, tuple[int, int]]:
        if not isinstance(rows, list):
            raise AccountBlocked("broker position query unavailable")
        actual = {}
        for row in rows:
            if not isinstance(row, dict) or str(row.get("account_id", "")) != self.broker_account:
                raise AccountBlocked("broker position account identity mismatch")
            code, qty, available = row.get("stock_code"), row.get("volume"), row.get("can_use_volume")
            if (not isinstance(code, str) or not code or code in actual or type(qty) is not int
                    or type(available) is not int or not 0 <= available <= qty):
                raise AccountBlocked("invalid broker position for shared maintenance")
            actual[code] = qty, available
        return actual

    @staticmethod
    def _check_shared_observation(db, actual, expected_token):
        if expected_token is not None and SharedAccountLedger._observation_token(db) != expected_token:
            raise AccountBlocked("local account changed during broker position observation; retry query")
        if not actual and db.execute("SELECT 1 FROM strategy_positions WHERE quantity>0 LIMIT 1").fetchone():
            raise AccountBlocked("broker reports no positions while the ledger holds shares; retry query")

    def register_shared_securities(self, codes: list[str], broker_positions: list[dict], reason: str,
                                   *, expected_token: tuple) -> dict[str, bool]:
        """Register the whole requested pool against one verified snapshot, or roll it all back."""
        if not codes or not reason or expected_token is None:
            raise ValueError("security codes, reason and broker observation token required")
        asset_types = {code:self._shared_code(code) for code in sorted(set(codes))}
        actual = self._broker_position_rows(broker_positions)
        with self._transaction() as db:
            self._check_shared_observation(db, actual, expected_token)
            return {code:self._register_shared_security(db, code, kind, actual.get(code,(0,0))[0], reason)
                    for code,kind in asset_types.items()}

    def shared_build_state(self, strategy: str, security: str, broker_positions: list[dict],
                           expected_token: tuple) -> dict:
        kind = self._shared_code(security)
        actual = self._broker_position_rows(broker_positions)
        with self.read_only() as db:
            self._check_shared_observation(db, actual, expected_token)
            acct = db.execute("SELECT asset_type,position_mode FROM strategies WHERE strategy_id=?",
                              (strategy,)).fetchone()
            inst = self._instrument(db, security)
            if (not acct or acct["position_mode"] != "shared" or self._retired(db, strategy)
                    or not self._can_own(acct["asset_type"], kind)
                    or not inst or inst["position_mode"] != "shared" or inst["asset_type"] != kind):
                raise AccountBlocked("security must be registered in the shared pool")
            if (self._control(db)["blocked"] or inst["blocked"]
                    or actual.get(security, (0, 0))[0] != inst["quantity"]):
                raise AccountBlocked("security holdings require reconciliation")
            if kind == "STOCK" and self._shared_stock_action_pending(db, security):
                raise AccountBlocked("shared stock corporate action requires reconciliation")
            owned = self._position(db, strategy, security)
            pending = db.execute("SELECT 1 FROM intents WHERE strategy_id=? AND security=? "
                                 "AND state NOT IN ('DONE','SELL_SETTLEMENT_PENDING')",
                                 (strategy, security)).fetchone() is not None
            return {"quantity": owned["quantity"] if owned else 0,
                    "cost_cents": owned["cost_cents"] if owned else 0, "pending": pending}

    def shared_build_seed(self, strategy: str, security: str, requested: dict, *,
                          receipt: dict | None = None, broker_positions: list[dict] | None = None,
                          expected_token=None) -> dict | None:
        """Preview or atomically assign a verified, unowned manual seed. No cash moves."""
        asset_type = self._shared_code(security)
        prefix = f"build-seed:{security}:"
        apply = receipt is not None
        with (self._transaction() if apply else self.read_only()) as db:
            seeds = db.execute("SELECT destination,reason,created_at FROM transfers WHERE transfer_id GLOB ?",
                               (prefix + "*",)).fetchall()
            for row in seeds:
                recorded = json.loads(row["reason"])
                if recorded["requested"] != requested:
                    continue
                prior = recorded["receipt"]
                owned = self._position(db, strategy, security)
                changed = db.execute(
                    "SELECT 1 FROM intents WHERE strategy_id=? AND security=? AND created_at>? "
                    "AND (filled>0 OR state NOT IN ('DONE','SELL_SETTLEMENT_PENDING'))",
                    (strategy, security, row["created_at"]),
                ).fetchone()
                if (row["destination"] != strategy or owned is None or changed
                        or owned["quantity"] != prior["quantity"] or owned["cost_cents"] != prior["cost_cents"]):
                    raise AccountBlocked("build seed receipt was already used")
                if apply and receipt["receipt_id"] != prior["receipt_id"]:
                    raise AccountBlocked("build seed receipt changed")
                return prior
            if broker_positions is None:
                return None
            actual = self._broker_position_rows(broker_positions)
            if expected_token is None:
                raise AccountBlocked("verified broker observation required")
            self._check_shared_observation(db, actual, expected_token)
            ctrl = self._control(db)
            acct = db.execute("SELECT position_mode,asset_type FROM strategies WHERE strategy_id=?",
                              (strategy,)).fetchone()
            if (ctrl["blocked"] or not acct or acct["position_mode"] != "shared"
                    or self._retired(db, strategy) or not self._can_own(acct["asset_type"], asset_type)):
                raise AccountBlocked("build seed requires an active, reconciled shared strategy")
            inst = self._instrument(db, security)
            if inst and (inst["asset_type"] != asset_type or inst["owner"] not in (None, "UNASSIGNED")
                         or inst["unassigned_quantity"] not in (0, requested["quantity"])):
                raise AccountBlocked("security already belongs to a strategy or has inconsistent ownership")
            if self._total_quantity(db, security) or actual.get(security, (0, 0))[0] != requested["quantity"]:
                raise AccountBlocked("entire broker holding must be unowned and match the confirmed quantity")
            self._shared_maintenance_ready(db, security)
            self._check_shared_stock_cutover(db, security, asset_type)
            if db.execute("SELECT 1 FROM intents WHERE security=? AND day>=? AND filled>0",
                          (security, requested["trade_day"])).fetchone():
                raise AccountBlocked("broker evidence overlaps an existing ledger trade")
            if not apply:
                return None
            receipt_id = receipt["receipt_id"]
            if db.execute("SELECT 1 FROM transfers WHERE transfer_id=?", (prefix + receipt_id,)).fetchone():
                raise AccountBlocked("broker evidence was already used")
            db.execute("INSERT INTO instruments(security,asset_type,position_mode,owner,sellable) "
                       "VALUES(?,?,'shared',NULL,?) ON CONFLICT(security) DO UPDATE SET "
                       "position_mode='shared',owner=NULL,sellable=excluded.sellable,unassigned_quantity=0",
                       (security, asset_type, actual[security][1]))
            db.execute("INSERT INTO strategy_positions(strategy_id,security,quantity,cost_cents) VALUES(?,?,?,?) "
                       "ON CONFLICT(strategy_id,security) DO UPDATE SET "
                       "quantity=excluded.quantity,cost_cents=excluded.cost_cents",
                       (strategy, security, receipt["quantity"], receipt["cost_cents"]))
            db.execute("DELETE FROM strategy_positions WHERE security=? AND quantity=0 AND strategy_id IN "
                       "(SELECT strategy_id FROM strategies WHERE position_mode='exclusive')", (security,))
            reason = {"requested": requested, "receipt": receipt,
                      "adopted_day": datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")}
            db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                       (prefix + receipt_id, "UNASSIGNED", strategy, 0, json.dumps(reason), time.time()))
            return receipt

    def enable_shared_strategy(self, strategy: str, codes: list[str], costs: dict,
                               broker_positions: list[dict], reason: str, *, expected_token=None) -> dict:
        if not strategy or not codes or not reason:
            raise ValueError("strategy, security codes and reason required")
        codes = set(codes)
        asset_types = {code:self._shared_code(code) for code in codes}
        actual = self._broker_position_rows(broker_positions)
        with self._transaction() as db:
            self._check_shared_observation(db, actual, expected_token)
            acct = db.execute("SELECT * FROM strategies WHERE strategy_id=?", (strategy,)).fetchone()
            if not acct or strategy == OPERATOR or self._retired(db,strategy):
                raise AccountBlocked("only an active stock or ETF strategy can enable shared mode")
            if any(not self._can_own(acct["asset_type"], kind) for kind in asset_types.values()):
                raise AccountBlocked("shared security does not match the strategy asset class")
            if acct["position_mode"] == "shared":
                for code,kind in asset_types.items():
                    inst = self._instrument(db,code)
                    if not inst or inst["position_mode"] != "shared":
                        raise AccountBlocked(f"strategy already uses shared mode; explicitly register {code}")
                    if inst["asset_type"] != kind or self._total_quantity(db,code) != actual.get(code,(0,0))[0]:
                        raise AccountBlocked(f"shared security {code} conflicts with broker or asset class; reconcile first")
                return {"strategy_id":strategy,"position_mode":"shared","changed":False}
            rows = self._strategy_position_rows(db,strategy)
            old_rows = {r["security"]:r for r in rows}
            affected = codes | set(old_rows)
            for code in affected:
                self._shared_maintenance_ready(db,code)
            for row in rows:
                if row["quantity"] and row["security"] not in codes:
                    raise AccountBlocked("shared registration must include every held security")
            baseline = {}
            for code in sorted(codes):
                inst = self._instrument(db,code)
                if not inst or inst["position_mode"] == "exclusive":
                    self._check_shared_stock_cutover(db, code, asset_types[code])
                qty = old_rows.get(code,{}).get("quantity",0)
                total = self._total_quantity(db,code)
                if inst and inst["unassigned_quantity"]:
                    raise AccountBlocked("previously unassigned broker shares require reconciliation")
                if inst and inst["position_mode"] == "exclusive" and inst["owner"] not in (strategy,"UNASSIGNED") and total:
                    raise AccountBlocked("POSITION_MODE_CONFLICT: another exclusive strategy owns this security")
                if total != actual.get(code,(0,0))[0] or (inst and inst["position_mode"] == "exclusive" and total != qty):
                    raise AccountBlocked("broker/strategy shares differ or unowned shares are present")
                item = costs.get(code,{})
                if qty and (item.get("quantity") != qty or type(item.get("cost_cents")) is not int
                            or item["cost_cents"] < 0 or not item.get("source")):
                    raise AccountBlocked("verified cost and matching quantity required for every shared holding")
                baseline[code] = {"quantity":qty,"cost_cents":item["cost_cents"] if qty else 0,
                                  "source":item.get("source","empty holding")}
            for code,row in old_rows.items():
                if code in codes:
                    continue
                db.execute("DELETE FROM strategy_positions WHERE strategy_id=? AND security=? AND quantity=0",
                           (strategy,code))
                db.execute("UPDATE instruments SET owner='UNASSIGNED',sellable=0,unassigned_quantity=? "
                           "WHERE security=? AND position_mode='exclusive' AND owner=?",
                           (actual.get(code,(0,0))[0],code,strategy))
            for code,item in baseline.items():
                db.execute("INSERT INTO instruments(security,asset_type,position_mode,owner,sellable) "
                           "VALUES(?,?,'shared',NULL,?) ON CONFLICT(security) DO UPDATE SET "
                           "asset_type=excluded.asset_type,position_mode='shared',owner=NULL,"
                           "sellable=excluded.sellable,unassigned_quantity=0",
                           (code,asset_types[code],actual.get(code,(0,0))[1]))
                # Preserve other shared owners; old exclusive zero rows have no economic holding.
                db.execute("DELETE FROM strategy_positions WHERE security=? AND strategy_id!=? AND quantity=0 "
                           "AND strategy_id IN (SELECT strategy_id FROM strategies WHERE position_mode='exclusive')",
                           (code,strategy))
                db.execute("INSERT INTO strategy_positions VALUES(?,?,?,?) ON CONFLICT(strategy_id,security) "
                           "DO UPDATE SET cost_cents=excluded.cost_cents",
                           (strategy,code,item["quantity"],item["cost_cents"]))
            today = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
            db.execute("UPDATE strategies SET position_mode='shared',shared_since_day=? WHERE strategy_id=?",
                       (today,strategy))
            db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                       ("share-enable:"+strategy,strategy,strategy,0,
                        json.dumps({"reason":reason,"day":today,"positions":baseline},ensure_ascii=False),time.time()))
            return {"strategy_id":strategy,"position_mode":"shared","changed":True,"positions":baseline}

    def _simulation_replacement_remaining(self, db, parent_id, strategy, security, side, trade_day):
        parent = self._intent(db, parent_id)
        if (parent["strategy_id"] != strategy or parent["security"] != security
                or parent["side"] != side or parent["day"] != trade_day
                or parent["state"] != "CANCEL_PENDING"
                or parent["request_id"].startswith(SIM_REPLACEMENT_PREFIX)
                or not parent["send_done"] or not parent["child_set_verified"]):
            raise AccountBlocked("a same-day, verified pending cancellation is required")
        children = db.execute("SELECT * FROM children WHERE intent_id=?", (parent_id,)).fetchall()
        if (len(children) != 1 or children[0]["status"] not in (50, 51, 52, 55)
                or children[0]["quantity"] != parent["quantity"]
                or children[0]["reported_filled"] != parent["filled"]):
            raise AccountBlocked("original broker order or fill count no longer supports replacement")
        return parent["quantity"] - parent["filled"]

    def reserve(
        self, strategy: str, request_id: str, security: str, side: str,
        quantity: int, price_cap_cents: int, fee_cap_cents: int,
        *, intent_id: str, trade_day: str, freshness_seconds: float = 30,
        order_remark: str = "",
        submission: str | None = None,
        broker_held: int | None = None,
        broker_sellable: int | None = None,
        simulation_replaces: str | None = None,
    ) -> str:
        """Atomic admission and reservation; repeated request never resubmits.

        `broker_held` is the broker's quantity of this security; without it a buy cannot claim an empty security.
        OPERATOR orders (no strategy) also need `broker_sellable`: they trade only securities that belong to no
        strategy, borrowed for the order, and buy only with cash that belongs to no strategy."""
        if (not strategy or not request_id or not intent_id or not security
                or side not in ("BUY", "SELL") or len(trade_day) != 8
                or not trade_day.isdigit()
                or any(type(v) is not int for v in (quantity,price_cap_cents,fee_cap_cents))
                or quantity <= 0 or price_cap_cents <= 0 or fee_cap_cents < 0):
            raise ValueError("complete positive order and unique request identity required")
        if len(order_remark) > 128 or "\x00" in order_remark:
            raise ValueError("invalid broker remark")
        # A broker remark is a tracing hint, never the identity used for cash.
        # A replay may carry a new locally generated intent UUID, but it must
        # not turn the same stable client request into different economics.
        # The semantic identity is (strategy, request_id), not the UUID.
        key = hashlib.sha256(f"{strategy}:{request_id}".encode("utf-8")).hexdigest()[:24]
        remark = order_remark or f"SA:{key}"
        funding = [security, side, quantity, price_cap_cents, fee_cap_cents, trade_day, remark]
        body = json.dumps({"funding": funding, "submission": submission}) if submission is not None else json.dumps(funding)
        if simulation_replaces is not None:
            if request_id != SIM_REPLACEMENT_PREFIX + simulation_replaces or submission is None:
                raise ValueError("replacement request ID must identify the original intent")
            body = json.dumps({"funding": funding, "submission": submission,
                               "simulation_replaces": simulation_replaces})
        with self._transaction() as db:
            existing = db.execute("SELECT intent_id,request_body FROM intents WHERE strategy_id=? AND request_id=?",
                                  (strategy, request_id)).fetchone()
            if existing:
                matches = (self._same_submission(existing["request_body"], submission)
                           if submission is not None else existing["request_body"] == body)
                if not matches:
                    raise AccountBlocked("idempotency key reused with different order")
                return existing["intent_id"]
            ctrl = self._control(db)
            if (not ctrl["trading_enabled"] or ctrl["blocked"]
                    or time.time() - ctrl["observed_at"] > freshness_seconds):
                raise AccountBlocked("account not ready for new orders")
            operator = strategy == OPERATOR
            if operator:
                self._operator_row(db)
            acct = db.execute("SELECT * FROM strategies WHERE strategy_id=?", (strategy,)).fetchone()
            if self._retired(db, strategy):
                raise AccountBlocked("strategy retired")
            position = self._instrument(db, security)
            shared = bool(acct and acct["position_mode"] == "shared")
            original_remaining = 0
            if simulation_replaces is not None:
                if not shared or not position or position["asset_type"] not in ("ETF", "STOCK"):
                    raise AccountBlocked("simulation replacement requires a shared ETF or stock")
                original_remaining = self._simulation_replacement_remaining(
                    db, simulation_replaces, strategy, security, side, trade_day)
                if quantity > original_remaining:
                    raise AccountBlocked("replacement exceeds the unfilled original quantity")
                details = json.loads(body)
                details["original_filled_at_replacement"] = (
                    self._intent(db, simulation_replaces)["quantity"] - original_remaining
                )
                body = json.dumps(details)
            if position and acct and position["position_mode"] != acct["position_mode"]:
                raise AccountBlocked("POSITION_MODE_CONFLICT: strategy and security modes differ")
            if shared:
                if position is None:
                    raise AccountBlocked("SHARED_SECURITY_NOT_REGISTERED: register the security before submitting")
                if simulation_replaces is None and self._security_execution_pending(db,security):
                    raise AccountBlocked("SHARED_SYMBOL_BUSY: security has unfinished execution; not sent")
                if position["asset_type"] == "STOCK" and self._shared_stock_action_pending(db, security):
                    raise AccountBlocked("shared stock corporate action requires reconciliation before trading")
                owned = self._position(db,strategy,security)
                if owned is None and side == "BUY":
                    db.execute("INSERT INTO strategy_positions VALUES(?,?,0,0)", (strategy,security))
                    owned = self._position(db,strategy,security)
                if owned is None:
                    raise AccountBlocked("strategy owned shares insufficient")
                if owned["cost_cents"] is None:
                    raise AccountBlocked("shared position cost is not initialized")
                position = {**position,"quantity":owned["quantity"]}
            elif operator and (position is None or position["owner"] == "UNASSIGNED"):
                position = self._lend_unowned_holding(db, security, position, broker_held, broker_sellable)
            elif side == "BUY":
                position = self._claim_on_first_buy(db, strategy, security, position, broker_held)
            if (not acct or not position or (not shared and position["owner"] != strategy)
                    or not (operator or self._can_own(acct["asset_type"], position["asset_type"]))
                    or position["blocked"]):
                raise AccountBlocked("instrument is unowned or belongs to another strategy")
            # Different strategies and securities may trade concurrently while
            # each intent's own cash/shares remain reserved. UNKNOWN is not a
            # license to re-send the same security under another request ID.
            pending_orders = db.execute("SELECT * FROM intents WHERE security=? AND state!='DONE' "
                                        "AND state!='SELL_SETTLEMENT_PENDING'", (security,)).fetchall()
            if any(row["intent_id"] != simulation_replaces
                   and not (simulation_replaces is None and side == 'SELL' and row['strategy_id'] == strategy
                            and self._closed_buy_execution(db, row)) for row in pending_orders):
                raise AccountBlocked("another unsettled intent owns this security")
            reserve = 0
            if side == "BUY":
                reserve = quantity * price_cap_cents + fee_cap_cents
                pending = db.execute("SELECT COALESCE(SUM(remaining_reserve),0) FROM intents WHERE strategy_id=?",
                                     (strategy,)).fetchone()[0]
                uncleared_sales = self._unsettled_sale_proceeds(db, strategy)
                sale_fees = self._sale_fee_reserve(db, strategy)
                buy_fees = self._buy_fee_reserve(db, strategy)
                # A buy the counter never acknowledged (not sent yet, or its send failed or timed out) froze no cash
                # but may still execute: the broker cash just observed still includes its money.
                unacked = db.execute(
                    "SELECT COALESCE(SUM(remaining_reserve),0) FROM intents WHERE side='BUY' AND (state IN "
                    "('PREPARED','DISPATCHING') OR (state='UNKNOWN' AND provisional_ack IS NULL))").fetchone()[0]
                need = (reserve + pending + uncleared_sales + sale_fees + buy_fees - acct["cash_cents"]) if operator else 0
                if need > 0:
                    # Advance only cash that belongs to no strategy: broker cash less every strategy's accounting cash
                    # (the operator's own covers its other open orders). release_operator() returns what is left.
                    free = (ctrl["broker_available"] - unacked
                            - db.execute("SELECT COALESCE(SUM(cash_cents),0) FROM strategies").fetchone()[0])
                    if need > free:
                        raise AccountBlocked("cash that belongs to no strategy is insufficient")
                    db.execute("UPDATE strategies SET cash_cents=cash_cents+? WHERE strategy_id=?", (need, OPERATOR))
                    db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                               ("op-fund:" + intent_id, "ACCOUNT", OPERATOR, need,
                                f"{security} 策略外买入，从不属于任何策略的现金预支", time.time()))
                    acct = db.execute("SELECT * FROM strategies WHERE strategy_id=?", (strategy,)).fetchone()
                if reserve > min(acct["cash_cents"] - pending - uncleared_sales - sale_fees - buy_fees,
                                 ctrl["headroom"], ctrl["broker_available"] - unacked):
                    raise AccountBlocked("strategy or global broker cash insufficient")
                db.execute("UPDATE control SET headroom=headroom-? WHERE id=1", (reserve,))
            else:
                if quantity + original_remaining > position["quantity"]:
                    raise AccountBlocked("strategy owned shares insufficient" if shared else "strategy sellable shares insufficient")
                if quantity > position["sellable"]:
                    raise AccountBlocked("SHARED_SELLABLE_INSUFFICIENT: shared sellable allowance insufficient"
                                         if shared else "strategy sellable shares insufficient")
                db.execute("UPDATE instruments SET sellable=sellable-? WHERE security=?", (quantity, security))
            if db.execute("SELECT 1 FROM intents WHERE day=? AND order_remark=?", (trade_day, remark)).fetchone():
                raise AccountBlocked("order_remark already used today; each order needs a unique remark")
            db.execute("""INSERT INTO intents(intent_id,strategy_id,request_id,request_body,security,side,
                quantity,price_cap_cents,fee_cap_cents,remaining_reserve,state,day,created_at,order_remark)
                VALUES(?,?,?,?,?,?,?,?,?,?, 'PREPARED', ?,?,?)""",
                       (intent_id, strategy, request_id, body, security, side, quantity,
                        price_cap_cents, fee_cap_cents, reserve, trade_day, time.time(), remark))
            db.execute("INSERT INTO fee_accounting(intent_id,booked_cents) VALUES(?,0)", (intent_id,))
        return intent_id

    def claim_dispatch(self, intent_id: str, *, quote_snapshot: dict | None = None) -> bool:
        """Durably mark the one and only send attempt before calling a broker."""
        with self._transaction() as db:
            ctrl = self._control(db)
            intent = self._intent(db, intent_id)
            if intent["state"] != "PREPARED":
                return False
            security = db.execute("SELECT owner,blocked,position_mode,asset_type FROM instruments WHERE security=?",
                                  (intent["security"],)).fetchone()
            if (not ctrl["trading_enabled"] or ctrl["blocked"]
                    or time.time() - ctrl["observed_at"] > 30
                    or not security or security["blocked"]
                    or (security["position_mode"] == "exclusive" and security["owner"] != intent["strategy_id"])
                    or (security["position_mode"] == "shared" and not db.execute(
                        "SELECT 1 FROM strategies WHERE strategy_id=? AND position_mode='shared'",
                        (intent["strategy_id"],)).fetchone())):
                raise AccountBlocked("account or instrument no longer permits dispatch")
            if (security["position_mode"] == "shared" and security["asset_type"] == "STOCK"
                    and self._shared_stock_action_pending(db, intent["security"])):
                raise AccountBlocked("shared stock corporate action requires reconciliation before trading")
            if intent['side'] == 'BUY':
                cash = db.execute('SELECT cash_cents FROM strategies WHERE strategy_id=?',
                                  (intent['strategy_id'],)).fetchone()[0]
                held = db.execute('SELECT COALESCE(SUM(remaining_reserve),0) FROM intents WHERE strategy_id=?',
                                  (intent['strategy_id'],)).fetchone()[0]
                if cash < held + self._unsettled_sale_proceeds(db, intent['strategy_id']) + self._sale_fee_reserve(db, intent['strategy_id']) + self._buy_fee_reserve(db, intent['strategy_id']):
                    raise AccountBlocked('strategy cash no longer backs prepared orders and fee budgets')
            body = intent["request_body"]
            request = json.loads(body)
            duplicate_of = request.get("simulation_replaces") if isinstance(request, dict) else None
            if duplicate_of is not None:
                remaining = self._simulation_replacement_remaining(
                    db, duplicate_of, intent["strategy_id"], intent["security"], intent["side"], intent["day"])
                if intent["quantity"] > remaining:
                    raise AccountBlocked("original order changed before replacement dispatch")
            if quote_snapshot is not None:
                request["pretrade_quote"] = {**quote_snapshot, "dispatch_time": time.time()}
                body = json.dumps(request, allow_nan=False)
            return db.execute("UPDATE intents SET state='DISPATCHING',request_body=? "
                              "WHERE intent_id=? AND state='PREPARED'", (body, intent_id)).rowcount == 1

    def mark_unknown(self, intent_id: str) -> None:
        with self._transaction() as db:
            row = self._intent(db, intent_id)
            if row["state"] not in ("DISPATCHING", "UNKNOWN"):
                raise AccountBlocked("not a sent/unknown order")
            db.execute("UPDATE intents SET state='UNKNOWN' WHERE intent_id=?", (intent_id,))

    def resolve_unsent(self, intent_id: str, evidence: str) -> dict:
        """Operator close-out of an UNKNOWN order that provably never reached the broker.

        Only for state UNKNOWN with no broker child, no fill and no provisional
        ack. The caller must have checked the broker side and states that proof
        in `evidence`; it is stored with the intent. Releases exactly what
        `reject_unsubmitted` releases, so the strategy sees an ordinary refusal.
        """
        if type(evidence) is not str or len(evidence.strip()) < 20:
            raise ValueError("written evidence required to close an unknown order")
        with self._transaction() as db:
            row = self._intent(db, intent_id)
            if row["state"] != "UNKNOWN" or row["filled"] or row["provisional_ack"]:
                raise AccountBlocked("only an unfilled, unacknowledged UNKNOWN order can be closed this way")
            if db.execute("SELECT 1 FROM children WHERE intent_id=?", (intent_id,)).fetchone() or                db.execute("SELECT 1 FROM fills WHERE intent_id=?", (intent_id,)).fetchone():
                raise AccountBlocked("order has broker children or fills; reconcile instead")
            if row["side"] == "BUY":
                db.execute("UPDATE control SET headroom=headroom+? WHERE id=1", (row["remaining_reserve"],))
            else:
                db.execute("UPDATE instruments SET sellable=sellable+? WHERE security=?", (row["quantity"], row["security"]))
            body = json.loads(row["request_body"])
            body["local_rejection"] = "operator closed unsent order: " + evidence.strip()
            db.execute("UPDATE intents SET state='DONE',remaining_reserve=0,request_body=? WHERE intent_id=?",
                       (json.dumps(body), intent_id))
            db.execute("UPDATE fee_accounting SET booked_cents=0,final_cents=0 WHERE intent_id=?", (intent_id,))
        return {"intent_id": intent_id, "state": "DONE", "released_cents": row["remaining_reserve"]}

    def cancel_requested(self, strategy: str, intent_id: str, *, allow_timeout_replacement=False) -> list[tuple[str, str, str]]:
        """One durable cancellation attempt owned by the requesting strategy.

        It is not a settlement; no cash or sellable shares are released here.
        A retry must follow an authoritative query, not blindly repeat DELETE.
        """
        with self._transaction() as db:
            intent = self._intent(db, intent_id)
            if intent["strategy_id"] != strategy:
                raise AccountBlocked("order does not belong to requesting strategy")
            if intent["state"] not in ("ACTIVE", "UNKNOWN"):
                raise AccountBlocked("order cannot be canceled without a verified working identity")
            children = db.execute(
                "SELECT trade_day,exchange,broker_order_id,status FROM children WHERE intent_id=?",
                (intent_id,),
            ).fetchall()
            if not children or not intent["child_set_verified"]:
                raise AccountBlocked("unknown broker child order set; cancel requires reconciliation")
            working = [tuple(row[k] for k in ("trade_day", "exchange", "broker_order_id"))
                       for row in children if row["status"] not in (53, 54, 56, 57)]
            if not working:
                raise AccountBlocked("no confirmed working child order to cancel")
            body = json.loads(intent["request_body"])
            if isinstance(body, dict):
                body["cancel_requested_at"] = time.time()
                body["allow_timeout_replacement"] = allow_timeout_replacement
                db.execute("UPDATE intents SET state='CANCEL_PENDING',request_body=? WHERE intent_id=?",
                           (json.dumps(body), intent_id))
            else:
                db.execute("UPDATE intents SET state='CANCEL_PENDING' WHERE intent_id=?", (intent_id,))
            return working

    def save_provisional_ack(self, intent_id: str, broker_response_id: str) -> None:
        """Save a transport acknowledgement, not an authoritative broker fill."""
        if not broker_response_id:
            raise ValueError("nonempty transport identity required")
        with self._transaction() as db:
            row = self._intent(db, intent_id)
            if row["state"] not in ("DISPATCHING", "UNKNOWN"):
                raise AccountBlocked("ack for an unsent or resolved order")
            if row["provisional_ack"] and row["provisional_ack"] != broker_response_id:
                raise AccountBlocked("one intent cannot have two unrelated acknowledgements")
            db.execute("UPDATE intents SET provisional_ack=?,state='UNKNOWN' WHERE intent_id=?",
                       (broker_response_id, intent_id))

    def record_cancel_rejection(self, strategy: str, intent_id: str) -> None:
        """A returned rejection is retryable only via a new verified query.

        Transport exceptions do NOT call this method: that first cancel may
        still be running. Neither path releases money or stock here.
        """
        with self._transaction() as db:
            intent = self._intent(db, intent_id)
            if intent["strategy_id"] != strategy:
                raise AccountBlocked("another strategy owns this cancellation")
            db.execute("UPDATE intents SET state='ACTIVE' WHERE intent_id=? AND state='CANCEL_PENDING'",
                       (intent_id,))

    def record_cancel_not_dispatched(self, strategy: str, intent_id: str,
                                    trade_day: str,
                                    children: list[tuple[str, str, str]]) -> bool:
        """Unlock only this verified local no-dispatch attempt; release nothing.

        A concurrent terminal observation must not be reverted. This operation
        is only for the coordinator's synchronous typed preflight exception,
        never a general recovery command for historical uncertain attempts.
        """
        with self._transaction() as db:
            intent = self._intent(db, intent_id)
            if intent["strategy_id"] != strategy or intent["day"] != trade_day:
                raise AccountBlocked("local cancellation proof owner/day mismatch")
            supplied = list(children)
            if (not supplied or any(type(child) is not tuple or len(child) != 3
                                    or any(type(part) is not str or not part for part in child)
                                    or child[0] != trade_day for child in supplied)
                    or len(set(supplied)) != len(supplied)):
                raise AccountBlocked("complete unique local cancellation child proof required")
            rows = db.execute("SELECT trade_day,exchange,broker_order_id,status FROM children "
                              "WHERE intent_id=?", (intent_id,)).fetchall()
            known = {tuple(row[k] for k in ("trade_day", "exchange", "broker_order_id"))
                     for row in rows}
            if not set(supplied).issubset(known):
                raise AccountBlocked("local cancellation proof child identity mismatch")
            if intent["state"] != "CANCEL_PENDING":
                return False
            working = {tuple(row[k] for k in ("trade_day", "exchange", "broker_order_id"))
                       for row in rows if row["status"] not in (53, 54, 56, 57)}
            if set(supplied) != working:
                # Changed observations cannot authorize an earlier attempt's rollback.
                return False
            changed = db.execute("UPDATE intents SET state='ACTIVE' WHERE intent_id=? "
                                 "AND state='CANCEL_PENDING'", (intent_id,)).rowcount
            return changed == 1

    def bind_child(self, intent_id: str, trade_day: str, exchange: str, broker_id: str, quantity: int) -> None:
        """Broker-issued child identity; a split may produce several children."""
        if not exchange or not broker_id or type(quantity) is not int or quantity <= 0:
            raise ValueError("complete broker child identity required")
        with self._transaction() as db:
            intent = self._intent(db, intent_id)
            if intent["state"] not in ("DISPATCHING", "UNKNOWN", "ACTIVE", "CANCEL_PENDING", "SELL_SETTLEMENT_PENDING") or trade_day != intent["day"]:
                raise AccountBlocked("child does not belong to dispatched day/intent")
            prev = db.execute("SELECT intent_id,quantity FROM children WHERE trade_day=? AND exchange=? AND broker_order_id=?",
                              (trade_day, exchange, broker_id)).fetchone()
            if prev:
                if (prev["intent_id"], prev["quantity"]) != (intent_id, quantity):
                    raise AccountBlocked("broker order mapped inconsistently")
                return
            total = db.execute("SELECT COALESCE(SUM(quantity),0) FROM children WHERE intent_id=?", (intent_id,)).fetchone()[0]
            if total + quantity > intent["quantity"]:
                raise AccountBlocked("broker child total exceeds intended volume")
            db.execute("INSERT INTO children (trade_day,exchange,broker_order_id,intent_id,quantity,status,reported_filled) VALUES(?,?,?,?,?,50,0)",
                       (trade_day, exchange, broker_id, intent_id, quantity))
            if intent["state"] not in ("CANCEL_PENDING", "SELL_SETTLEMENT_PENDING"):
                db.execute("UPDATE intents SET state='ACTIVE' WHERE intent_id=?", (intent_id,))

    def mark_send_complete(self, intent_id: str, *, full_child_set_verified: bool) -> None:
        """Only after independent broker-query evidence of every child order."""
        with self._transaction() as db:
            row = self._intent(db, intent_id)
            if row["state"] not in ("ACTIVE", "UNKNOWN", "CANCEL_PENDING", "SELL_SETTLEMENT_PENDING"):
                raise AccountBlocked("no broker children confirmed")
            db.execute("UPDATE intents SET send_done=1,child_set_verified=? WHERE intent_id=?",
                       (int(bool(full_child_set_verified)), intent_id))

    def observe_child(self, trade_day: str, exchange: str, broker_id: str, status: int, traded: int,
                      *, event: dict | None = None) -> None:
        if type(status) is not int or status not in range(48,58) or type(traded) is not int or traded < 0:
            raise ValueError("invalid broker status/filled")
        with self._transaction() as db:
            row = db.execute("SELECT * FROM children WHERE trade_day=? AND exchange=? AND broker_order_id=?",
                             (trade_day, exchange, broker_id)).fetchone()
            if not row or not row["reported_filled"] <= traded <= row["quantity"]:
                raise AccountBlocked("unknown order or reported fill regression")
            if row["status"] in (53,54,56,57) and status != row["status"]:
                raise AccountBlocked("terminal broker status regressed")
            if status == 56 and traded != row["quantity"]:
                raise AccountBlocked("filled status contradicts filled volume")
            material = None
            if event is not None:
                intent = self._intent(db, row["intent_id"])
                material = self._event_identity(intent, event, trade=False)
                if (material["order_id"] != broker_id or event.get("order_volume") != row["quantity"]
                        or event.get("order_status") != status or event.get("traded_volume") != traded):
                    raise AccountBlocked("order replay material contradicts child observation")
                material.update(order_volume=row["quantity"], order_status=status, traded_volume=traded)
                material = json.dumps(material, allow_nan=False, sort_keys=True)
            db.execute("UPDATE children SET status=?,reported_filled=?,event_json=COALESCE(?,event_json) WHERE trade_day=? AND exchange=? AND broker_order_id=?",
                       (status,traded,material,trade_day,exchange,broker_id))

    def fill(self, trade_day: str, exchange: str, broker_id: str, fill_id: str,
             quantity: int, gross_cents: int, commission_raw: object | None = None) -> bool:
        """Deduplicate actual trade economics; never trust a push as a new owner."""
        with self._transaction() as db:
            return self._apply_fill(db, trade_day, exchange, broker_id, fill_id,
                                    quantity, gross_cents, commission_raw)

    def _apply_fill(self, db: sqlite3.Connection, trade_day: str, exchange: str,
                    broker_id: str, fill_id: str, quantity: int, gross_cents: int,
                    commission_raw: object | None, event: dict | None = None) -> bool:
        """Apply one economic fact inside the caller's existing transaction."""
        if not fill_id or any(type(v) is not int or v <= 0 for v in (quantity,gross_cents)):
            raise ValueError("explicit positive trade quantity/amount required")
        native_commission = commission_raw
        if commission_raw is not None:
            # No per-fill rounding: some native QMT DELs carry 5-6 decimals.
            rounded_broker_fee_cents(commission_raw)
            commission_raw = format(Decimal(str(commission_raw)).normalize(), "f")
        child = db.execute("SELECT * FROM children WHERE trade_day=? AND exchange=? AND broker_order_id=?",
                           (trade_day, exchange, broker_id)).fetchone()
        if not child:
            raise AccountBlocked("unattributed broker fill requires quarantine")
        intent = self._intent(db, child["intent_id"])
        if intent["side"] == "BUY" and gross_cents > quantity * intent["price_cap_cents"]:
            raise AccountBlocked("fill price exceeded reserved buy price cap")
        old = db.execute("SELECT quantity,amount_cents,commission_raw,event_json FROM fills WHERE trade_day=? AND exchange=? AND broker_order_id=? AND broker_trade_id=?",
                         (trade_day,exchange,broker_id,fill_id)).fetchone()
        if old:
            if (old["quantity"], old["amount_cents"]) != (quantity,gross_cents):
                raise AccountBlocked("duplicate fill changed economic facts")
            prior = Decimal(old["commission_raw"]) if old["commission_raw"] is not None else Decimal(0)
            incoming = Decimal(commission_raw) if commission_raw is not None else Decimal(0)
            if prior > 0 and incoming > 0 and prior != incoming:
                if not same_native_fee(prior, incoming, native_commission):
                    raise AccountBlocked("confirmed broker fill commission has changed")
                incoming, commission_raw = prior, old['commission_raw']
            if prior <= 0 and incoming > 0:
                if intent["state"] == "DONE":
                    raise AccountBlocked("settled fill commission cannot be changed")
                db.execute("UPDATE fills SET commission_raw=? WHERE trade_day=? AND exchange=? AND broker_order_id=? AND broker_trade_id=?",
                           (commission_raw,trade_day,exchange,broker_id,fill_id))
            if event is not None:
                if old["event_json"]:
                    previous = json.loads(old["event_json"])
                    for field in ("traded_price", "traded_time"):
                        if Decimal(str(previous[field])) != Decimal(str(event[field])):
                            raise AccountBlocked("duplicate fill changed price or execution time")
                event["commission"] = commission_raw if incoming > prior else old["commission_raw"]
                db.execute("UPDATE fills SET event_json=? WHERE trade_day=? AND exchange=? AND broker_order_id=? AND broker_trade_id=?",
                           (json.dumps(event, allow_nan=False, sort_keys=True),trade_day,exchange,broker_id,fill_id))
            return False
        total = db.execute("SELECT COALESCE(SUM(quantity),0) FROM fills WHERE trade_day=? AND exchange=? AND broker_order_id=?",
                           (trade_day,exchange,broker_id)).fetchone()[0]
        if total + quantity > child["quantity"] or intent["state"] in ("DONE", "SELL_SETTLEMENT_PENDING"):
            raise AccountBlocked("overfill or late inconsistent fill")
        material = json.dumps(event, allow_nan=False, sort_keys=True) if event is not None else None
        db.execute("INSERT INTO fills (trade_day,exchange,broker_order_id,broker_trade_id,intent_id,quantity,amount_cents,commission_raw,event_json) VALUES(?,?,?,?,?,?,?,?,?)",
                   (trade_day,exchange,broker_id,fill_id,intent["intent_id"],quantity,gross_cents,commission_raw,material))
        sign = -1 if intent["side"] == "BUY" else 1
        db.execute("UPDATE strategies SET cash_cents=cash_cents+? WHERE strategy_id=?",
                   (sign*gross_cents, intent["strategy_id"]))
        position = self._position(db, intent["strategy_id"], intent["security"])
        if position is None or (sign == 1 and quantity > position["quantity"]):
            raise AccountBlocked("fill exceeds strategy owned shares")
        instrument = self._instrument(db, intent["security"])
        cost, removed = position["cost_cents"], None
        if instrument["position_mode"] == "shared":
            if cost is None:
                raise AccountBlocked("shared position cost is not initialized")
            if sign == -1:
                cost += gross_cents
                removed = 0
            else:
                removed = (cost if quantity == position["quantity"] else
                           int((Decimal(cost) * quantity / position["quantity"]).to_integral_value(rounding=ROUND_HALF_UP)))
                cost -= removed
        db.execute("UPDATE strategy_positions SET quantity=quantity+?,cost_cents=? "
                   "WHERE strategy_id=? AND security=?", (-sign*quantity, cost, intent["strategy_id"], intent["security"]))
        db.execute("UPDATE fills SET cost_removed_cents=? WHERE trade_day=? AND exchange=? "
                   "AND broker_order_id=? AND broker_trade_id=?", (removed,trade_day,exchange,broker_id,fill_id))
        db.execute("UPDATE intents SET filled=filled+?,remaining_reserve=remaining_reserve-? WHERE intent_id=?",
                   (quantity,gross_cents if sign == -1 else 0,intent["intent_id"]))
        return True

    def upgrade_event_schema(self) -> list[str]:
        """Explicit additive upgrade; never changes economic facts or creates a DB."""
        with self._transaction() as db:
            for table in ("fills", "children"):
                if "event_json" not in {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN event_json TEXT")
            return [row[0] for row in db.execute(
                "SELECT intent_id FROM fills WHERE event_json IS NULL UNION "
                "SELECT intent_id FROM children WHERE event_json IS NULL ORDER BY intent_id")]

    def needs_event_backfill(self, intent_id: str) -> bool:
        with self.read_only() as db:
            self._intent(db, intent_id)
            return bool(db.execute(
                "SELECT 1 FROM fills WHERE intent_id=? AND event_json IS NULL UNION ALL "
                "SELECT 1 FROM children WHERE intent_id=? AND event_json IS NULL LIMIT 1",
                (intent_id,intent_id)).fetchone())

    def fill_gross_cents(self, intent_id: str) -> int:
        with self.read_only() as db:
            return db.execute("SELECT COALESCE(SUM(amount_cents),0) FROM fills WHERE intent_id=?", (intent_id,)).fetchone()[0]

    def fill_fee_summary(self, intent_id: str) -> tuple[Decimal, bool]:
        """Use durable deduplicated fees rather than a possibly incomplete fresh list."""
        with self.read_only() as db:
            self._intent(db, intent_id)
            values = [Decimal(row[0] or "0") for row in db.execute(
                "SELECT commission_raw FROM fills WHERE intent_id=?",(intent_id,))]
            return sum(values, Decimal(0)), all(value > 0 for value in values)

    def _event_identity(self, intent: sqlite3.Row, row: dict, *, trade: bool) -> dict:
        """Normalize only broker fields needed by the existing consumer."""
        side = row.get("side") or {23:"BUY",24:"SELL"}.get(row.get("order_type"))
        if (row.get("stock_code") != intent["security"] or side != intent["side"]
                or row.get("order_remark") != intent["order_remark"]
                or row.get("account_id", self.broker_account) != self.broker_account
                or row.get("order_type", 23 if side == "BUY" else 24) != (23 if side == "BUY" else 24)):
            raise AccountBlocked("broker replay identity contradicts durable intent")
        field = "traded_time" if trade else "order_time"
        try:
            if isinstance(row.get(field), bool):
                raise ValueError("boolean timestamp")
            stamp = float(row[field])
            if not 946684800 <= stamp < 4102444800:
                raise ValueError("not a Unix timestamp")
            day = datetime.fromtimestamp(stamp, ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise AccountBlocked("broker replay has no trusted execution time") from exc
        if day != intent["day"]:
            raise AccountBlocked("broker replay belongs to another trading day")
        broker_id = str(row.get("order_id") or "")
        if not broker_id:
            raise AccountBlocked("broker replay has no order identity")
        return {"account_id":self.broker_account, "intent_id":intent["intent_id"],
                "stock_code":intent["security"], "order_id":broker_id,
                "order_remark":intent["order_remark"], "side":side,
                "order_type":23 if side == "BUY" else 24,
                "offset_flag":48 if side == "BUY" else 49,
                field:stamp, "traded_date" if trade else "order_date":day}

    def record_broker_fills(self, intent_id: str, rows: list[dict]) -> dict[str, int]:
        """Validate a whole observation then atomically book facts and replay material."""
        with self._transaction() as db:
            intent = self._intent(db, intent_id)
            normalized = {}
            for row in rows:
                event = self._event_identity(intent, row, trade=True)
                fill_id = str(row.get("traded_id") or "")
                quantity, gross, price = self._trade_economics(row)
                if not fill_id:
                    raise AccountBlocked("broker fill identity is invalid")
                fee = row.get("commission")
                if fee is not None:
                    try:
                        rounded_broker_fee_cents(fee)
                    except (ValueError, TypeError, InvalidOperation) as exc:
                        raise AccountBlocked("broker commission is invalid") from exc
                event.update(traded_id=fill_id, traded_volume=quantity, traded_price=str(price),
                             traded_amount=amount(gross), commission=fee)
                key = (event["order_id"],fill_id)
                previous = normalized.get(key)
                if previous:
                    for field in ("traded_volume","traded_amount","traded_price","traded_time"):
                        if Decimal(str(previous[field])) != Decimal(str(event[field])):
                            raise AccountBlocked("conflicting duplicate broker fill identity")
                    old_fee = Decimal(str(previous["commission"] or "0"))
                    new_fee = Decimal(str(fee or "0"))
                    if old_fee > 0 and new_fee > 0 and old_fee != new_fee:
                        if not same_native_fee(old_fee, new_fee, event['commission']):
                            raise AccountBlocked("conflicting duplicate broker commission")
                        continue
                    if old_fee >= new_fee:
                        continue
                normalized[key] = event
            fresh = {}
            for (broker_id, fill_id), event in normalized.items():
                child = db.execute("SELECT intent_id FROM children WHERE trade_day=? AND exchange=? AND broker_order_id=?",
                                   (intent["day"],intent["security"].split(".")[-1],broker_id)).fetchone()
                if not child or child["intent_id"] != intent_id:
                    raise AccountBlocked("broker fill does not belong to this intent")
                self._apply_fill(db, intent["day"],intent["security"].split(".")[-1],broker_id,fill_id,
                                 event["traded_volume"],to_cents(event["traded_amount"]),event["commission"],event)
                fresh[broker_id] = fresh.get(broker_id,0) + event["traded_volume"]
            return fresh

    @staticmethod
    def _trade_economics(row: dict) -> tuple[int, int, Decimal]:
        """Use the same economic contract at admission and durable replay."""
        quantity = row.get("traded_volume")
        try:
            if type(quantity) is not int or quantity <= 0 or isinstance(row.get("traded_price"), bool):
                raise ValueError("invalid quantity or price")
            gross = broker_amount_cents(row.get("traded_amount"))
            price = Decimal(str(row.get("traded_price")))
            if gross <= 0 or not price.is_finite() or price <= 0 or abs(price * quantity * 100 - gross) > 1:
                raise ValueError("amount contradicts quantity times execution price")
        except (ValueError, TypeError, InvalidOperation) as exc:
            raise AccountBlocked("broker fill economics invalid: " + str(exc)) from exc
        return quantity, gross, price

    def _read_replay_material(self, intent: sqlite3.Row, material: str, *, trade: bool) -> dict:
        """Reject corruption instead of trusting identities inside a JSON cache."""
        try:
            event = json.loads(material)
            if not isinstance(event, dict):
                raise ValueError("replay is not an object")
            identity = self._event_identity(intent, event, trade=trade)
            if any(event.get(key) != value for key, value in identity.items()):
                raise AccountBlocked("stored replay identity contradicts durable intent")
            if trade:
                self._trade_economics(event)
            return event
        except (ValueError, TypeError, KeyError) as exc:
            raise AccountBlocked("stored replay material is unavailable or invalid") from exc

    def accepted_events(self, strategy: str, day: str) -> dict[str, list[dict]]:
        """Read one consistent view; no broker observations or economic writes."""
        with self.read_only() as db:
            if not db.execute("SELECT 1 FROM strategies WHERE strategy_id=?",(strategy,)).fetchone():
                raise AccountBlocked("unknown strategy")
            result = {"orders":[], "trades":[]}
            for intent in db.execute("SELECT * FROM intents WHERE strategy_id=? ORDER BY created_at,intent_id",(strategy,)):
                body = json.loads(intent["request_body"])
                body = body if isinstance(body, dict) else {}
                if body.get("local_rejection") and intent["state"] == "DONE":
                    submission = json.loads(body["submission"])
                    result.setdefault("local_rejections",[]).append({
                        "intent_id":intent["intent_id"],"request_id":intent["request_id"],
                        "security":intent["security"],"side":intent["side"],"quantity":intent["quantity"],
                        "price":submission[3],"reason":body["local_rejection"],"submission_outcome":"NOT_SUBMITTED"})
                if intent["day"] != day or intent["state"] == "PREPARED" or body.get("local_rejection"):
                    continue
                for child in db.execute("SELECT * FROM children WHERE intent_id=? ORDER BY broker_order_id",(intent["intent_id"],)):
                    rows = db.execute("SELECT * FROM fills WHERE trade_day=? AND exchange=? AND broker_order_id=? ORDER BY broker_trade_id",
                                      (child["trade_day"],child["exchange"],child["broker_order_id"])).fetchall()
                    replay_count = 0
                    for fill in rows:
                        if not fill["event_json"]:
                            continue
                        event = self._read_replay_material(intent, fill["event_json"], trade=True)
                        if (event.get("intent_id") != intent["intent_id"] or event.get("order_id") != child["broker_order_id"]
                                or event.get("traded_id") != fill["broker_trade_id"]
                                or event.get("traded_volume") != fill["quantity"]
                                or to_cents(event.get("traded_amount")) != fill["amount_cents"]):
                            raise AccountBlocked("stored fill replay material is inconsistent")
                        # Keep native numeric wire types; the durable amounts remain exact cents.
                        event["traded_price"] = float(event["traded_price"])
                        event["traded_amount"] = fill["amount_cents"] / 100
                        event["commission"] = (float(fill["commission_raw"])
                                               if fill["commission_raw"] is not None else None)
                        result["trades"].append(event)
                        replay_count += fill["quantity"]
                    if child["event_json"]:
                        event = self._read_replay_material(intent, child["event_json"], trade=False)
                        locally_expired = (
                            child["status"] == 54 and child["reported_filled"] == 0
                            and event.get("order_status") in (48, 49, 50, 51, 52, 55)
                            and db.execute("SELECT 1 FROM transfers WHERE transfer_id=?",
                                           ("expire:" + intent["intent_id"],)).fetchone() is not None
                        )
                        if (event.get("intent_id") != intent["intent_id"] or event.get("order_id") != child["broker_order_id"]
                                or (event.get("order_status") != child["status"] and not locally_expired)
                                or event.get("order_volume") != child["quantity"]
                                or event.get("traded_volume") != child["reported_filled"]):
                            raise AccountBlocked("stored order replay material is inconsistent")
                        if locally_expired:
                            event["locally_expired"] = True
                        if child["status"] not in (53,54,56,57) or (
                                intent["child_set_verified"] and replay_count == child["reported_filled"]
                                and replay_count == sum(row["quantity"] for row in rows)):
                            result["orders"].append(event)
            return result

    def close_sell_execution(self, intent_id: str) -> bool:
        """Confirmed terminal execution frees unsold stock, not unsettled cash."""
        with self._transaction() as db:
            intent = self._intent(db, intent_id)
            if intent["side"] != "SELL":
                raise AccountBlocked("not a sell execution")
            if intent["state"] in ("DONE", "SELL_SETTLEMENT_PENDING"):
                return False
            children = db.execute("SELECT * FROM children WHERE intent_id=?", (intent_id,)).fetchall()
            if not children or not intent["send_done"] or not intent["child_set_verified"]:
                raise AccountBlocked("sell child set not proven complete")
            for child in children:
                executed = db.execute(
                    "SELECT COALESCE(SUM(quantity),0) FROM fills WHERE trade_day=? AND exchange=? AND broker_order_id=?",
                    (child["trade_day"], child["exchange"], child["broker_order_id"]),
                ).fetchone()[0]
                if child["status"] not in (53, 54, 56, 57) or executed != child["reported_filled"]:
                    raise AccountBlocked("sell terminal/fill evidence incomplete")
            db.execute("UPDATE instruments SET sellable=sellable+? WHERE security=?",
                       (intent["quantity"] - intent["filled"], intent["security"]))
            db.execute("UPDATE intents SET state='SELL_SETTLEMENT_PENDING' WHERE intent_id=?", (intent_id,))
            # The proceeds become spendable in this transaction, so the dividend tax this sale owes is booked here
            # too: an order admitted between two transactions could otherwise spend it (cross review N1). The
            # proceeds less the fee budget and that tax also return to the account-wide headroom, which otherwise
            # only a completely idle account rebuilds.
            tax = self._book_dividend_tax(db, intent, crediting_sale=True)
            gross = db.execute("SELECT COALESCE(SUM(amount_cents),0) FROM fills WHERE intent_id=?",
                               (intent_id,)).fetchone()[0]
            db.execute("UPDATE control SET headroom=MAX(0,headroom+?) WHERE id=1",
                       (max(0, gross - intent["fee_cap_cents"]) - tax,))
            return True

    def settle(self, intent_id: str, fee_cents: int) -> bool:
        """Trusted in-process seam; callers must possess complete fee evidence.

        Strategy HTTP routes never expose this operation. Native DEAL fees
        use close_native_execution instead and cannot finalize accounting.
        """
        if type(fee_cents) is not int or fee_cents < 0:
            raise ValueError("explicit verified fee required")
        with self._transaction() as db:
            return self._settle_fee(db, intent_id, fee_cents)

    @staticmethod
    def _terminal_children(db: sqlite3.Connection, intent: sqlite3.Row) -> list[sqlite3.Row]:
        children = db.execute('SELECT * FROM children WHERE intent_id=?', (intent['intent_id'],)).fetchall()
        if (not children or not intent['send_done'] or not intent['child_set_verified']
                or sum(c['quantity'] for c in children) != intent['quantity']):
            raise AccountBlocked('broker child set not independently proven complete')
        total = 0
        for child in children:
            executed = db.execute('SELECT COALESCE(SUM(quantity),0) FROM fills WHERE intent_id=? '
                                  'AND trade_day=? AND exchange=? AND broker_order_id=?',
                                  (intent['intent_id'],child['trade_day'],child['exchange'],child['broker_order_id'])).fetchone()[0]
            if child['status'] not in (53,54,56,57) or executed != child['reported_filled']:
                raise AccountBlocked('terminal/fill mismatch; cannot release')
            total += executed
        if total != intent['filled']:
            raise AccountBlocked('parent/fill mismatch; cannot release')
        return children

    def close_native_execution(self, intent_id: str, native_fee_cents: int, *, fee_observed: bool = True) -> bool:
        """Book DEAL's provisional amount once, retaining unconfirmed budget."""
        if type(native_fee_cents) is not int or native_fee_cents < 0:
            raise ValueError('invalid provisional fee')
        with self._transaction() as db:
            intent = self._intent(db, intent_id)
            if intent['state'] == 'DONE':
                return False
            self._terminal_children(db, intent)
            if native_fee_cents > intent['fee_cap_cents']:
                raise AccountBlocked('native fee exceeds conservative reserve; reconcile')
            if intent['side'] == 'BUY':
                # Release unspent order principal, keep the entire agreed fee
                # budget globally; strategy-level hold deducts booked fees.
                released = intent['remaining_reserve'] - intent['fee_cap_cents']
                if released < 0:
                    raise AccountBlocked('missing cash reserve for fees')
                db.execute('UPDATE control SET headroom=headroom+? WHERE id=1', (released,))
            elif intent['state'] != 'SELL_SETTLEMENT_PENDING':
                db.execute('UPDATE instruments SET sellable=sellable+? WHERE security=?',
                           (intent['quantity']-intent['filled'],intent['security']))
            db.execute('UPDATE strategies SET cash_cents=cash_cents-? WHERE strategy_id=?',
                       (native_fee_cents,intent['strategy_id']))
            db.execute("UPDATE fee_accounting SET booked_cents=?,booking_source=? WHERE intent_id=?",
                       (native_fee_cents,"NATIVE_DEAL" if fee_observed else None,intent_id))
            db.execute("UPDATE intents SET state='DONE',remaining_reserve=0 WHERE intent_id=?", (intent_id,))
            self._book_dividend_tax(db, intent)
            return True

    def retain_closed_buy_fee_budget(self, intent_id: str) -> None:
        """Unknown DEAL fees keep a recovery cursor, without unused principal."""
        with self._transaction() as db:
            intent = self._intent(db,intent_id)
            if intent['side'] != 'BUY' or intent['state'] == 'DONE':
                raise AccountBlocked('not an unsettled buy')
            self._terminal_children(db,intent)
            released = intent['remaining_reserve']-intent['fee_cap_cents']
            if released < 0:
                raise AccountBlocked('missing cash reserve for fees')
            db.execute('UPDATE control SET headroom=headroom+? WHERE id=1',(released,))
            db.execute('UPDATE intents SET remaining_reserve=? WHERE intent_id=?',
                       (intent['fee_cap_cents'],intent_id))

    def _settle_fee(self, db: sqlite3.Connection, intent_id: str, fee_cents: int) -> bool:
        intent = self._intent(db, intent_id)
        fee = db.execute('SELECT * FROM fee_accounting WHERE intent_id=?', (intent_id,)).fetchone()
        if fee['final_cents'] is not None:
            if fee['final_cents'] != fee_cents:
                raise AccountBlocked('final fee conflicts with prior settlement')
            return False
        if fee['booked_cents'] is None:
            raise AccountBlocked('legacy booked fee unknown; explicit migration required')
        if fee['receipt_json'] is not None and json.loads(fee['receipt_json'])['fee_cents'] != fee_cents:
            raise AccountBlocked('final fee conflicts with recorded settlement evidence')
        if fee_cents > intent['fee_cap_cents']:
            raise AccountBlocked('actual fee exceeds conservative reserve; reconcile')
        self._terminal_children(db, intent)
        delta = fee_cents - fee['booked_cents']
        db.execute('UPDATE strategies SET cash_cents=cash_cents-? WHERE strategy_id=?',
                   (delta,intent['strategy_id']))
        if intent['side'] == 'BUY':
            released = (max(0,intent['fee_cap_cents']-fee['booked_cents']) - delta
                        if intent['state'] == 'DONE' else intent['remaining_reserve']-delta)
            if released < 0:
                raise AccountBlocked('missing cash reserve for fees')
            db.execute('UPDATE control SET headroom=headroom+? WHERE id=1', (released,))
        elif intent['state'] not in ('DONE','SELL_SETTLEMENT_PENDING'):
            db.execute('UPDATE instruments SET sellable=sellable+? WHERE security=?',
                       (intent['quantity']-intent['filled'],intent['security']))
        db.execute('UPDATE fee_accounting SET booked_cents=?,final_cents=? WHERE intent_id=?',
                   (fee_cents,fee_cents,intent_id))
        db.execute("UPDATE intents SET state='DONE',remaining_reserve=0 WHERE intent_id=?", (intent_id,))
        self._book_dividend_tax(db, intent)
        return True

    @staticmethod
    def _book_dividend_tax(db: sqlite3.Connection, intent: sqlite3.Row, *, crediting_sale: bool = False) -> int:
        """Keep shared tax estimates in sync with the account's net fills, even when a later BUY offsets a SELL."""
        kind = db.execute("SELECT asset_type FROM instruments WHERE security=?", (intent["security"],)).fetchone()
        if kind is None or kind[0] != "STOCK" or not intent["filled"]:
            return 0
        if db.execute("SELECT 1 FROM fills WHERE intent_id=? AND cost_removed_cents IS NOT NULL LIMIT 1",
                      (intent["intent_id"],)).fetchone():
            increase = SharedAccountLedger._update_shared_stock_tax(db, intent)
            if increase > 0 and not crediting_sale:
                db.execute("UPDATE control SET headroom=MAX(0,headroom-?) WHERE id=1", (increase,))
            return max(0, increase)
        if intent["side"] != "SELL":
            return 0
        transfer_id = "div-tax:" + intent["intent_id"]
        if db.execute("SELECT 1 FROM transfers WHERE transfer_id=?", (transfer_id,)).fetchone():
            return 0
        cents, why = ca.dividend_tax_cents(db, intent)
        if cents <= 0:
            return 0
        SharedAccountLedger._post_dividend_tax(db,transfer_id,intent["strategy_id"],cents,
                                             f"{intent['security']} estimated dividend tax: {why}")
        return cents

    @staticmethod
    def _post_dividend_tax(db, transfer_id, strategy, delta, note):
        """A positive delta debits a strategy; a negative delta refunds a prior estimate."""
        source, destination = (strategy,"DIVIDEND_TAX") if delta > 0 else ("DIVIDEND_TAX",strategy)
        db.execute("UPDATE strategies SET cash_cents=cash_cents-? WHERE strategy_id=?", (delta,strategy))
        db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                   (transfer_id,source,destination,abs(delta),note,time.time()))

    @staticmethod
    def _shared_stock_sellers(db, security, day):
        return {r["strategy_id"]:r["quantity"] for r in db.execute(
            "SELECT i.strategy_id,SUM(f.quantity) AS quantity FROM fills f JOIN intents i USING(intent_id) "
            "WHERE i.security=? AND f.trade_day=? AND i.side='SELL' AND f.cost_removed_cents IS NOT NULL "
            "GROUP BY i.strategy_id", (security,day))}

    @staticmethod
    def _apply_shared_stock_tax(db, security, day, weights, cents, note):
        prefix = f"shared-tax:{security}:{day}:"
        booked = {}
        # Keep already booked per-intent estimates from earlier gateway builds in the same ledger.
        for row in db.execute(
            "SELECT t.source,t.destination,t.amount_cents FROM transfers t "
            "JOIN intents i ON t.transfer_id='div-tax:'||i.intent_id "
            "WHERE i.security=? AND i.day=? AND EXISTS "
            "(SELECT 1 FROM fills f WHERE f.intent_id=i.intent_id AND f.cost_removed_cents IS NOT NULL) "
            "UNION ALL SELECT source,destination,amount_cents FROM transfers "
            "WHERE transfer_id GLOB ?", (security,day,prefix+"*"),
        ):
            strategy = row["source"] if row["destination"] == "DIVIDEND_TAX" else row["destination"]
            delta = row["amount_cents"] if row["destination"] == "DIVIDEND_TAX" else -row["amount_cents"]
            booked[strategy] = booked.get(strategy,0) + delta
        amounts = SharedAccountLedger._allocate_cash(cents,weights)
        for strategy,new in amounts.items():
            delta = new-booked.get(strategy,0)
            if delta:
                if SharedAccountLedger._retired(db,strategy):
                    raise AccountBlocked("shared dividend tax needs explicit reconciliation for a retired strategy")
                SharedAccountLedger._post_dividend_tax(db,prefix+uuid.uuid4().hex,strategy,delta,note)
        return cents-sum(booked.values())

    @staticmethod
    def _update_shared_stock_tax(db, intent):
        security, day = intent["security"], intent["day"]
        if db.execute("SELECT 1 FROM transfers WHERE transfer_id=?",
                      (f"shared-tax-final:{security}:{day}",)).fetchone():
            return 0
        weights = SharedAccountLedger._shared_stock_sellers(db,security,day)
        if not weights:
            return 0
        cents, why = ca.dividend_tax_cents(db, intent, account_day=True)
        return SharedAccountLedger._apply_shared_stock_tax(
            db,security,day,weights,cents,f"{security} {day} estimated account net-share dividend tax: {why}")

    def confirm_shared_stock_tax(self, receipt: dict, evidence: str) -> bool:
        """Trusted maintenance only: true tax for a completed security/date from broker settlement evidence."""
        fields = {"source_id","account_id","security","trade_day","net_sold_shares","tax_cents"}
        if (not isinstance(receipt,dict) or set(receipt) != fields
                or not isinstance(receipt["source_id"],str) or not receipt["source_id"].strip()
                or not isinstance(evidence,str) or len(evidence.strip()) < 20
                or any(type(receipt[key]) is not int or receipt[key] < 0 for key in ("net_sold_shares","tax_cents"))):
            raise ValueError("complete identified account, security, date and broker tax evidence required")
        security, day = receipt["security"], receipt["trade_day"]
        if (receipt["account_id"] != self.broker_account or self._shared_code(security) != "STOCK"
                or day != datetime.strptime(day,"%Y%m%d").strftime("%Y%m%d")
                or day >= datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")):
            raise AccountBlocked("broker tax evidence must match this stock account and an earlier trade day")
        marker = f"shared-tax-final:{security}:{day}"
        source_key = hashlib.sha256(receipt["source_id"].encode("utf-8")).hexdigest()
        with self._transaction() as db:
            prior = db.execute("SELECT transfer_id,reason FROM transfers "
                               "WHERE transfer_id=? OR (source='DIVIDEND_TAX_RECEIPT' AND destination=?)",
                               (marker,source_key)).fetchall()
            if prior:
                if len(prior) == 1 and prior[0]["transfer_id"] == marker and json.loads(prior[0]["reason"])["receipt"] == receipt:
                    return False
                raise AccountBlocked("broker tax receipt has already been used or conflicts with confirmed tax")
            if db.execute("SELECT 1 FROM intents WHERE security=? AND day=? "
                          "AND state NOT IN ('DONE','SELL_SETTLEMENT_PENDING')", (security,day)).fetchone():
                raise AccountBlocked("finish reconciling same-day orders before confirming the tax")
            weights = self._shared_stock_sellers(db,security,day)
            net = db.execute("SELECT COALESCE(SUM(CASE WHEN i.side='SELL' THEN f.quantity ELSE -f.quantity END),0) "
                             "FROM fills f JOIN intents i USING(intent_id) "
                             "WHERE i.security=? AND f.trade_day=? AND f.cost_removed_cents IS NOT NULL",
                             (security,day)).fetchone()[0]
            if (not weights or receipt["net_sold_shares"] != max(0,net)
                    or (net <= 0 and receipt["tax_cents"])):
                raise AccountBlocked("broker tax receipt does not match shared stock net fills")
            delta = self._apply_shared_stock_tax(
                db,security,day,weights,receipt["tax_cents"],f"{security} {day} confirmed broker dividend tax")
            db.execute("UPDATE control SET headroom=MAX(0,headroom-?) WHERE id=1", (max(0,delta),))
            db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                       (marker,"DIVIDEND_TAX_RECEIPT",source_key,0,
                        json.dumps({"receipt":receipt,"evidence":evidence.strip()},ensure_ascii=False),time.time()))
            return True

    def record_legacy_booked_fee(self, intent_id: str, fee_cents: int, *, evidence_id: str) -> bool:
        """Operator migration of a known prior debit; never changes cash/fills."""
        if type(fee_cents) is not int or fee_cents < 0 or not isinstance(evidence_id,str) or not evidence_id.strip():
            raise ValueError('explicit prior booked fee and evidence required')
        with self._transaction() as db:
            intent = self._intent(db, intent_id)
            if intent['state'] != 'DONE' or not intent['filled'] or fee_cents > intent['fee_cap_cents']:
                raise AccountBlocked('not an eligible legacy fee migration')
            fee = db.execute('SELECT * FROM fee_accounting WHERE intent_id=?', (intent_id,)).fetchone()
            if fee['booked_cents'] is not None:
                if fee['booked_cents'] == fee_cents and fee['booking_source'] == evidence_id:
                    return False
                raise AccountBlocked('legacy fee migration conflicts with recorded accounting')
            db.execute('UPDATE fee_accounting SET booked_cents=?,booking_source=? WHERE intent_id=?',
                       (fee_cents,evidence_id,intent_id))
            return True

    def confirm_final_fee(self, intent_id: str, receipt: dict) -> bool:
        """Trusted backend only: bind a complete broker settlement to children.

        An adapter/operator must authenticate the source before invoking this
        seam. Cash deltas, amount-only screenshots and rate estimates are not
        such a source. No strategy-facing endpoint accepts receipts.
        """
        required = {'source_id','source_kind','account_id','trade_day','security','side',
                    'children','gross_cents','net_cash_cents','fee_cents'}
        if (not isinstance(receipt,dict) or set(receipt) != required
                or receipt.get('source_kind') != 'BROKER_ORDER_SETTLEMENT'
                or not isinstance(receipt.get('source_id'),str) or not receipt['source_id'].strip()
                or any(type(receipt.get(k)) is not int for k in ('gross_cents','net_cash_cents','fee_cents'))
                or receipt['fee_cents'] < 0 or receipt['gross_cents'] <= 0
                or not isinstance(receipt.get('children'),list) or not receipt['children']):
            raise ValueError('complete identified broker settlement required')
        with self._transaction() as db:
            intent = self._intent(db,intent_id)
            children = self._terminal_children(db,intent)
            expected_children = sorted([{'trade_day':c['trade_day'],'exchange':c['exchange'],
                                         'broker_order_id':c['broker_order_id']} for c in children],
                                       key=lambda c:(c['trade_day'],c['exchange'],c['broker_order_id']))
            if (any(not isinstance(c,dict) or set(c) != {'trade_day','exchange','broker_order_id'}
                    or any(not isinstance(v,str) or not v for v in c.values()) for c in receipt['children'])
                    or sorted(receipt['children'],key=lambda c:(c['trade_day'],c['exchange'],c['broker_order_id'])) != expected_children
                    or receipt['account_id'] != self.broker_account or receipt['trade_day'] != intent['day']
                    or receipt['security'] != intent['security'] or receipt['side'] != intent['side']):
                raise AccountBlocked('settlement identity does not match account/order')
            gross = db.execute('SELECT COALESCE(SUM(amount_cents),0) FROM fills WHERE intent_id=?',(intent_id,)).fetchone()[0]
            net = (gross if intent['side']=='SELL' else -gross) - receipt['fee_cents']
            if receipt['gross_cents'] != gross or receipt['net_cash_cents'] != net:
                raise AccountBlocked('settlement gross/net/fee disagree with accepted fills')
            material = json.dumps({**receipt,'children':expected_children},sort_keys=True,allow_nan=False)
            source_key = json.dumps([self.broker_account,intent['day'],receipt['source_kind'],receipt['source_id']])
            prior = db.execute('SELECT intent_id,receipt_json,final_cents FROM fee_accounting WHERE source_key=?',
                               (source_key,)).fetchone()
            if prior:
                if prior['intent_id'] == intent_id and prior['receipt_json'] == material:
                    if prior['final_cents'] is not None:
                        return False
                else:
                    raise AccountBlocked('settlement source reused or revised')
            fee = db.execute('SELECT final_cents,source_id FROM fee_accounting WHERE intent_id=?',(intent_id,)).fetchone()
            if (fee['source_id'] is not None and not prior) or fee['final_cents'] is not None:
                raise AccountBlocked('order already has a final fee source')
            over_budget = receipt['fee_cents'] > intent['fee_cap_cents']
            if over_budget:
                # Identity, economics, source uniqueness and execution have
                # already been checked. Commit the safety block and exact
                # evidence before raising outside this transaction; raising
                # here would roll back the block and permit more orders.
                db.execute('UPDATE control SET blocked=1 WHERE id=1')
            else:
                changed = self._settle_fee(db,intent_id,receipt['fee_cents'])
            db.execute('UPDATE fee_accounting SET source_id=?,source_key=?,receipt_json=? WHERE intent_id=?',
                       (receipt['source_id'],source_key,material,intent_id))
            if not over_budget:
                return changed
        raise AccountBlocked('actual fee exceeds conservative reserve; account blocked; reconcile')

    def broker_observation(self, available_cents: int, *, observed_at: float,
                           reconciled: bool = False, expected_token: tuple | None = None) -> None:
        """Never refill global buying power from a stale/unexplained high snap."""
        if type(available_cents) is not int or available_cents < 0:
            raise ValueError("invalid broker available")
        with self._transaction() as db:
            ctrl = self._control(db)
            if expected_token is not None and self._observation_token(db) != expected_token:
                raise AccountBlocked("local account changed during broker cash observation; retry query")
            if observed_at <= ctrl["observed_at"] or observed_at > time.time()+1:
                raise AccountBlocked("stale or future broker observation")
            pending = db.execute("SELECT COUNT(*) FROM intents WHERE state NOT IN ('DONE','SELL_SETTLEMENT_PENDING')").fetchone()[0]
            if reconciled and pending:
                raise AccountBlocked("cannot rebase cash with unknown/pending orders")
            headroom = (available_cents if reconciled and not ctrl["blocked"]
                        else min(ctrl["headroom"],available_cents))
            if reconciled and not ctrl['blocked']:
                fee_hold = sum(self._sale_fee_reserve(db,r[0]) + self._buy_fee_reserve(db,r[0])
                               for r in db.execute('SELECT strategy_id FROM strategies'))
                headroom = max(0, headroom-fee_hold)
            db.execute("UPDATE control SET broker_available=?,headroom=?,observed_at=? WHERE id=1",
                       (available_cents,headroom,observed_at))

    def _checked_owned_positions(self, db: sqlite3.Connection, expected_token: tuple | None) -> list[dict]:
        if expected_token is not None and self._observation_token(db) != expected_token:
            raise AccountBlocked("local account changed during broker position observation; retry query")
        return [r for r in self._instrument_rows(db) if r["owner"] != "UNASSIGNED"]

    def reconcile_positions(self, broker_positions: list[dict], *, expected_token: tuple | None = None) -> None:
        """Update T+1 sellability only after all owned quantities match QMT.

        Unexpected outside-account changes block new orders rather than
        silently assigning them to the owner suggested by a security code.
        """
        if not isinstance(broker_positions, list):
            raise AccountBlocked("broker position query unavailable")
        actual: dict[str, tuple[int, int]] = {}
        for raw in broker_positions:
            if not isinstance(raw, dict):
                raise AccountBlocked("malformed broker position")
            code, qty, can_sell = raw.get("stock_code"), raw.get("volume"), raw.get("can_use_volume")
            if (not isinstance(code, str) or not code or code in actual
                    or type(qty) is not int or type(can_sell) is not int
                    or not 0 <= can_sell <= qty):
                raise AccountBlocked("missing or contradictory broker position")
            actual[code] = (qty, can_sell)
        with self.read_only() as db:
            tracked = self._checked_owned_positions(db, expected_token)
            if all(actual.get(r["security"], (0, 0)) == (r["quantity"], r["sellable"]) for r in tracked):
                return
        # A real update or protective lock requires a writer. Recheck the
        # original observation under that lock before changing anything.
        with self._transaction() as db:
            tracked = self._checked_owned_positions(db, expected_token)
            # Working orders can reach the broker before their trade callbacks
            # reach our SQLite ledger. Do not freeze a healthy strategy over a
            # transient inventory delta during that window; compare only once
            # all intents for the particular instrument are settled.
            pending_by_code = {}
            for r in tracked:
                pending = db.execute("SELECT * FROM intents WHERE security=? "
                                     "AND state NOT IN ('DONE','SELL_SETTLEMENT_PENDING')", (r['security'],)).fetchall()
                # A fee-only BUY cannot suppress the authoritative T+1 sellable
                # update. A lagging position is still treated as pending.
                matched = actual.get(r['security'], (0,0))[0] == r['quantity']
                pending_by_code[r['security']] = any(
                    not (r["position_mode"] == "exclusive" and matched and row['strategy_id'] == r['owner']
                         and self._closed_buy_execution(db, row)) for row in pending)
            # A row whose strategy holds nothing, with shares now at the broker and nothing in flight, was bought by hand
            # (user's decision, 2026-11-09: such holdings belong to no strategy): hand the row back instead of locking
            # the ledger. A row with ledger shares, an operator lock, or bonus shares due still counts as a difference.
            freed = set()
            for r in tracked:
                held = actual.get(r["security"], (0, 0))[0]
                if (r["position_mode"] == "exclusive" and r["quantity"] == 0 and held > 0 and not r["blocked"] and not pending_by_code[r["security"]]
                        and not self._bonus_shares_due(db, r["security"])):
                    freed.add(r["security"])
                    db.execute("UPDATE instruments SET owner='UNASSIGNED',sellable=0,unassigned_quantity=? WHERE security=?",
                               (0,r["security"]))
                    db.execute("DELETE FROM strategy_positions WHERE security=? AND quantity=0", (r["security"],))
                    db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                               ("free:%s:%s" % (r["security"], time.time_ns()), r["owner"], "UNASSIGNED", 0,
                                f"{r['security']} 柜台多出 {held} 股而账本名下为空，视为手工买入，不属于任何策略", time.time()))
            tracked = [r for r in tracked if r["security"] not in freed]
            changed = [r["security"] for r in tracked
                       if (not pending_by_code[r["security"]]
                           and actual.get(r["security"], (0, 0))[0] != r["quantity"])]
            # Bonus/transferred shares of a recorded corporate action are booked here; a security whose difference
            # only a corporate action can explain is locked alone instead of the whole ledger.
            changed, held_back = self._book_corporate_shares(db, changed, actual)
            if changed:
                db.execute("UPDATE control SET blocked=1 WHERE id=1")
                db.executemany("UPDATE instruments SET blocked=1 WHERE security=?",
                               [(name,) for name in changed])
            else:
                for r in tracked:
                    if not pending_by_code[r["security"]] and r["security"] not in held_back:
                        db.execute("UPDATE instruments SET sellable=? WHERE security=?",
                                   (actual.get(r["security"], (0, 0))[1], r["security"]))
        if changed:
            raise AccountBlocked("broker/strategy owned shares differ; manual reconciliation needed")

    @staticmethod
    def _book_corporate_shares(db: sqlite3.Connection, changed: list[str],
                               actual: dict[str, tuple[int, int]]) -> tuple[list[str], list[str]]:
        """Split share differences into (still unexplained, locked alone awaiting a corporate action).

        A security with exactly one open share event whose broker surplus lies within the expected bonus range is
        booked; with an open share event that does not fit, only that security is locked."""
        unexplained, held_back = [], []
        now = time.time()
        for security in changed:
            instrument = SharedAccountLedger._instrument(db, security)
            events = [e for e in db.execute(
                "SELECT * FROM corporate_actions WHERE security=? AND state='OPEN' AND shares_booked IS NULL",
                (security,)) if Decimal(e["shares_expected"]) > 0]
            held, owner = instrument["quantity"], instrument["owner"]
            delta = actual.get(security, (0, 0))[0] - held
            if instrument["position_mode"] == "shared":
                if instrument["asset_type"] != "STOCK" or delta <= 0:
                    unexplained.append(security)
                    continue
                manual = db.execute("SELECT bonus_per_share,gift_per_share,note FROM corporate_actions "
                                    "WHERE security=? AND state='MANUAL'", (security,)).fetchall()
                manual_shares = any(Decimal(e["bonus_per_share"]) or Decimal(e["gift_per_share"])
                                    or ca.MANUAL_STOCK_RIGHTS in e["note"] for e in manual)
                if not events and not manual_shares:
                    unexplained.append(security)
                elif (len(events) != 1 or manual
                      or not SharedAccountLedger._book_shared_stock_shares(db, events[0], delta)):
                    held_back.append(security)
                    db.execute("UPDATE instruments SET blocked=1 WHERE security=?", (security,))
                continue
            if not events:
                unexplained.append(security)
                continue
            low, high = ca.share_range(sum(Decimal(e["shares_expected"]) for e in events))
            # Bonus shares belong to the record-date owner: if the security changed hands since, a human decides.
            if len(events) == 1 and low <= delta <= high and events[0]["owner"] == owner:
                e = events[0]
                SharedAccountLedger._adjust_exclusive(db, security, delta, owner)
                db.execute("UPDATE instruments SET blocked=0 WHERE security=?", (security,))
                db.execute("UPDATE corporate_actions SET shares_booked=?,state=?,updated_at=?,"
                           "note=note||? WHERE event_id=?",
                           (delta, "OPEN" if e["cash_state"] == "RECEIVABLE" else "DONE", now,
                            f"[送转股到账 {delta} 股，自动入账]", e["event_id"]))
                continue
            held_back.append(security)
            db.execute("UPDATE instruments SET blocked=1 WHERE security=?", (security,))
            note = (f"[柜台比账本多 {delta} 股，应得送转 {low}-{high} 股，对不上，已单独锁定，需人工核对]"
                    if not (low <= delta <= high) or len(events) != 1 else
                    f"[送转股应归登记日持有者 {events[0]['owner']}，现在归 {owner}，未自动入账，已单独锁定，需人工核对]")
            for e in events:
                if note not in e["note"]:
                    db.execute("UPDATE corporate_actions SET note=note||?,updated_at=? WHERE event_id=?",
                               (note, now, e["event_id"]))
        return unexplained, held_back

    def corporate_action_candidates(self, since: str) -> list[str]:
        """Securities a corporate action could concern: held now, or traded since `since` (held on a record date)."""
        with self.read_only() as db:
            return sorted({r[0] for r in db.execute(
                "SELECT security FROM strategy_positions WHERE quantity>0 UNION SELECT i.security FROM fills f "
                "JOIN intents i ON i.intent_id=f.intent_id WHERE f.trade_day>=?", (since,))})

    def share_differences(self, broker_positions: list[dict]) -> list[str]:
        """Owned securities whose broker quantity differs from the ledger right now (read only, may be transient)."""
        actual = {r.get("stock_code"): r.get("volume") for r in broker_positions if isinstance(r, dict)}
        with self.read_only() as db:
            return [r["security"] for r in self._instrument_rows(db) if r["owner"] != "UNASSIGNED"
                    if (actual.get(r["security"]) or 0) != r["quantity"]]

    @staticmethod
    def _allocate_cash(total_cents: int, weights: dict[str,int], per_share: Decimal | None = None) -> dict[str,int]:
        total_qty = sum(weights.values())
        if total_qty <= 0:
            raise AccountBlocked("dividend allocation has no confirmed entitlement")
        if per_share is None:
            amounts = {sid: total_cents*qty//total_qty for sid,qty in weights.items()}
            residual = {sid: total_cents*qty%total_qty for sid,qty in weights.items()}
        else:
            exact = {sid:per_share*qty*100 for sid,qty in weights.items()}
            amounts = {sid:int(value) for sid,value in exact.items()}
            residual = {sid:exact[sid]-amounts[sid] for sid in weights}
        left = total_cents-sum(amounts.values())
        if not 0 <= left <= len(weights):
            raise AccountBlocked("dividend rounding total is inconsistent")
        for sid in sorted(weights,key=lambda sid:(-residual[sid],sid))[:left]:
            amounts[sid] += 1
        return amounts

    @staticmethod
    def _shared_stock_share_split(db, event, total):
        rate = Decimal(event["bonus_per_share"]) + Decimal(event["gift_per_share"])
        exact = {row["strategy_id"]:rate * row["entitled_qty"] for row in db.execute(
            "SELECT strategy_id,entitled_qty FROM corporate_action_allocations WHERE event_id=?",
            (event["event_id"],))}
        low, high = ca.share_range(sum(exact.values()))
        if not exact or not low <= total <= high:
            return None
        shares = {sid:int(qty) for sid,qty in exact.items()}
        remainder = total - sum(shares.values())
        order = sorted(exact,key=lambda sid:(shares[sid]-exact[sid],sid))
        for sid in order[:remainder]:
            shares[sid] += 1
        return shares

    @staticmethod
    def _book_shared_stock_shares(db, event, broker_delta):
        if event["owner"] != "__SHARED__":
            return False
        shares = SharedAccountLedger._shared_stock_share_split(db, event, broker_delta)
        if shares is None:
            return False
        for strategy, qty in shares.items():
            db.execute("INSERT INTO strategy_positions(strategy_id,security,quantity,cost_cents) VALUES(?,?,?,0) "
                       "ON CONFLICT(strategy_id,security) DO UPDATE SET quantity=quantity+excluded.quantity",
                       (strategy,event["security"],int(qty)))
        db.execute("UPDATE instruments SET blocked=0 WHERE security=?", (event["security"],))
        db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                   ("ca-shares:"+event["event_id"],"CORPORATE_ACTION","SHARED",0,
                    json.dumps(shares,ensure_ascii=False,sort_keys=True),time.time()))
        db.execute("UPDATE corporate_actions SET shares_booked=?,state=?,note=note||?,updated_at=? WHERE event_id=?",
                   (broker_delta,"OPEN" if event["cash_state"] == "RECEIVABLE" else "DONE",
                    f"[送转股到账 {broker_delta} 股，按登记日份额入账]",time.time(),event["event_id"]))
        return True

    def pending_shared_stock_entitlement(self, security: str) -> bool:
        with self.read_only() as db:
            return bool(db.execute("SELECT 1 FROM corporate_actions WHERE security=? AND state='MANUAL' "
                                   "AND source='QMT_FACTOR' AND owner='__SHARED__' AND note=?",
                                   (security,ca.PENDING_RECORD_EXECUTION)).fetchone())

    def _record_shared_action(self, db, inst, ex_date, record_date, cash_per_share,
                              bonus_per_share, gift_per_share, allot, gugai, source, evidence, *, retry=False):
        security = inst["security"]
        event_id = f"{security}:{ex_date}"
        if not retry and db.execute("SELECT 1 FROM corporate_actions WHERE event_id=?",(event_id,)).fetchone():
            raise AccountBlocked("shared corporate action restatement requires specific manual maintenance")
        quantities = {r["strategy_id"]:r["quantity"] for r in db.execute(
            "SELECT strategy_id,quantity FROM strategy_positions WHERE security=?",(security,))}
        for row in db.execute(
                "SELECT i.strategy_id,i.side,f.quantity FROM fills f JOIN intents i ON f.intent_id=i.intent_id "
                "WHERE i.security=? AND f.trade_day>? AND NOT EXISTS "
                "(SELECT 1 FROM transfers t WHERE t.transfer_id='void-lost:'||i.intent_id)",(security,record_date)):
            sid = row["strategy_id"]
            quantities[sid] = quantities.get(sid,0) + (-row["quantity"] if row["side"]=="BUY" else row["quantity"])
        for seed in ca.build_seed_receipts(db, security):
            if record_date < seed["adopted_day"]:
                sid = seed["strategy_id"]
                quantities[sid] = quantities.get(sid, 0) - seed["receipt"]["quantity"]
        reasons = []
        stock = inst["asset_type"] == "STOCK"
        rate = bonus_per_share + gift_per_share
        if stock:
            for other in db.execute(
                "SELECT * FROM corporate_actions WHERE security=? AND event_id!=? "
                "AND state!='REVERSED' AND (CAST(bonus_per_share AS REAL)>0 OR CAST(gift_per_share AS REAL)>0)",
                (security,event_id),
            ):
                booked_shares = other["shares_booked"]
                if other["ex_date"] <= record_date:
                    posted = db.execute("SELECT created_at FROM transfers WHERE transfer_id=?",
                                        ("ca-shares:"+other["event_id"],)).fetchone()
                    observed = (datetime.fromtimestamp(posted[0], ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
                                if posted else None)
                    if ((booked_shares is None and other["state"] in ("MANUAL","OPEN"))
                            or (booked_shares and other["owner"] == "__SHARED__"
                                and (observed is None or observed > record_date))):
                        reasons.append("较早送转在登记日的到账时间未证实，需核对柜台凭证")
                    continue
                if not booked_shares:
                    continue
                booked = (self._shared_stock_share_split(db,other,booked_shares)
                          if other["owner"] == "__SHARED__" else None)
                if booked is None:
                    reasons.append("无法还原后续送转股分配，需核对柜台凭证")
                    continue
                for sid,qty in booked.items():
                    quantities[sid] = quantities.get(sid,0) - qty
            if allot or gugai:
                reasons.append(ca.MANUAL_STOCK_RIGHTS)
        elif rate or allot or gugai:
            reasons.append("共享 ETF 特殊份额变化，需人工处理")
        if db.execute("SELECT 1 FROM intents WHERE security=? AND day<=? "
                      "AND state NOT IN ('DONE','SELL_SETTLEMENT_PENDING')",(security,record_date)).fetchone():
            reasons.append(ca.PENDING_RECORD_EXECUTION)
        for sid,qty in quantities.items():
            acct = db.execute("SELECT shared_since_day FROM strategies WHERE strategy_id=?",(sid,)).fetchone()
            if qty > 0 and self._retired(db, sid):
                reasons.append(f"{sid} 已清退，迟到分红权益需人工处理")
            if qty < 0:
                reasons.append("登记日数量无法还原")
            if qty > 0 and (not acct or not acct["shared_since_day"] or record_date < acct["shared_since_day"]):
                reasons.append("登记日早于共享成本基线，需人工确认")
        weights = {sid:qty for sid,qty in quantities.items() if qty>0}
        if not weights and not reasons and not retry:
            return None
        if retry and reasons == [ca.PENDING_RECORD_EXECUTION]:
            return None
        if reasons:
            weights = {}
        qty = sum(weights.values())
        cents = ca.cash_cents(qty,cash_per_share)
        allocations = self._allocate_cash(cents,weights,cash_per_share) if weights else {}
        shares_expected = rate * qty if stock else Decimal(0)
        state = "MANUAL" if reasons else ("OPEN" if cents or shares_expected else "DONE")
        cash_state = "RECEIVABLE" if cents and not reasons else "NONE"
        now = time.time()
        db.execute("INSERT INTO corporate_actions "
                   "(event_id,security,ex_date,record_date,owner,entitled_qty,cash_per_share,"
                   "bonus_per_share,gift_per_share,cash_cents,cash_state,shares_expected,state,note,source,evidence,created_at,updated_at) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(event_id) DO UPDATE SET "
                   "record_date=excluded.record_date,entitled_qty=excluded.entitled_qty,"
                   "cash_per_share=excluded.cash_per_share,bonus_per_share=excluded.bonus_per_share,"
                   "gift_per_share=excluded.gift_per_share,cash_cents=excluded.cash_cents,cash_state=excluded.cash_state,"
                   "shares_expected=excluded.shares_expected,state=excluded.state,note=excluded.note,"
                   "evidence=excluded.evidence,updated_at=excluded.updated_at",
                   (event_id,security,ex_date,record_date,"__SHARED__",qty,str(cash_per_share),
                    str(bonus_per_share),str(gift_per_share),cents,cash_state,str(shares_expected),state,
                    "；".join(reasons) or ("登记日委托已核对，重新确认权益" if retry else ""),source,evidence,now,now))
        db.executemany("INSERT INTO corporate_action_allocations VALUES(?,?,?,?)",
                       [(event_id,sid,weights[sid],allocations[sid]) for sid in sorted(weights)])
        return dict(db.execute("SELECT * FROM corporate_actions WHERE event_id=?",(event_id,)).fetchone())

    def record_corporate_action(self, security: str, ex_date: str, record_date: str, cash_per_share: Decimal,
                                bonus_per_share: Decimal, gift_per_share: Decimal, *, allot: Decimal = Decimal(0),
                                gugai: Decimal = Decimal(0), source: str, evidence: str, cash_mode: str,
                                entitled_qty: int | None = None) -> dict | None:
        """Record one corporate action of a registered security (idempotent by security and ex-date).

        Shared securities calculate a separate entitlement per strategy. For exclusive securities the
        owner is the security's owner; the entitlement is the record-date close, worked back from today's
        quantity through later fills and later booked bonus shares. A STOCK dividend is credited at once in
        `credit` mode, otherwise (and always for an ETF) it waits as a receivable for confirm_dividend_paid().
        Anything automation cannot settle safely is recorded as MANUAL and changes nothing. A MANUAL source may
        replace an untouched MANUAL event and may state the entitlement (`entitled_qty`) from its own evidence.
        QMT events ex-dated before the ledger's corporate-action start day are history and ignored (their cash was
        already in the broker's cash); a manual record may still book one. Returns the new event, or None when
        nothing was recorded (unknown security, already recorded, before the start day, not held on the record date)."""
        if cash_mode not in ca.CASH_MODES or source not in ("QMT_FACTOR", "MANUAL"):
            raise ValueError("valid cash mode and source required")
        if not isinstance(evidence, str) or len(evidence.strip()) < 20:
            raise ValueError("written evidence required")
        if (not record_date < ex_date
                or any(d != datetime.strptime(d,"%Y%m%d").strftime("%Y%m%d") for d in (ex_date,record_date))
                or any(not isinstance(v,Decimal) or not v.is_finite() or v < 0
                       for v in (cash_per_share,bonus_per_share,gift_per_share,allot))
                or not isinstance(gugai,Decimal) or not gugai.is_finite()):
            raise ValueError("valid dates and nonnegative per-share amounts required")
        if entitled_qty is not None and (source != "MANUAL" or type(entitled_qty) is not int or entitled_qty < 0):
            raise ValueError("only a manual record may state the entitlement")
        event_id = f"{security}:{ex_date}"
        now = time.time()
        with self._transaction() as db:
            self._control(db)
            old = db.execute("SELECT * FROM corporate_actions WHERE event_id=?", (event_id,)).fetchone()
            retry = (self._asset_type(security) == "STOCK" and old is not None and old["owner"] == "__SHARED__"
                     and old["source"] == source == "QMT_FACTOR"
                     and old["state"] == "MANUAL" and old["note"] == ca.PENDING_RECORD_EXECUTION
                     and old["cash_state"] == "NONE" and old["shares_booked"] is None)
            if old is not None and not retry and (source == "QMT_FACTOR" or old["state"] != "MANUAL"
                                                  or old["cash_state"] == "CREDITED" or old["shares_booked"] is not None):
                return None
            inst = self._instrument(db, security)
            if inst is None:
                return None
            start = db.execute("SELECT value FROM ca_meta WHERE key='start_day'").fetchone()[0]
            if source == "QMT_FACTOR" and ex_date < start:
                return None
            if inst["position_mode"] == "shared":
                if entitled_qty is not None:
                    raise AccountBlocked("shared entitlement override requires per-strategy manual maintenance")
                return self._record_shared_action(db,inst,ex_date,record_date,cash_per_share,
                                                  bonus_per_share,gift_per_share,allot,gugai,source,evidence.strip(),
                                                  retry=retry)
            owner, reasons = inst["owner"], []
            if entitled_qty is None:
                # Fills of a voided order (void_lost_orders) stay as history but never happened economically.
                later = db.execute("SELECT i.side,i.strategy_id,f.quantity FROM fills f JOIN intents i "
                                   "ON i.intent_id=f.intent_id WHERE i.security=? AND f.trade_day>? AND NOT EXISTS "
                                   "(SELECT 1 FROM transfers t WHERE t.transfer_id='void-lost:'||i.intent_id)",
                                   (security, record_date)).fetchall()
                booked_later = db.execute("SELECT COALESCE(SUM(shares_booked),0) FROM corporate_actions WHERE "
                                          "security=? AND ex_date>? AND event_id!=? AND state!='REVERSED'",
                                          (security, ex_date, event_id)).fetchone()[0]
                entitled = (inst["quantity"] - booked_later
                            - sum(r["quantity"] if r["side"] == "BUY" else -r["quantity"] for r in later))
                if any(r["strategy_id"] != owner for r in later):
                    reasons.append("登记日之后有其他策略的成交，归属不明")
                # Adopted shares are not fills, so the count above would treat shares handed over after the record
                # date as held on it: whether that entitlement is the strategy's or the user's is for the user. A
                # handover on the record date itself counts too, since nothing says whether it came before the close.
                if any(datetime.fromtimestamp(r[0], ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d") >= record_date
                       for r in db.execute("SELECT created_at FROM transfers WHERE transfer_id LIKE ?",
                                           (f"adopt:{security}:%",))):
                    reasons.append("登记日当天或之后有手动持仓被领养进来，登记日的权益归谁需要人工确认")
                if db.execute("SELECT 1 FROM intents WHERE security=? AND day<=? AND state NOT IN "
                              "('DONE','SELL_SETTLEMENT_PENDING')", (security, record_date)).fetchone():
                    reasons.append("登记日或更早还有没结清的委托，登记日持股不确定")
                if entitled < 0:
                    reasons.append(f"推算出的登记日持股为负（{entitled}）")
                    entitled = 0
            else:
                entitled = entitled_qty
            if allot > 0:
                reasons.append(f"配股（每股配{allot}股）：是否认购需要人工决定")
            if gugai != 0:
                reasons.append("股改")
            if inst["asset_type"] == "ETF" and bonus_per_share + gift_per_share > 0:
                reasons.append("ETF 份额折算或拆分，暂不自动处理")
            if entitled == 0 and not reasons:
                return None     # not held on the record date: nothing to record
            cents = ca.cash_cents(entitled, cash_per_share)
            shares_expected = Decimal(entitled) * (bonus_per_share + gift_per_share)
            if reasons:
                state, cash_state = "MANUAL", "RECEIVABLE" if cents else "NONE"
            elif owner == "UNASSIGNED":
                state, cash_state = "DONE", "NOT_OWNED"
            else:
                cash_state = ("NONE" if not cents else
                              "CREDITED" if cash_mode == "credit" and inst["asset_type"] == "STOCK" else "RECEIVABLE")
                state = "OPEN" if cash_state == "RECEIVABLE" or shares_expected > 0 else "DONE"
            values = (security, ex_date, record_date, owner, entitled, str(cash_per_share), str(bonus_per_share),
                      str(gift_per_share), cents, cash_state, str(shares_expected), state, "；".join(reasons),
                      source, evidence.strip(), now, now, event_id)
            if old is None:
                db.execute("INSERT INTO corporate_actions(security,ex_date,record_date,owner,entitled_qty,"
                           "cash_per_share,bonus_per_share,gift_per_share,cash_cents,cash_state,shares_expected,"
                           "state,note,source,evidence,created_at,updated_at,event_id) "
                           "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", values)
            else:
                db.execute("UPDATE corporate_actions SET security=?,ex_date=?,record_date=?,owner=?,entitled_qty=?,"
                           "cash_per_share=?,bonus_per_share=?,gift_per_share=?,cash_cents=?,cash_state=?,"
                           "shares_expected=?,state=?,note=?,source=?,evidence=?,created_at=created_at,updated_at=? "
                           "WHERE event_id=?", values[:15] + values[16:])
            if cash_state == "CREDITED":
                self._credit_dividend(db, event_id, owner, cents, security, ex_date, entitled, cash_per_share)
            return dict(db.execute("SELECT * FROM corporate_actions WHERE event_id=?", (event_id,)).fetchone())

    @staticmethod
    def _credit_dividend(db: sqlite3.Connection, event_id: str, owner: str, cents: int, security: str,
                         ex_date: str, entitled: int, cash_per_share: object, *, journal_id: str | None = None) -> None:
        db.execute("UPDATE strategies SET cash_cents=cash_cents+? WHERE strategy_id=?", (cents, owner))
        db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                   (journal_id or "ca-cash:" + event_id, "DIVIDEND", owner, cents,
                    f"{security} 除息日{ex_date} 现金红利 {entitled}股×{cash_per_share}元", time.time()))

    def confirm_dividend_paid(self, event_id: str, evidence: str, *, actual_cash_cents: int | None = None) -> dict:
        """Credit a receivable dividend once the operator has seen it arrive (and the owner agreed)."""
        if not isinstance(evidence, str) or len(evidence.strip()) < 20:
            raise ValueError("written evidence required")
        with self._transaction() as db:
            self._control(db)
            e = db.execute("SELECT * FROM corporate_actions WHERE event_id=?", (event_id,)).fetchone()
            if e is None or e["state"] != "OPEN" or e["cash_state"] != "RECEIVABLE":
                raise AccountBlocked("only an open receivable dividend can be confirmed")
            if e["owner"] == "__SHARED__":
                if type(actual_cash_cents) is not int or actual_cash_cents <= 0:
                    raise ValueError("positive actual received cash cents required for shared dividend")
                weights = {r["strategy_id"]:r["entitled_qty"] for r in db.execute(
                    "SELECT * FROM corporate_action_allocations WHERE event_id=?",(event_id,))}
                allocation = self._allocate_cash(actual_cash_cents,weights)
                for sid,cents in allocation.items():
                    db.execute("UPDATE corporate_action_allocations SET cash_cents=? WHERE event_id=? AND strategy_id=?",
                               (cents,event_id,sid))
                    self._credit_dividend(db,event_id,sid,cents,e["security"],e["ex_date"],weights[sid],e["cash_per_share"],
                                          journal_id=f"ca-cash:{event_id}:{sid}")
                shares_pending = e["shares_booked"] is None and Decimal(e["shares_expected"]) > 0
                db.execute("UPDATE corporate_actions SET cash_cents=?,cash_state='CREDITED',state=?,"
                           "note=note||?,updated_at=? WHERE event_id=?",
                           (actual_cash_cents,"OPEN" if shares_pending else "DONE",
                            f"[人工确认实收：{evidence.strip()}]",time.time(),event_id))
                return dict(db.execute("SELECT * FROM corporate_actions WHERE event_id=?",(event_id,)).fetchone())
            if db.execute("SELECT 1 FROM transfers WHERE transfer_id=?", ("ca-cash:" + event_id,)).fetchone():
                raise AccountBlocked("dividend already credited")
            self._credit_dividend(db, event_id, e["owner"], e["cash_cents"], e["security"], e["ex_date"],
                                  e["entitled_qty"], e["cash_per_share"])
            shares_pending = e["shares_booked"] is None and Decimal(e["shares_expected"]) > 0
            db.execute("UPDATE corporate_actions SET cash_state='CREDITED',state=?,note=note||?,updated_at=? "
                       "WHERE event_id=?", ("OPEN" if shares_pending else "DONE",
                                            f"[确认到账入账：{evidence.strip()}]", time.time(), event_id))
            return dict(db.execute("SELECT * FROM corporate_actions WHERE event_id=?", (event_id,)).fetchone())

    def book_corporate_shares(self, event_id: str, delta: int, evidence: str, broker_positions: list[dict],
                              *, expected_token: tuple | None = None) -> dict:
        """Book bonus shares by hand when the broker's surplus is outside the automatic range.

        Afterwards the ledger must hold exactly the broker's quantity of the security and nothing about it may be in
        flight; only then is the security's own lock cleared."""
        if not isinstance(evidence, str) or len(evidence.strip()) < 20 or type(delta) is not int or delta < 0:
            raise ValueError("written evidence and a nonnegative share count required")
        with self._transaction() as db:
            e = db.execute("SELECT * FROM corporate_actions WHERE event_id=?", (event_id,)).fetchone()
            if e is None or e["state"] not in ("OPEN", "MANUAL") or e["shares_booked"] is not None:
                raise AccountBlocked("only an event without booked shares can be booked")
            security = e["security"]
            if self._security_execution_pending(db,security):
                raise AccountBlocked("security has orders in flight")
            inst = self._instrument(db,security)
            if inst is None:
                raise AccountBlocked("corporate action security is not registered")
            if inst["position_mode"] == "shared":
                actual = self._broker_position_rows(broker_positions)
                self._check_shared_observation(db,actual,expected_token)
                native_qty = actual.get(security,(0,0))[0]
            else:
                native_qty = sum(int(r["volume"]) for r in broker_positions if r["stock_code"] == security)
            held = self._total_quantity(db,security)
            if held + delta != native_qty:
                raise AccountBlocked("after booking, the ledger would still differ from the broker")
            if inst["position_mode"] == "shared":
                if (inst["asset_type"] != "STOCK" or e["state"] != "OPEN"
                        or Decimal(e["shares_expected"]) <= 0 or not self._book_shared_stock_shares(db, e, delta)):
                    raise AccountBlocked("shared share allocation needs confirmed record-date holdings and matching broker quantity")
                db.execute("UPDATE corporate_actions SET note=note||? WHERE event_id=?",
                           (f"[人工核实：{evidence.strip()}]",event_id))
                return dict(db.execute("SELECT * FROM corporate_actions WHERE event_id=?", (event_id,)).fetchone())
            self._adjust_exclusive(db, e["security"], delta, e["owner"])
            db.execute("UPDATE instruments SET blocked=0 WHERE security=?", (e["security"],))
            done = e["cash_state"] != "RECEIVABLE"
            db.execute("UPDATE corporate_actions SET shares_booked=?,state=?,note=note||?,updated_at=? WHERE event_id=?",
                       (delta, "DONE" if done else "OPEN", f"[人工入账送转 {delta} 股：{evidence.strip()}]",
                        time.time(), event_id))
            return dict(db.execute("SELECT * FROM corporate_actions WHERE event_id=?", (event_id,)).fetchone())

    def close_corporate_action(self, event_id: str, evidence: str, *, cash_not_paid: bool = False) -> dict:
        """Close an event with nothing (more) to book: a MANUAL one settled outside the ledger (e.g. rights not
        taken up), bonus shares that rounded to none, or with `cash_not_paid` a receivable the broker never paid."""
        if not isinstance(evidence, str) or len(evidence.strip()) < 20:
            raise ValueError("written evidence required")
        with self._transaction() as db:
            self._control(db)
            e = db.execute("SELECT * FROM corporate_actions WHERE event_id=?", (event_id,)).fetchone()
            if e is None or e["state"] not in ("OPEN", "MANUAL"):
                raise AccountBlocked("only an open or manual event can be closed")
            cash_state = e["cash_state"]
            if cash_state == "RECEIVABLE":
                if not cash_not_paid:
                    raise AccountBlocked("a receivable dividend must be confirmed or declared not paid")
                cash_state = "NOT_PAID"
            shares_pending = (e["owner"] == "__SHARED__" and self._asset_type(e["security"]) == "STOCK"
                              and e["shares_booked"] is None and Decimal(e["shares_expected"]) > 0)
            if shares_pending and not (e["cash_state"] == "RECEIVABLE" and cash_not_paid):
                raise AccountBlocked("verify booked or zero shares before closing the shared stock action")
            db.execute("UPDATE corporate_actions SET state=?,cash_state=?,"
                       "shares_booked=CASE WHEN ? THEN shares_booked ELSE COALESCE(shares_booked,0) END,"
                       "note=note||?,updated_at=? WHERE event_id=?",
                       ("OPEN" if shares_pending else "DONE",cash_state,int(shares_pending),
                        f"[人工关闭：{evidence.strip()}]",time.time(),event_id))
            return dict(db.execute("SELECT * FROM corporate_actions WHERE event_id=?", (event_id,)).fetchone())

    def reverse_corporate_action(self, event_id: str, evidence: str, broker_positions: list[dict]) -> dict:
        """Undo a wrongly booked event with opposite entries (nothing is deleted). Booked shares are only taken back
        when the broker's quantity then matches the ledger."""
        if not isinstance(evidence, str) or len(evidence.strip()) < 20:
            raise ValueError("written evidence required")
        actual = {r["stock_code"]: int(r["volume"]) for r in broker_positions}
        with self._transaction() as db:
            self._control(db)
            e = db.execute("SELECT * FROM corporate_actions WHERE event_id=?", (event_id,)).fetchone()
            if e is None or e["state"] == "REVERSED":
                raise AccountBlocked("unknown or already reversed event")
            self._exclusive_only(db, e["security"])
            if e["shares_booked"]:
                held = self._total_quantity(db, e["security"])
                if held - e["shares_booked"] != actual.get(e["security"], 0):
                    raise AccountBlocked("taking the shares back would make the ledger differ from the broker")
                self._adjust_exclusive(db, e["security"], -e["shares_booked"], e["owner"])
            if e["cash_state"] == "CREDITED":
                db.execute("UPDATE strategies SET cash_cents=cash_cents-? WHERE strategy_id=?",
                           (e["cash_cents"], e["owner"]))
                db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                           ("ca-reverse:" + event_id, e["owner"], "DIVIDEND", e["cash_cents"], evidence.strip(), time.time()))
            db.execute("UPDATE corporate_actions SET state='REVERSED',note=note||?,updated_at=? WHERE event_id=?",
                       (f"[已冲回：{evidence.strip()}]", time.time(), event_id))
            return dict(db.execute("SELECT * FROM corporate_actions WHERE event_id=?", (event_id,)).fetchone())

    def corporate_action_list(self, *, owner: str | None = None, since: str = "") -> list[dict]:
        with self.read_only() as db:
            if not self._has_table(db, "corporate_actions"):
                return []
            if owner is not None:
                return [r for r in self._strategy_corporate_rows(db,owner)
                        if r["ex_date"]>=since or r["state"] in ("OPEN","MANUAL")]
            rows = [dict(r) for r in db.execute(
                "SELECT * FROM corporate_actions WHERE ex_date>=? OR state IN ('OPEN','MANUAL') ORDER BY ex_date,security",
                (since,))]
            for row in rows:
                if row["owner"] == "__SHARED__":
                    row["allocations"] = [dict(a) for a in db.execute(
                        "SELECT strategy_id,entitled_qty,cash_cents FROM corporate_action_allocations WHERE event_id=? ORDER BY strategy_id",
                        (row["event_id"],))]
            return rows

    def void_lost_orders(self, intent_ids: list[str], evidence: str, broker_positions: list[dict]) -> dict:
        """Reverse settled orders that the simulated counter later lost (its positions no longer contain them).

        Seen 2026-10-21: after a counter outage the simulation server restored an earlier state, and the previous
        day's fills were gone while the ledger still owned the shares. Each intent must be DONE with fills; its cash
        (gross + final fee), shares and sellable shares are reversed, a `transfers` row (`void-lost:<intent>`) records the evidence and marks it voided. The fills stay as history. Afterwards the owned shares of every
        tracked instrument must equal `broker_positions`, otherwise nothing changes. Only then are the ledger-wide
        and per-instrument blocks cleared (instruments with an unsettled order stay as they are).
        """
        if type(evidence) is not str or len(evidence.strip()) < 20:
            raise ValueError("written evidence required to void lost orders")
        if not intent_ids or len(set(intent_ids)) != len(intent_ids):
            raise ValueError("a non-empty list of distinct intents required")
        actual = {}
        for raw in broker_positions:
            if (not isinstance(raw, dict) or not isinstance(raw.get("stock_code"), str)
                    or type(raw.get("volume")) is not int or raw["stock_code"] in actual):
                raise AccountBlocked("malformed broker position")
            actual[raw["stock_code"]] = raw["volume"]
        with self._transaction() as db:
            self._control(db)
            summary = []
            for intent_id in intent_ids:
                intent = self._intent(db, intent_id)
                already = db.execute("SELECT 1 FROM transfers WHERE transfer_id=?", ("void-lost:" + intent_id,)).fetchone()
                if intent["state"] != "DONE" or not intent["filled"] or already:
                    raise AccountBlocked("only a settled, filled, not yet voided order can be voided: " + intent_id)
                gross = db.execute("SELECT COALESCE(SUM(amount_cents),0) FROM fills WHERE intent_id=?",
                                   (intent_id,)).fetchone()[0]
                fee_row = db.execute("SELECT booked_cents,final_cents FROM fee_accounting WHERE intent_id=?",
                                     (intent_id,)).fetchone()
                fee = 0
                if fee_row is not None:
                    fee = fee_row["final_cents"] if fee_row["final_cents"] is not None else (fee_row["booked_cents"] or 0)
                qty = intent["filled"]
                if intent["side"] == "BUY":
                    cash_delta = gross + fee
                    self._adjust_exclusive(db, intent["security"], -qty, intent["strategy_id"])
                else:
                    cash_delta = -(gross - fee)
                    self._adjust_exclusive(db, intent["security"], qty, intent["strategy_id"])
                    db.execute("UPDATE instruments SET sellable=sellable+? WHERE security=?", (qty, intent["security"]))
                db.execute("UPDATE strategies SET cash_cents=cash_cents+? WHERE strategy_id=?",
                           (cash_delta, intent["strategy_id"]))
                db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                           ("void-lost:" + intent_id, "COUNTER_LOST_ORDER", intent["strategy_id"], cash_delta,
                            evidence.strip(), time.time()))
                summary.append({"intent_id": intent_id, "strategy": intent["strategy_id"], "security": intent["security"],
                                "side": intent["side"], "quantity": qty, "cash_delta_cents": cash_delta})
            tracked = [r for r in self._instrument_rows(db) if r["owner"] != "UNASSIGNED"]
            differ = [r["security"] for r in tracked if actual.get(r["security"], 0) != r["quantity"]]
            if differ:
                raise AccountBlocked("owned shares still differ from the broker after voiding: " + ", ".join(sorted(differ)))
            for r in tracked:
                pending = db.execute("SELECT 1 FROM intents WHERE security=? AND state NOT IN ('DONE','SELL_SETTLEMENT_PENDING')",
                                     (r["security"],)).fetchone()
                if not pending:
                    db.execute("UPDATE instruments SET blocked=0 WHERE security=?", (r["security"],))
            db.execute("UPDATE control SET blocked=0 WHERE id=1")
            return {"voided": summary}

    def add_strategy(self, strategy_id: str, asset_type: str, cash_cents: int, reason: str,
                     *, position_mode: str | None = None) -> bool:
        """Allocate a new strategy's capital out of broker cash nobody owns yet.

        New strategies default to shared. Repeating a call without a mode keeps
        the existing strategy's mode. Other strategies are not touched, so
        pending orders elsewhere do not matter; the sum of all allocations must
        still fit inside the last observed broker cash. Audited in `transfers`.
        """
        if (not strategy_id or strategy_id in ("__SHARED__","UNASSIGNED") or asset_type not in ("STOCK", "ETF") or not reason
                or position_mode not in (None, "exclusive", "shared")
                or (position_mode == "shared" and strategy_id == OPERATOR)
                or type(cash_cents) is not int or cash_cents <= 0):
            raise ValueError("explicit strategy id, asset type, positive cash and reason required")
        with self._transaction() as db:
            ctrl = self._control(db)
            old = db.execute("SELECT asset_type,position_mode FROM strategies WHERE strategy_id=?", (strategy_id,)).fetchone()
            if old:
                if old["asset_type"] != asset_type:
                    raise AccountBlocked("strategy already exists with another asset class")
                if position_mode is not None and old["position_mode"] != position_mode:
                    raise AccountBlocked("strategy already exists with another position mode")
                return False
            if position_mode is None:
                position_mode = "exclusive" if strategy_id == OPERATOR else "shared"
            allocated = db.execute("SELECT COALESCE(SUM(cash_cents),0) FROM strategies").fetchone()[0]
            if allocated + cash_cents > ctrl["broker_available"]:
                raise AccountBlocked("allocation exceeds unallocated broker cash")
            db.execute("INSERT INTO strategies(strategy_id,cash_cents,asset_type,position_mode,shared_since_day) VALUES(?,?,?,?,?)",
                       (strategy_id,cash_cents,asset_type,position_mode,
                        datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d") if position_mode == "shared" else None))
            db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                       ("add-strategy:" + strategy_id, "UNALLOCATED", strategy_id, cash_cents, reason, time.time()))
            return True

    def transfer(self, transfer_id: str, source: str, destination: str, amount_cents: int, reason: str) -> bool:
        """Explicit cash-only movement. Never disguise a transfer as strategy P&L."""
        if (not transfer_id or not source or not destination or source == destination
                or not reason or type(amount_cents) is not int or amount_cents <= 0):
            raise ValueError("explicit positive transfer required")
        with self._transaction() as db:
            self._control(db)
            old = db.execute("SELECT * FROM transfers WHERE transfer_id=?",(transfer_id,)).fetchone()
            if old:
                if (old["source"],old["destination"],old["amount_cents"],old["reason"]) != (source,destination,amount_cents,reason):
                    raise AccountBlocked("transfer idempotency conflict")
                return False
            if db.execute("SELECT COUNT(*) FROM intents i JOIN fee_accounting f ON f.intent_id=i.intent_id "
                          "WHERE (i.state!='DONE' OR f.final_cents IS NULL) AND i.strategy_id IN (?,?)",
                          (source,destination)).fetchone()[0]:
                raise AccountBlocked("cannot transfer around pending orders")
            owners = db.execute("SELECT strategy_id,cash_cents FROM strategies WHERE strategy_id IN (?,?)",(source,destination)).fetchall()
            amounts = {r["strategy_id"]:r["cash_cents"] for r in owners}
            if source not in amounts or destination not in amounts or amount_cents > amounts[source]:
                raise AccountBlocked("unbacked cash transfer")
            if self._retired(db, source) or self._retired(db, destination):
                raise AccountBlocked("strategy retired")
            db.execute("UPDATE strategies SET cash_cents=cash_cents-? WHERE strategy_id=?", (amount_cents,source))
            db.execute("UPDATE strategies SET cash_cents=cash_cents+? WHERE strategy_id=?", (amount_cents,destination))
            db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)", (transfer_id,source,destination,amount_cents,reason,time.time()))
            return True

    @staticmethod
    def _retired(db: sqlite3.Connection, strategy: str) -> bool:
        return db.execute("SELECT 1 FROM transfers WHERE transfer_id=?", ("retire:" + strategy,)).fetchone() is not None

    @staticmethod
    def _has_unconfirmed_stock_tax(db, strategy):
        today = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
        return db.execute(
            "SELECT 1 FROM intents i JOIN instruments n USING(security) "
            "WHERE i.strategy_id=? AND i.side='SELL' AND i.filled>0 AND n.asset_type='STOCK' "
            "AND EXISTS (SELECT 1 FROM fills f WHERE f.intent_id=i.intent_id AND f.cost_removed_cents IS NOT NULL) "
            "AND NOT EXISTS (SELECT 1 FROM transfers t WHERE t.transfer_id='shared-tax-final:'||i.security||':'||i.day) "
            "AND (i.day>=? OR EXISTS (SELECT 1 FROM transfers t WHERE t.transfer_id='div-tax:'||i.intent_id) "
            "OR (SELECT COALESCE(SUM(CASE WHEN t.source=i.strategy_id THEN t.amount_cents "
            "WHEN t.destination=i.strategy_id THEN -t.amount_cents END),0) FROM transfers t "
            "WHERE t.transfer_id GLOB 'shared-tax:'||i.security||':'||i.day||':*')>0) LIMIT 1",
            (strategy,today),
        ).fetchone() is not None

    def retire_strategy(self, strategy_id: str, reason: str) -> int:
        """Retire a strategy that holds nothing: its cash goes back to the cash no strategy owns.

        Refused while it has shares, an order not DONE, a fill awaiting its final fee, or a dividend/bonus not
        settled. Its empty rows go back to UNASSIGNED. The row stays (intents reference it) with zero cash, and the
        audit row `retire:<id>` marks it retired: it can no longer order or receive transfers. Idempotent.
        Returns the cents handed back (0 when already retired)."""
        if not strategy_id or strategy_id == OPERATOR or not reason:
            raise ValueError("explicit strategy id and reason required")
        with self._transaction() as db:
            self._control(db)
            acct = db.execute("SELECT cash_cents FROM strategies WHERE strategy_id=?", (strategy_id,)).fetchone()
            if acct is None:
                raise AccountBlocked("unknown strategy")
            if self._retired(db, strategy_id):
                return 0
            if any(r["quantity"] or r["blocked"] or
                   (r["position_mode"] == "exclusive" and r["account_sellable"])
                   for r in self._strategy_position_rows(db, strategy_id)):
                raise AccountBlocked("strategy still holds shares or a blocked security")
            if db.execute("SELECT 1 FROM intents i LEFT JOIN fee_accounting f ON f.intent_id=i.intent_id "
                          "WHERE i.strategy_id=? AND (i.state!='DONE' OR (i.filled>0 AND f.final_cents IS NULL))",
                          (strategy_id,)).fetchone():
                raise AccountBlocked("strategy has an order in flight or a fee not final")
            if (any(r["state"] in ("OPEN","MANUAL") or r["cash_state"]=="RECEIVABLE"
                    for r in self._strategy_corporate_rows(db,strategy_id))
                    or db.execute("SELECT 1 FROM corporate_actions e JOIN strategy_positions p USING(security) "
                                  "WHERE e.owner='__SHARED__' AND e.state='MANUAL' AND p.strategy_id=?",
                                  (strategy_id,)).fetchone()):
                raise AccountBlocked("strategy has a dividend or bonus not settled")
            if self._has_unconfirmed_stock_tax(db,strategy_id):
                raise AccountBlocked("strategy has same-day stock sales or unconfirmed shared dividend tax")
            db.execute("UPDATE instruments SET owner='UNASSIGNED' WHERE owner=? AND position_mode='exclusive'", (strategy_id,))
            db.execute("DELETE FROM strategy_positions WHERE strategy_id=?", (strategy_id,))
            db.execute("UPDATE strategies SET cash_cents=0 WHERE strategy_id=?", (strategy_id,))
            db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                       ("retire:" + strategy_id, strategy_id, "UNALLOCATED", acct["cash_cents"], reason, time.time()))
            return acct["cash_cents"]

    def view(self, strategy: str) -> dict:
        """Read a consistent strategy-only account, never broker-wide cash."""
        with self.read_only() as db:
            control = self._control(db)
            acct = db.execute("SELECT * FROM strategies WHERE strategy_id=?",(strategy,)).fetchone()
            if not acct:
                if strategy != OPERATOR:
                    raise AccountBlocked("unknown strategy")
                # The operator's first order initializes its zero-cash account.
                acct = {"asset_type": "STOCK", "position_mode": "exclusive", "cash_cents": 0}
            held = db.execute("SELECT COALESCE(SUM(remaining_reserve),0) FROM intents WHERE strategy_id=? AND state!='DONE'",(strategy,)).fetchone()[0]
            uncleared_sales = self._unsettled_sale_proceeds(db, strategy)
            sale_fees = self._sale_fee_reserve(db, strategy)
            buy_fees = self._buy_fee_reserve(db, strategy)
            has_corporate_actions = self._has_table(db, "corporate_actions")
            positions = []
            for r in self._strategy_position_rows(db, strategy):
                shared = r["position_mode"] == "shared"
                busy = shared and self._security_execution_pending(db, r["security"])
                unavailable = shared and (r["blocked"] or (
                    r["asset_type"] == "STOCK" and has_corporate_actions
                    and self._shared_stock_action_pending(db, r["security"])
                ))
                positions.append({
                    "security":r["security"],"quantity":r["quantity"],
                    "sellable":0 if busy or unavailable else min(r["quantity"],r["account_sellable"]),
                    "blocked":bool(r["blocked"]),"position_mode":r["position_mode"],
                    "account_quantity":r["account_quantity"],"account_sellable":r["account_sellable"],
                    "symbol_busy":busy,
                    "cost_amount":amount(r["cost_cents"]) if r["cost_cents"] is not None else None,
                    "average_cost":str((Decimal(r["cost_cents"])/100/r["quantity"]).quantize(Decimal("0.000001")))
                        if r["cost_cents"] is not None and r["quantity"] else None,
                })
            # Recent and unsettled corporate actions: cash already credited is part of accounting_cash; a
            # receivable is not spendable until confirmed. Strategies must not book these dividends again.
            since = datetime.fromtimestamp(time.time() - 30 * 86400, ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
            corporate_rows = (self._strategy_corporate_rows(db, strategy)
                              if has_corporate_actions else [])
            actions = [{"event_id":r["event_id"],"security":r["security"],"ex_date":r["ex_date"],
                        "record_date":r["record_date"],"entitled_qty":r["entitled_qty"],
                        "cash_per_share":r["cash_per_share"],"cash":amount(r["cash_cents"]),"cash_state":r["cash_state"],
                        "shares_expected":r["shares_expected"],"shares_booked":r["shares_booked"],"state":r["state"]}
                       for r in corporate_rows if r["ex_date"]>=since or r["state"] in ("OPEN","MANUAL")]
            receivable = sum(r["cash_cents"] for r in corporate_rows
                             if r["state"] == "OPEN" and r["cash_state"] == "RECEIVABLE")
            return {
                "corporate_actions":actions,"dividend_receivable":amount(receivable),
                "strategy_id":strategy,"asset_type":acct["asset_type"],"position_mode":acct["position_mode"],
                "accounting_cash":amount(acct["cash_cents"]),
                "reserved_cash":amount(held + sale_fees + buy_fees),
                "reserved_sale_fees":amount(sale_fees),
                "reserved_buy_fees":amount(buy_fees),
                "unsettled_sale_proceeds":amount(uncleared_sales),
                "available_cash":amount(max(0,acct["cash_cents"]-held-uncleared_sales-sale_fees-buy_fees)),
                "positions":positions,"broker_account_verified":True,
                "broker_observation_at":control["observed_at"],
                "blocked":bool(control["blocked"]),
                "trading_enabled":bool(control["trading_enabled"]),
            }

    def owned_order_identities(self, strategy: str) -> tuple[dict, ...]:
        """Identity scope for authoritative order/trade query filtering."""
        with self.read_only() as db:
            if not db.execute("SELECT 1 FROM strategies WHERE strategy_id=?", (strategy,)).fetchone():
                raise AccountBlocked("unknown strategy")
            identities = []
            for row in db.execute(
                "SELECT intent_id,request_id,order_remark,security,side,day,quantity,state,request_body "
                "FROM intents WHERE strategy_id=?", (strategy,),
            ):
                identity = dict(row)
                body = json.loads(identity.pop("request_body"))
                identity["local_rejection"] = body.get("local_rejection") if isinstance(body, dict) else None
                identity["submission"] = body.get("submission") if isinstance(body, dict) else None
                identity["broker_children"] = [dict(child) for child in db.execute(
                    "SELECT trade_day,exchange,broker_order_id FROM children WHERE intent_id=?",
                    (row["intent_id"],),
                )]
                identity["recorded_fills"] = [dict(fill) for fill in db.execute(
                    "SELECT trade_day,exchange,broker_order_id,broker_trade_id,quantity,amount_cents "
                    "FROM fills WHERE intent_id=?", (row["intent_id"],),
                )]
                identities.append(identity)
            return tuple(identities)

    def owns_order_remark(self, strategy: str, remark: str) -> bool:
        """True when this strategy created an order carrying exactly this remark (used to scope event streams)."""
        if not remark:
            return False
        with self.read_only() as db:
            return db.execute("SELECT 1 FROM intents WHERE strategy_id=? AND order_remark=? LIMIT 1",
                              (strategy, remark)).fetchone() is not None

    def pending_intents(self, strategy: str) -> list[dict]:
        """Durable recovery cursor; also covers UNKNOWN without an order ID."""
        with self.read_only() as db:
            if not db.execute("SELECT 1 FROM strategies WHERE strategy_id=?", (strategy,)).fetchone():
                raise AccountBlocked("unknown strategy")
            # Apply the legacy fee defaults on read without backfilling accounting rows.
            fees = self._fee_accounting_source(db)
            confirmed = ("CASE WHEN f.intent_id IS NULL THEN (i.state='DONE' AND i.filled=0) "
                         "ELSE f.final_cents IS NOT NULL END")
            return [dict(row) for row in db.execute(
                "SELECT i.intent_id,i.request_id,i.security,i.side,i.day,i.state, "
                "(i.state NOT IN ('DONE','SELL_SETTLEMENT_PENDING')) AS execution_pending, "
                f"({confirmed}) AS fees_confirmed FROM intents i "
                f"LEFT JOIN {fees} f ON f.intent_id=i.intent_id "
                f"WHERE i.strategy_id=? AND (i.state!='DONE' OR NOT ({confirmed})) "
                "ORDER BY i.created_at,i.intent_id",
                (strategy,),
            )]

    def has_pending_intents(self) -> bool:
        with self.read_only() as db:
            fees = self._fee_accounting_source(db)
            return bool(db.execute(
                f"SELECT 1 FROM intents i LEFT JOIN {fees} f ON f.intent_id=i.intent_id "
                "WHERE i.state!='DONE' OR (f.final_cents IS NULL AND (f.intent_id IS NOT NULL OR i.filled!=0)) "
                "LIMIT 1").fetchone())

    def has_pending_execution(self) -> bool:
        """Fee-only terminal sales cannot hide a still-working broker order."""
        with self.read_only() as db:
            return bool(db.execute(
                "SELECT 1 FROM intents WHERE state NOT IN ('DONE','SELL_SETTLEMENT_PENDING') LIMIT 1"
            ).fetchone())

    def simulation_replacement_review(self, strategy: str, day: str) -> list[dict]:
        """Read recorded fills of both orders without inferring a cancel from a missing native row."""
        with self.read_only() as db:
            rows = db.execute(
                "SELECT * FROM intents WHERE strategy_id=? AND day=? AND request_id LIKE ? ORDER BY created_at",
                (strategy, day, SIM_REPLACEMENT_PREFIX + "%"),
            ).fetchall()
            reviews = []
            for replacement in rows:
                original_id = replacement["request_id"][len(SIM_REPLACEMENT_PREFIX):]
                body = json.loads(replacement["request_body"])
                if body.get("local_rejection"):
                    continue
                if body.get("simulation_replaces") != original_id:
                    raise AccountBlocked("replacement archive is missing its original identity")
                original = self._intent(db, original_id)
                if any(original[k] != replacement[k] for k in ("strategy_id", "day", "security", "side")):
                    raise AccountBlocked("replacement archive identity does not match the original")
                original_state = original["state"]
                initial_fill = body.get("original_filled_at_replacement")
                if initial_fill is not None and not 0 <= initial_fill <= original["filled"]:
                    raise AccountBlocked("replacement archive has inconsistent original fill totals")
                reviews.append({
                    "original_intent_id": original_id, "replacement_intent_id": replacement["intent_id"],
                    "security": original["security"], "side": original["side"],
                    "original_quantity": original["quantity"],
                    "original_filled": original["filled"], "replacement_filled": replacement["filled"],
                    "late_original_filled": None if initial_fill is None else original["filled"] - initial_fill,
                    "confirmed_excess": (max(0, original["filled"] + replacement["filled"] - original["quantity"])
                                         if original_state == replacement["state"] == "DONE" else None),
                    "original_state": original_state, "replacement_state": replacement["state"],
                    "original_execution": ("FILLED" if original["filled"] else
                                           "NO_FILL" if original_state == "DONE" else "UNRESOLVED"),
                })
                correction = db.execute(
                    "SELECT intent_id,state,filled,quantity,day,request_body FROM intents WHERE strategy_id=? AND request_id=?",
                    (strategy, SIM_CORRECTION_PREFIX + original_id),
                ).fetchone()
                if correction:
                    status = dict(correction)
                    status["local_rejection"] = json.loads(status.pop("request_body")).get("local_rejection")
                    reviews[-1]["correction"] = status
            return reviews

    def intent_view(self, intent_id: str) -> dict:
        with self.read_only() as db:
            row=self._intent(db,intent_id)
            body = json.loads(row["request_body"])
            allow_replacement = isinstance(body, dict) and body.get("allow_timeout_replacement") is True
            original_price = None
            if allow_replacement:
                submission = body.get("submission")
                try:
                    economics = json.loads(submission) if isinstance(submission, str) else None
                except json.JSONDecodeError:
                    economics = None
                if isinstance(economics, list) and len(economics) >= 4 and isinstance(economics[3], str):
                    original_price = economics[3]
            fees = self._fee_accounting_source(db)
            fee = db.execute(f"SELECT * FROM {fees} WHERE intent_id=?", (intent_id,)).fetchone()
            if fee is None:
                done = row["state"] == "DONE"
                fee = {
                    "booked_cents": None if done and row["filled"] > 0 else 0,
                    "final_cents": 0 if done and row["filled"] == 0 else None,
                    "source_id": None,
                }
            return {"intent_id":row["intent_id"],"strategy_id":row["strategy_id"],
                    "request_id":row["request_id"],"security":row["security"],
                    "original_limit_price":original_price,
                    "state":row["state"],"side":row["side"],"quantity":row["quantity"],
                    "filled":row["filled"],"remaining_reserve":amount(row["remaining_reserve"]),
                    "provisional_ack":row["provisional_ack"],
                    "order_remark":row["order_remark"],
                    "trade_day":row["day"],"fee_cap_cents":row["fee_cap_cents"],
                    "execution_pending":row['state'] not in ('DONE','SELL_SETTLEMENT_PENDING'),
                    "fees_confirmed":fee['final_cents'] is not None,
                    "fee_status":('CONFIRMED' if fee['final_cents'] is not None else
                                  'BUDGET_EXCEEDED' if fee['source_id'] is not None else
                                  'LEGACY_BOOKED_UNKNOWN' if fee['booked_cents'] is None else 'UNCONFIRMED'),
                    "booked_fee_cents":fee['booked_cents'],"final_fee_cents":fee['final_cents'],
                    "fee_source_id":fee['source_id'],
                    "cancel_requested_at":body.get("cancel_requested_at") if isinstance(body, dict) else None,
                    "allow_timeout_replacement":allow_replacement,
                    **({"simulation_replaces": body["simulation_replaces"]}
                       if isinstance(body, dict) and "simulation_replaces" in body else {}),
                    "local_rejection":body.get("local_rejection") if isinstance(body, dict) else None,
                    "children":[dict(k) for k in db.execute("SELECT trade_day,exchange,broker_order_id,quantity,status,reported_filled FROM children WHERE intent_id=? ORDER BY broker_order_id",(intent_id,))]}
