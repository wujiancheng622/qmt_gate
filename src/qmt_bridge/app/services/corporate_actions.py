"""Corporate actions (cash dividends, bonus/transferred shares, dividend tax) for the shared account ledger.

Design: docs/upgrade/corporate_actions_design.md. What *should* happen comes from QMT's ex-rights factors
(get_divid_factors: per share, indexed by ex-date); what *did* happen is the broker's positions and cash. Shares are
booked only when the broker shows them; cash is either credited on detection (`credit`) or held as a receivable
until an operator confirms it arrived (`receivable`, the default until a counter has been seen paying).

Pure helpers live here; the transactional methods are on SharedAccountLedger and use these.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
import json
import logging
import math
import sqlite3
import threading
import time
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

SCHEMA = """CREATE TABLE IF NOT EXISTS corporate_actions (
    event_id TEXT PRIMARY KEY, security TEXT NOT NULL, ex_date TEXT NOT NULL, record_date TEXT NOT NULL,
    owner TEXT NOT NULL, entitled_qty INTEGER NOT NULL,
    cash_per_share TEXT NOT NULL, bonus_per_share TEXT NOT NULL, gift_per_share TEXT NOT NULL,
    cash_cents INTEGER NOT NULL, cash_state TEXT NOT NULL,
    shares_expected TEXT NOT NULL, shares_booked INTEGER,
    state TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL, evidence TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL
)"""

# The day corporate actions started to be handled for this ledger. Events ex-dated earlier are history: their cash
# was already in the broker's cash when the ledger (or this feature) started, and booking them would count it twice.
META = """CREATE TABLE IF NOT EXISTS ca_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"""
START = "INSERT OR IGNORE INTO ca_meta VALUES('start_day', ?)"

CASH_MODES = ("credit", "receivable")
# Factors with an ex-date this many calendar days back are still picked up (a missed scan, a long holiday).
SCAN_LOOKBACK_DAYS = 15
# A security whose shares disagree with the broker is re-scanned at most this often.
FORCED_SCAN_SECONDS = 600
TAX_RATE_SHORT, TAX_RATE_MID = Decimal("0.20"), Decimal("0.10")
PENDING_RECORD_EXECUTION = "登记日及以前有未结束执行，不固定权益比例"
MANUAL_STOCK_RIGHTS = "共享股票存在特殊权益，需核对柜台凭证"


def per_share(value: object) -> Decimal:
    """QMT stores factors 1e-6 low (1.013 comes back as 1.012999, 1.007 as 1.006999): a value within 1.5e-6 of a
    5-decimal amount is that amount, anything else keeps 6 decimals (the finest precision announcements use)."""
    v = Decimal(str(value))
    if not v.is_finite() or v < 0:
        raise ValueError("invalid per-share factor")
    five = v.quantize(Decimal("0.00001"), rounding=ROUND_HALF_UP)
    if abs(v - five) <= Decimal("0.0000015"):
        return five.normalize()
    return v.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP).normalize()


def cash_cents(quantity: int, cash_per_share: Decimal) -> int:
    return int((Decimal(quantity) * cash_per_share * 100).to_integral_value(rounding=ROUND_HALF_UP))


def share_range(expected: Decimal) -> tuple[int, int]:
    """China Clearing hands out fractional bonus shares by its odd-lot rule: one account can get one more or less."""
    return math.floor(expected), math.ceil(expected)


def factor_events(data: dict, start: str, end: str) -> list[dict]:
    """Rows of QMT's /dividends answer ({columns, rows, index}) with start < ex_date <= end."""
    if not isinstance(data, dict):
        raise ValueError("invalid corporate-action factor response")
    columns, rows, index = (data.get(key) for key in ("columns", "rows", "index"))
    fields = ("interest", "stockBonus", "stockGift", "allotNum", "gugai")
    if (any(not isinstance(value, list) for value in (columns, rows, index))
            or len(rows) != len(index) or ("count" in data and data["count"] != len(rows))
            or (rows and not all(columns.count(field) == 1 for field in fields))):
        raise ValueError("incomplete corporate-action factor response")
    events = []
    dates = set()
    for ex_date, row in zip(index, rows):
        ex_date = str(ex_date)
        if (len(ex_date) != 8 or not ex_date.isascii() or not ex_date.isdigit()
                or ex_date in dates or not isinstance(row, list) or len(row) != len(columns)):
            raise ValueError("unusable or duplicate corporate-action factor row")
        datetime.strptime(ex_date, "%Y%m%d")
        dates.add(ex_date)
        if not start < ex_date <= end:
            continue
        f = dict(zip(columns, row))
        reform = Decimal(str(f["gugai"]))
        if not reform.is_finite():
            raise ValueError("invalid share reform factor")
        events.append({
            "ex_date": ex_date,
            "cash": per_share(f["interest"]), "bonus": per_share(f["stockBonus"]),
            "gift": per_share(f["stockGift"]), "allot": per_share(f["allotNum"]), "gugai": reform,
        })
    return sorted(events, key=lambda event:event["ex_date"])


