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
from typing import Iterator
from datetime import datetime
from zoneinfo import ZoneInfo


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
    def _transaction(self, *, initializing: bool = False) -> Iterator[sqlite3.Connection]:
        # Only initialize() may create a database. Reads/updates must not turn
        # a typo, removed file or changed account configuration into an empty DB.
        try:
            db = sqlite3.connect(self.path.resolve().as_uri() + "?mode=rw",
                                 uri=True, timeout=8, isolation_level=None)
        except sqlite3.OperationalError as exc:
            raise AccountBlocked("shared account ledger is unavailable") from exc
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=8000")
        try:
            db.execute("BEGIN IMMEDIATE")
            if not initializing:
                self._control(db)
                self._ensure_fee_schema(db)
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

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
            key and key != "UNASSIGNED" and type(value) is int and value >= 0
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
                        asset_type TEXT NOT NULL CHECK(asset_type IN ('STOCK','ETF'))
                    );
                    CREATE TABLE instruments (
                        security TEXT PRIMARY KEY, asset_type TEXT NOT NULL,
                        owner TEXT NOT NULL, quantity INTEGER NOT NULL,
                        sellable INTEGER NOT NULL, blocked INTEGER NOT NULL DEFAULT 0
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
                        PRIMARY KEY(trade_day,exchange,broker_order_id,broker_trade_id)
                    );
                    CREATE TABLE transfers (
                        transfer_id TEXT PRIMARY KEY, source TEXT NOT NULL,
                        destination TEXT NOT NULL, amount_cents INTEGER NOT NULL,
                        reason TEXT NOT NULL, created_at REAL NOT NULL
                    );
                """)
                db.execute("INSERT INTO control VALUES(1,?,?,?,?,?,?)", (
                    self.broker_account, broker_available_cents, broker_available_cents,
                    observed_at, 0, int(trading_enabled),
                ))
                for name, capital in allocations.items():
                    kind = "STOCK" if name == "policy" else "ETF"
                    db.execute("INSERT INTO strategies VALUES(?,?,?)", (name, capital, kind))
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
                        if kind != h.asset_type:
                            raise AccountBlocked("opening holding asset kind conflicts with strategy")
                    seen.add(h.security)
                    db.execute("INSERT INTO instruments(security,asset_type,owner,quantity,sellable) VALUES(?,?,?,?,?)",
                               (h.security, h.asset_type, h.owner, h.quantity, h.sellable))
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
        db.execute("""CREATE TABLE IF NOT EXISTS fee_accounting (
            intent_id TEXT PRIMARY KEY REFERENCES intents(intent_id),
            booked_cents INTEGER, final_cents INTEGER,
            source_id TEXT, source_key TEXT UNIQUE, receipt_json TEXT, booking_source TEXT
        )""")
        db.execute("""INSERT OR IGNORE INTO fee_accounting(intent_id,booked_cents,final_cents)
            SELECT intent_id,CASE WHEN state='DONE' AND filled>0 THEN NULL ELSE 0 END,
                CASE WHEN state='DONE' AND filled=0 THEN 0 ELSE NULL END FROM intents""")

    @staticmethod
    def _observation_token(db: sqlite3.Connection) -> tuple:
        """An optimistic read guard, not a broker timestamp or file signature.

        Broker reads happen outside SQLite transactions. Compare the local
        state before/after that read so a concurrently settled fill cannot make
        an old balance look fresh or an old position look like external damage.
        No schema change or extra worker is needed for the small local ledger.
        """
        return tuple(tuple(tuple(row) for row in db.execute(query)) for query in (
            "SELECT * FROM control ORDER BY id",
            "SELECT strategy_id,cash_cents,asset_type FROM strategies ORDER BY strategy_id",
            "SELECT security,owner,quantity,sellable,blocked FROM instruments ORDER BY security",
            "SELECT intent_id,state,filled,remaining_reserve,send_done,child_set_verified "
            "FROM intents ORDER BY intent_id",
            "SELECT COUNT(*),COALESCE(MAX(rowid),0) FROM fills",
            "SELECT * FROM fee_accounting ORDER BY intent_id",
        ))

    def observation_token(self) -> tuple:
        with self._transaction() as db:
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
        with self._transaction() as db:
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
        for intent in db.execute(
                "SELECT i.intent_id,i.fee_cap_cents,f.booked_cents FROM intents i "
                "JOIN fee_accounting f ON f.intent_id=i.intent_id WHERE i.strategy_id=? "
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

    def register_security(self, security: str, asset_type: str, owner: str) -> None:
        """Preapprove a verified instrument, never infer asset class from ticker.

        Usage convention (user's decision, 2026-10-20): one security belongs to exactly one strategy, and the user
        guarantees by hand that a stock strategy and an ETF strategy never trade the same security. Two strategies
        wanting the same security is therefore not a supported case; it is simply refused at order time (the owner
        check in reserve()), with no extra handling."""
        if not security or asset_type not in ("STOCK", "ETF"):
            raise ValueError("verified security and asset class required")
        with self._transaction() as db:
            self._control(db)
            kind = db.execute("SELECT asset_type FROM strategies WHERE strategy_id=?", (owner,)).fetchone()
            if kind is None or kind[0] != asset_type:
                raise AccountBlocked("strategy cannot own this asset class")
            old = db.execute("SELECT owner,asset_type FROM instruments WHERE security=?", (security,)).fetchone()
            if old:
                if (old["owner"], old["asset_type"]) != (owner, asset_type):
                    raise AccountBlocked("security already reserved by another owner")
                return
            db.execute("INSERT INTO instruments VALUES(?,?,?,?,?,0)", (security, asset_type, owner, 0, 0))

    def expire_past_day_order(self, intent_id: str, evidence: str, broker_positions: list[dict], today: str) -> dict:
        """Close an order of an earlier trading day that never reached a terminal status here.

        A-share orders live one day; the simulated counter no longer reports a previous day's orders, so such an
        intent can stay ACTIVE forever (e.g. 4482, placed after the close on 2026-10-15). Allowed only with zero
        fills, every child from before `today`, the broker's position equal to the ledger's for the security, and
        written evidence. Children are marked 54 and the intent settles with no fee, releasing its reserve."""
        if not evidence or len(evidence.strip()) < 20 or len(today) != 8 or not today.isdigit():
            raise ValueError("written evidence and today's trade day required")
        actual: dict[str, int] = {}
        for row in broker_positions:
            actual[str(row["stock_code"])] = actual.get(str(row["stock_code"]), 0) + int(row["volume"])
        with self._transaction() as db:
            intent = self._intent(db, intent_id)
            if intent["state"] == "DONE" or intent["filled"]:
                raise AccountBlocked("only an unfinished order without fills can expire")
            if db.execute("SELECT 1 FROM fills WHERE intent_id=?", (intent_id,)).fetchone():
                raise AccountBlocked("order has fills")
            children = db.execute("SELECT * FROM children WHERE intent_id=?", (intent_id,)).fetchall()
            if not children or any(c["trade_day"] >= today or c["reported_filled"] for c in children):
                raise AccountBlocked("only orders of an earlier trading day with nothing reported filled can expire")
            held = db.execute("SELECT quantity FROM instruments WHERE security=?", (intent["security"],)).fetchone()
            if held is None or actual.get(intent["security"], 0) != held["quantity"]:
                raise AccountBlocked("broker position differs from the ledger; the order may have traded")
            db.execute("UPDATE children SET status=54 WHERE intent_id=? AND status NOT IN (53,54,56,57)", (intent_id,))
            db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                       ("expire:" + intent_id, intent["strategy_id"], intent["strategy_id"], 0, evidence.strip(), time.time()))
            reserve = intent["remaining_reserve"]
            self._settle_fee(db, intent_id, 0)
            return {"intent_id": intent_id, "security": intent["security"], "released_reserve_cents": reserve}

    def reassign_security(self, security: str, owner: str, reason: str) -> bool:
        """Move an emptied security to another strategy of the same asset class (e.g. test leftovers to etf_r5).

        Only when the current owner holds none of it and nothing about it is in flight, so no shares or cash move.
        Audited in `transfers` with amount 0. Idempotent: already owned by `owner` returns False."""
        if not security or not owner or not reason:
            raise ValueError("security, new owner and reason required")
        with self._transaction() as db:
            self._control(db)
            row = db.execute("SELECT * FROM instruments WHERE security=?", (security,)).fetchone()
            if row is None:
                raise AccountBlocked("security not registered")
            if row["owner"] == owner:
                return False
            kind = db.execute("SELECT asset_type FROM strategies WHERE strategy_id=?", (owner,)).fetchone()
            if kind is None or kind[0] != row["asset_type"]:
                raise AccountBlocked("strategy cannot own this asset class")
            if row["quantity"] or row["sellable"] or row["blocked"]:
                raise AccountBlocked("only an empty, unblocked security can change owner")
            if db.execute("SELECT 1 FROM intents WHERE security=? AND state!='DONE'", (security,)).fetchone():
                raise AccountBlocked("security has orders in flight")
            db.execute("UPDATE instruments SET owner=? WHERE security=?", (owner, security))
            db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                       ("reassign:%s:%s" % (security, time.time_ns()), row["owner"], owner, 0, reason, time.time()))
            return True

    def reserve(
        self, strategy: str, request_id: str, security: str, side: str,
        quantity: int, price_cap_cents: int, fee_cap_cents: int,
        *, intent_id: str, trade_day: str, freshness_seconds: float = 30,
        order_remark: str = "",
        submission: str | None = None,
    ) -> str:
        """Atomic admission and reservation; repeated request never resubmits."""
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
            # Different strategies and securities may trade concurrently while
            # each intent's own cash/shares remain reserved. UNKNOWN is not a
            # license to re-send the same security under another request ID.
            pending_orders = db.execute("SELECT * FROM intents WHERE security=? AND state!='DONE' "
                                        "AND state!='SELL_SETTLEMENT_PENDING'", (security,)).fetchall()
            if any(not (side == 'SELL' and row['strategy_id'] == strategy
                        and self._closed_buy_execution(db, row)) for row in pending_orders):
                raise AccountBlocked("another unsettled intent owns this security")
            acct = db.execute("SELECT * FROM strategies WHERE strategy_id=?", (strategy,)).fetchone()
            position = db.execute("SELECT * FROM instruments WHERE security=?", (security,)).fetchone()
            if (not acct or not position or position["owner"] != strategy
                    or position["asset_type"] != acct["asset_type"] or position["blocked"]):
                raise AccountBlocked("instrument is unowned or belongs to another strategy")
            reserve = 0
            if side == "BUY":
                reserve = quantity * price_cap_cents + fee_cap_cents
                pending = db.execute("SELECT COALESCE(SUM(remaining_reserve),0) FROM intents WHERE strategy_id=?",
                                     (strategy,)).fetchone()[0]
                uncleared_sales = self._unsettled_sale_proceeds(db, strategy)
                sale_fees = self._sale_fee_reserve(db, strategy)
                buy_fees = self._buy_fee_reserve(db, strategy)
                if reserve > min(acct["cash_cents"] - pending - uncleared_sales - sale_fees - buy_fees,
                                 ctrl["headroom"], ctrl["broker_available"]):
                    raise AccountBlocked("strategy or global broker cash insufficient")
                db.execute("UPDATE control SET headroom=headroom-? WHERE id=1", (reserve,))
            else:
                if quantity > position["sellable"] or quantity > position["quantity"]:
                    raise AccountBlocked("strategy sellable shares insufficient")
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

    def claim_dispatch(self, intent_id: str) -> bool:
        """Durably mark the one and only send attempt before calling a broker."""
        with self._transaction() as db:
            ctrl = self._control(db)
            intent = self._intent(db, intent_id)
            if intent["state"] != "PREPARED":
                return False
            security = db.execute("SELECT owner,blocked FROM instruments WHERE security=?",
                                  (intent["security"],)).fetchone()
            if (not ctrl["trading_enabled"] or ctrl["blocked"]
                    or time.time() - ctrl["observed_at"] > 30
                    or not security or security["blocked"]
                    or security["owner"] != intent["strategy_id"]):
                raise AccountBlocked("account or instrument no longer permits dispatch")
            if intent['side'] == 'BUY':
                cash = db.execute('SELECT cash_cents FROM strategies WHERE strategy_id=?',
                                  (intent['strategy_id'],)).fetchone()[0]
                held = db.execute('SELECT COALESCE(SUM(remaining_reserve),0) FROM intents WHERE strategy_id=?',
                                  (intent['strategy_id'],)).fetchone()[0]
                if cash < held + self._unsettled_sale_proceeds(db, intent['strategy_id']) + self._sale_fee_reserve(db, intent['strategy_id']) + self._buy_fee_reserve(db, intent['strategy_id']):
                    raise AccountBlocked('strategy cash no longer backs prepared orders and fee budgets')
            return db.execute("UPDATE intents SET state='DISPATCHING' WHERE intent_id=? AND state='PREPARED'",
                              (intent_id,)).rowcount == 1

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

    def cancel_requested(self, strategy: str, intent_id: str) -> list[tuple[str, str, str]]:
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
        db.execute("UPDATE instruments SET quantity=quantity+? WHERE security=?",
                   (-sign*quantity, intent["security"]))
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
        with self._transaction() as db:
            self._intent(db, intent_id)
            return bool(db.execute(
                "SELECT 1 FROM fills WHERE intent_id=? AND event_json IS NULL UNION ALL "
                "SELECT 1 FROM children WHERE intent_id=? AND event_json IS NULL LIMIT 1",
                (intent_id,intent_id)).fetchone())

    def fill_gross_cents(self, intent_id: str) -> int:
        with self._transaction() as db:
            return db.execute("SELECT COALESCE(SUM(amount_cents),0) FROM fills WHERE intent_id=?", (intent_id,)).fetchone()[0]

    def fill_fee_summary(self, intent_id: str) -> tuple[Decimal, bool]:
        """Use durable deduplicated fees rather than a possibly incomplete fresh list."""
        with self._transaction() as db:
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
        with self._transaction() as db:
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
                        if (event.get("intent_id") != intent["intent_id"] or event.get("order_id") != child["broker_order_id"]
                                or event.get("order_status") != child["status"]
                                or event.get("order_volume") != child["quantity"]
                                or event.get("traded_volume") != child["reported_filled"]):
                            raise AccountBlocked("stored order replay material is inconsistent")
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

    def close_native_execution(self, intent_id: str, native_fee_cents: int) -> bool:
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
            db.execute("UPDATE fee_accounting SET booked_cents=?,booking_source='NATIVE_DEAL' WHERE intent_id=?",
                       (native_fee_cents,intent_id))
            db.execute("UPDATE intents SET state='DONE',remaining_reserve=0 WHERE intent_id=?", (intent_id,))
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
        with self._transaction() as db:
            self._control(db)
            if expected_token is not None and self._observation_token(db) != expected_token:
                raise AccountBlocked("local account changed during broker position observation; retry query")
            tracked = db.execute("SELECT * FROM instruments WHERE owner!='UNASSIGNED'").fetchall()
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
                    not (matched and row['strategy_id'] == r['owner']
                         and self._closed_buy_execution(db, row)) for row in pending)
            changed = [r["security"] for r in tracked
                       if (not pending_by_code[r["security"]]
                           and actual.get(r["security"], (0, 0))[0] != r["quantity"])]
            if changed:
                db.execute("UPDATE control SET blocked=1 WHERE id=1")
                db.executemany("UPDATE instruments SET blocked=1 WHERE security=?",
                               [(name,) for name in changed])
            else:
                for r in tracked:
                    if not pending_by_code[r["security"]]:
                        db.execute("UPDATE instruments SET sellable=? WHERE security=?",
                                   (actual.get(r["security"], (0, 0))[1], r["security"]))
        if changed:
            raise AccountBlocked("broker/strategy owned shares differ; manual reconciliation needed")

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
                    db.execute("UPDATE instruments SET quantity=quantity-? WHERE security=?", (qty, intent["security"]))
                else:
                    cash_delta = -(gross - fee)
                    db.execute("UPDATE instruments SET quantity=quantity+?,sellable=sellable+? WHERE security=?",
                               (qty, qty, intent["security"]))
                db.execute("UPDATE strategies SET cash_cents=cash_cents+? WHERE strategy_id=?",
                           (cash_delta, intent["strategy_id"]))
                db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)",
                           ("void-lost:" + intent_id, "COUNTER_LOST_ORDER", intent["strategy_id"], cash_delta,
                            evidence.strip(), time.time()))
                summary.append({"intent_id": intent_id, "strategy": intent["strategy_id"], "security": intent["security"],
                                "side": intent["side"], "quantity": qty, "cash_delta_cents": cash_delta})
            tracked = db.execute("SELECT * FROM instruments WHERE owner!='UNASSIGNED'").fetchall()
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

    def add_strategy(self, strategy_id: str, asset_type: str, cash_cents: int, reason: str) -> bool:
        """Allocate a new strategy's capital out of broker cash nobody owns yet.

        Idempotent for the same arguments. Other strategies are not touched, so
        pending orders elsewhere do not matter; the sum of all allocations must
        still fit inside the last observed broker cash. Audited in `transfers`.
        """
        if (not strategy_id or asset_type not in ("STOCK", "ETF") or not reason
                or type(cash_cents) is not int or cash_cents <= 0):
            raise ValueError("explicit strategy id, asset type, positive cash and reason required")
        with self._transaction() as db:
            ctrl = self._control(db)
            old = db.execute("SELECT asset_type FROM strategies WHERE strategy_id=?", (strategy_id,)).fetchone()
            if old:
                if old["asset_type"] != asset_type:
                    raise AccountBlocked("strategy already exists with another asset class")
                return False
            allocated = db.execute("SELECT COALESCE(SUM(cash_cents),0) FROM strategies").fetchone()[0]
            if allocated + cash_cents > ctrl["broker_available"]:
                raise AccountBlocked("allocation exceeds unallocated broker cash")
            db.execute("INSERT INTO strategies VALUES(?,?,?)", (strategy_id, cash_cents, asset_type))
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
            db.execute("UPDATE strategies SET cash_cents=cash_cents-? WHERE strategy_id=?", (amount_cents,source))
            db.execute("UPDATE strategies SET cash_cents=cash_cents+? WHERE strategy_id=?", (amount_cents,destination))
            db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?)", (transfer_id,source,destination,amount_cents,reason,time.time()))
            return True

    def view(self, strategy: str) -> dict:
        """Read a consistent strategy-only account, never broker-wide cash."""
        with self._transaction() as db:
            control = self._control(db)
            acct = db.execute("SELECT * FROM strategies WHERE strategy_id=?",(strategy,)).fetchone()
            if not acct:
                raise AccountBlocked("unknown strategy")
            held = db.execute("SELECT COALESCE(SUM(remaining_reserve),0) FROM intents WHERE strategy_id=? AND state!='DONE'",(strategy,)).fetchone()[0]
            uncleared_sales = self._unsettled_sale_proceeds(db, strategy)
            sale_fees = self._sale_fee_reserve(db, strategy)
            buy_fees = self._buy_fee_reserve(db, strategy)
            positions = [{"security":r["security"],"quantity":r["quantity"],"sellable":r["sellable"],"blocked":bool(r["blocked"])}
                         for r in db.execute("SELECT * FROM instruments WHERE owner=? ORDER BY security",(strategy,))]
            return {
                "strategy_id":strategy,"asset_type":acct["asset_type"],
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
        with self._transaction() as db:
            self._control(db)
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
        with self._transaction() as db:
            return db.execute("SELECT 1 FROM intents WHERE strategy_id=? AND order_remark=? LIMIT 1",
                              (strategy, remark)).fetchone() is not None

    def pending_intents(self, strategy: str) -> list[dict]:
        """Durable recovery cursor; also covers UNKNOWN without an order ID."""
        with self._transaction() as db:
            self._control(db)
            if not db.execute("SELECT 1 FROM strategies WHERE strategy_id=?", (strategy,)).fetchone():
                raise AccountBlocked("unknown strategy")
            return [dict(row) for row in db.execute(
                "SELECT i.intent_id,i.request_id,i.security,i.side,i.day,i.state, "
                "(i.state NOT IN ('DONE','SELL_SETTLEMENT_PENDING')) AS execution_pending, "
                "(f.final_cents IS NOT NULL) AS fees_confirmed FROM intents i "
                "JOIN fee_accounting f ON f.intent_id=i.intent_id "
                "WHERE i.strategy_id=? AND (i.state!='DONE' OR f.final_cents IS NULL) ORDER BY i.created_at,i.intent_id",
                (strategy,),
            )]

    def has_pending_intents(self) -> bool:
        with self._transaction() as db:
            self._control(db)
            return bool(db.execute("SELECT 1 FROM intents i JOIN fee_accounting f ON f.intent_id=i.intent_id "
                                   "WHERE i.state!='DONE' OR f.final_cents IS NULL LIMIT 1").fetchone())

    def has_pending_execution(self) -> bool:
        """Fee-only terminal sales cannot hide a still-working broker order."""
        with self._transaction() as db:
            self._control(db)
            return bool(db.execute(
                "SELECT 1 FROM intents WHERE state NOT IN ('DONE','SELL_SETTLEMENT_PENDING') LIMIT 1"
            ).fetchone())

    def intent_view(self, intent_id: str) -> dict:
        with self._transaction() as db:
            row=self._intent(db,intent_id)
            body = json.loads(row["request_body"])
            fee = db.execute('SELECT * FROM fee_accounting WHERE intent_id=?',(intent_id,)).fetchone()
            return {"intent_id":row["intent_id"],"strategy_id":row["strategy_id"],
                    "request_id":row["request_id"],"security":row["security"],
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
                    "local_rejection":body.get("local_rejection") if isinstance(body, dict) else None,
                    "children":[dict(k) for k in db.execute("SELECT trade_day,exchange,broker_order_id,quantity,status,reported_filled FROM children WHERE intent_id=? ORDER BY broker_order_id",(intent_id,))]}