def record_date_for(ex_date: str, trading_days: list[str]) -> str:
    """A-share stocks and exchange ETFs: the ex-date is the trading day after the record date."""
    earlier = [d for d in trading_days if d < ex_date]
    if ex_date not in trading_days or not earlier:
        raise ValueError("trading calendar does not cover the ex-date and record date")
    return max(earlier)


def _add_months(day: date, months: int) -> date:
    month = day.month - 1 + months
    year, month = day.year + month // 12, month % 12 + 1
    for last in (31, 30, 29, 28):
        try:
            return date(year, month, min(day.day, last))
        except ValueError:
            continue
    raise ValueError("bad date")


def tax_rate(acquired: str, sold: str) -> Decimal:
    """Differentiated dividend tax (Caishui [2015] 101): holding period runs from acquisition to the day before
    the sale settles; up to 1 month 20%, up to 1 year 10%, longer exempt."""
    start = datetime.strptime(acquired, "%Y%m%d").date()
    end = datetime.strptime(sold, "%Y%m%d").date() - timedelta(days=1)
    if end < _add_months(start, 1):
        return TAX_RATE_SHORT
    if end < _add_months(start, 12):
        return TAX_RATE_MID
    return Decimal(0)


def build_seed_receipts(db: sqlite3.Connection, security: str) -> list[dict]:
    return [{**json.loads(row["reason"]), "strategy_id": row["destination"]} for row in db.execute(
        "SELECT destination,reason FROM transfers WHERE transfer_id GLOB ?", (f"build-seed:{security}:*",)
    )]


def dividend_tax_cents(db: sqlite3.Connection, intent: sqlite3.Row, *, account_day: bool = False) -> tuple[int, str]:
    """FIFO tax on the dividends the shares sold by `intent` collected while held, as the broker withholds it.

    Lots: shares held before the ledger's first fill of this security (opening holdings; their acquisition date is
    unknown, so the ledger's first trading day is used, which can only shorten the holding period and overstate the
    tax), BUY fills, and booked bonus shares (they keep the acquisition date of the shares they were paid on). Taxable
    income per share: cash dividend plus bonus shares at the 1-yuan face value; transferred shares (gift) are not
    taxed. Shared holdings use the broker's daily securities-account net quantities (account_day=True).
    Returns (cents, explanation)."""
    security = intent["security"]
    events = db.execute("SELECT * FROM corporate_actions WHERE security=? AND state!='REVERSED' ORDER BY ex_date",
                        (security,)).fetchall()
    if not any(Decimal(e["cash_per_share"]) or Decimal(e["bonus_per_share"]) for e in events):
        return 0, ""
    # Adopted shares (adopt_holding) are not fills, so they sit in the opening lot as if held since the first day,
    # but the user held them until then: an event recorded on or before that day was not the strategy's.
    adopted = max((datetime.fromtimestamp(r[0], ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d") for r in db.execute(
        "SELECT created_at FROM transfers WHERE transfer_id LIKE ?", (f"adopt:{security}:%",))), default="")
    # A voided order's fills (void_lost_orders) stay as history but never happened economically.
    fills = db.execute("SELECT f.trade_day,f.quantity,i.side,i.intent_id FROM fills f "
                       "JOIN intents i ON i.intent_id=f.intent_id WHERE i.security=? AND NOT EXISTS "
                       "(SELECT 1 FROM transfers t WHERE t.transfer_id='void-lost:'||i.intent_id) "
                       "ORDER BY f.trade_day,i.created_at,f.rowid", (security,)).fetchall()
    first_day = db.execute("SELECT MIN(day) FROM intents").fetchone()[0]
    held = db.execute("SELECT COALESCE(SUM(quantity),0) FROM strategy_positions WHERE security=?", (security,)).fetchone()[0]
    net_fills = sum(f["quantity"] if f["side"] == "BUY" else -f["quantity"] for f in fills)
    seeds = build_seed_receipts(db, security)
    opening = held - net_fills - sum(e["shares_booked"] or 0 for e in events) - sum(
        seed["receipt"]["quantity"] for seed in seeds
    )
    lots: list[list] = []   # [acquired, quantity, taxable income collected by these shares, in yuan]
    if opening > 0:
        lots.append([first_day, opening, Decimal(0)])
    if account_day:
        # 财税〔2012〕85号: only the account's net increase/decrease changes the FIFO lots.
        # Intraday buys and sells still remain separate fills in the strategy ledger.
        quantities = {}
        for fill in fills:
            day = fill["trade_day"]
            sign = 1 if fill["side"] == "BUY" else -1
            quantities[day] = quantities.get(day, 0) + sign * fill["quantity"]
        for seed in seeds:
            item = seed["receipt"]
            quantities[item["trade_day"]] = quantities.get(item["trade_day"], 0) + item["quantity"]
        timeline = [(day, 2 if qty > 0 else 1, {"quantity":abs(qty)})
                    for day,qty in quantities.items() if qty]
    else:
        timeline = [(f["trade_day"], 1 if f["side"] == "SELL" else 2, f) for f in fills]
        timeline.extend((seed["receipt"]["trade_day"], 2, seed["receipt"]) for seed in seeds)
    timeline += [(e["record_date"], 3, e) for e in events]
    tax = Decimal(0)
    parts = []
    for day, kind, item in sorted(timeline, key=lambda t: (t[0], t[1])):
        if kind == 2:
            lots.append([day, item["quantity"], Decimal(0)])
        elif kind == 3:
            # Taxable only if a strategy got it: not the user's (NOT_OWNED), not declared unpaid, and not from
            # before an adoption unless a human restated the entitlement (source MANUAL).
            got = item["cash_state"] not in ("NOT_OWNED", "NOT_PAID") and (
                item["source"] == "MANUAL" or item["record_date"] > adopted)
            extra = item["shares_booked"] or 0
            if item["owner"] == "__SHARED__":
                cash = Decimal(item["cash_per_share"]) if item["cash_state"] in ("RECEIVABLE", "CREDITED") else Decimal(0)
                bonus = Decimal(item["bonus_per_share"]) if extra else Decimal(0)
                income = cash + bonus
            else:
                income = Decimal(item["cash_per_share"]) + Decimal(item["bonus_per_share"]) if got else Decimal(0)
            alive = sum(lot[1] for lot in lots)
            given = 0
            for lot in lots:
                lot[2] += Decimal(lot[1]) * income
                # Booked bonus shares join the lots they were paid on and keep their acquisition date.
                share = lot[1] * extra // alive if alive else 0
                lot[1] += share
                given += share
            if lots:
                lots[0][1] += extra - given
        else:
            remaining = item["quantity"]
            mine = day == intent["day"] if account_day else item["intent_id"] == intent["intent_id"]
            while remaining > 0 and lots:
                lot = lots[0]
                used = min(remaining, lot[1])
                income = lot[2] * used / lot[1]
                if mine and income > 0:
                    rate = tax_rate(lot[0], day)
                    if rate:
                        tax += income * rate
                        parts.append(f"{used}股（{lot[0]}取得）分红所得{income.quantize(Decimal('0.01'))}元×{rate}")
                lot[1] -= used
                lot[2] -= income
                remaining -= used
                if lot[1] == 0:
                    lots.pop(0)
    cents = int((tax * 100).to_integral_value(rounding=ROUND_HALF_UP))
    return cents, "；".join(parts)


# Per ledger: (day, completed, last attempt) of the daily scan; forced scans per (ledger, security).
_SCANNED: dict[str, tuple[str, bool, float]] = {}
_FORCED: dict[tuple[str, str], float] = {}
_VERIFIED: dict[tuple[str, str], str] = {}
_SCAN_LOCK = threading.Lock()


def scan(ledger, broker, today: str, *, cash_mode: str, only: list[str] | None = None,
         force: bool = False) -> list[dict]:
    """Read QMT factors for the ledger's candidate securities and record new events (idempotent).

    `broker` needs get_divid_factors(code) -> {columns, rows, index} and get_trading_calendar(market, start, end).
    Without `only`, runs once per day per ledger (a failed run is retried at most every 10 minutes; `force` runs
    anyway); with `only`, each listed security at most every 10 minutes. A failed query is logged and skipped:
    corporate-action detection never blocks trading by itself."""
    key = str(ledger.path)
    now = time.time()
    with _SCAN_LOCK:
        if only is None:
            day, done, tried = _SCANNED.get(key, ("", False, 0.0))
            if not force and day == today and (done or now - tried < FORCED_SCAN_SECONDS):
                return []
            _SCANNED[key] = (today, False, now)
            securities = ledger.corporate_action_candidates(_days_before(today, SCAN_LOOKBACK_DAYS + 5))
        else:
            securities = [s for s in only if now - _FORCED.get((key, s), 0) >= FORCED_SCAN_SECONDS]
            for s in securities:
                _FORCED[(key, s)] = now
    if not securities:
        if only is None:
            _SCANNED[key] = (today, True, now)
        return []
    start = _days_before(today, SCAN_LOOKBACK_DAYS)
    try:
        calendar = [str(d) for d in broker.get_trading_calendar("SH", _days_before(today, SCAN_LOOKBACK_DAYS + 20), today)]
    except Exception as exc:
        logger.warning("corporate-action scan: trading calendar unavailable: %s", exc)
        return []
    recorded, failed = [], False
    for security in securities:
        try:
            events = factor_events(broker.get_divid_factors(security), start, today)
        except Exception as exc:
            logger.warning("corporate-action scan: factors for %s unavailable: %s", security, exc)
            failed = True
            continue
        try:
            recorded.extend(_record_factors(ledger, security, events, calendar, cash_mode))
        except Exception as exc:
            logger.warning("corporate-action scan: factors for %s not recorded: %s", security, exc)
            failed = True
        else:
            with _SCAN_LOCK:
                _VERIFIED[(key, security)] = today
    if only is None and not failed:
        with _SCAN_LOCK:
            _SCANNED[key] = (today, True, now)
    return recorded


def _record_factors(ledger, security, events, calendar, cash_mode):
    recorded = []
    for event in events:
        ex_date = event["ex_date"]
        record_date = record_date_for(ex_date, calendar)
        evidence = (f"QMT get_divid_factors {security} 除权日{ex_date}: 每股现金{event['cash']} "
                    f"送股{event['bonus']} 转增{event['gift']} 配股{event['allot']} 股改{event['gugai']}")
        row = ledger.record_corporate_action(
            security, ex_date, record_date, event["cash"], event["bonus"], event["gift"],
            allot=event["allot"], gugai=event["gugai"], source="QMT_FACTOR", evidence=evidence, cash_mode=cash_mode)
        if row is not None:
            recorded.append(row)
    return recorded


def confirm_stock_factors(ledger, broker, security: str, today: str, *, cash_mode: str) -> None:
    """Check the stock before sending a shared order, independently of the daily scan's cooldown."""
    key = str(ledger.path), security
    with _SCAN_LOCK:
        current = _VERIFIED.get(key) == today
    if current and not ledger.pending_shared_stock_entitlement(security):
        return
    start = _days_before(today, SCAN_LOOKBACK_DAYS)
    events = factor_events(broker.get_divid_factors(security), start, today)
    if events:
        calendar = broker.get_trading_calendar("SH", _days_before(start, 20), today)
        if not isinstance(calendar, list) or today not in calendar:
            raise ValueError("trading calendar does not cover shared stock corporate-action verification")
        _record_factors(ledger, security, events, calendar, cash_mode)
    with _SCAN_LOCK:
        _VERIFIED[key] = today


def _days_before(day: str, days: int) -> str:
    return (datetime.strptime(day, "%Y%m%d") - timedelta(days=days)).strftime("%Y%m%d")
