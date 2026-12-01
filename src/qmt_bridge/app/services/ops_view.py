"""Read-only views of the shared-account ledger for the operator page (/ops/).

Every function takes a connection from SharedAccountLedger.read_only() (mode=ro, deferred transaction), so nothing
here can write, lock out an order or create schema. Cash figures reuse the ledger's own reserve helpers, so a
strategy's numbers are the same ones it sees through GET /strategy-accounts/{id}. Broker data is passed in by the
caller; nothing here talks to QMT. Design: docs/analysis/gateway-dashboard-design-20261108.md.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
import sqlite3
import time
from zoneinfo import ZoneInfo

from .shared_account import SharedAccountLedger, amount

SH = ZoneInfo("Asia/Shanghai")
TERMINAL_CHILD = (53, 54, 56, 57)
UNSETTLED_SUBMIT = ("PREPARED", "DISPATCHING", "UNKNOWN")
# The original fill rows survive a counter rollback for audit purposes.
_NOT_VOIDED_FILL = "NOT EXISTS (SELECT 1 FROM transfers t WHERE t.transfer_id='void-lost:'||f.intent_id)"
_PRICE_PRECISION = Decimal("0.00000001")
_MAX_QUOTE_AGE_SECONDS = 10

STATE_LABEL = {
    "PREPARED": "已登记未发出", "DISPATCHING": "发送中", "UNKNOWN": "结果不确定", "ACTIVE": "柜台在途",
    "CANCEL_PENDING": "撤单中", "SELL_SETTLEMENT_PENDING": "卖出待结算", "DONE": "已了结",
}
CHILD_STATUS = {48: "未报", 49: "待报", 50: "已报", 51: "已报待撤", 52: "部成待撤", 53: "部撤", 54: "已撤",
                55: "部成", 56: "已成", 57: "废单", 255: "未知"}
FEE_STATUS = {"CONFIRMED": "已最终确认", "BUDGET_EXCEEDED": "超出预算，待核",
              "LEGACY_BOOKED_UNKNOWN": "旧记录，记账金额未知", "UNCONFIRMED": "未确认"}
TRANSFER_KIND = {"share-enable":"启用共享与成本基线","share-register":"登记共享 ETF","add-strategy": "新增策略拨款", "claim": "首次买入占用证券", "reassign": "证券改归属",
                 "adopt": "领养手动持仓", "free": "手工买入，空行放回无归属",
                 "op-fund": "策略外买入预支", "op-ret": "策略外买卖了结归还",
                 "usale": "卖出策略外持仓（借用，旧）", "usale-ret": "策略外持仓回款交还（旧）",
                 "expire": "隔日委托人工关闭", "void-lost": "柜台丢单冲回",
                 "ca-cash": "分红到账", "ca-reverse": "分红送转冲销", "retire": "策略清退，现金退回未分配"}
CA_CASH_STATE = {"RECEIVABLE": "应收未到账", "CREDITED": "已到账", "NOT_OWNED": "不属于该策略", "NOT_PAID": "未发放"}


def today() -> str:
    return datetime.now(SH).strftime("%Y%m%d")


def signed_amount(cents: int) -> str:
    # amount() renders nonnegative cents; a lost-order write-back can be negative.
    return amount(cents) if cents >= 0 else "-" + amount(-cents)


def sanitize(value):
    """Drop every account_id (broker rows and stored broker callbacks all carry one)."""
    if isinstance(value, dict):
        return {k: sanitize(v) for k, v in value.items() if k != "account_id"}
    if isinstance(value, list):
        return [sanitize(v) for v in value]
    return value


def _json(text):
    try:
        value = json.loads(text) if text else None
    except (TypeError, ValueError):
        return None
    return value


def _body(row) -> dict:
    body = _json(row["request_body"])
    return body if isinstance(body, dict) else {}


def _finite_decimal(value) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _market_price(value) -> Decimal | None:
    price = _finite_decimal(value)
    # Native doubles can carry tails on otherwise tick-aligned prices.
    if price is not None and price > 0:
        return price.quantize(_PRICE_PRECISION, rounding=ROUND_HALF_UP).normalize() or None
    return None


def _slippage(execution: Decimal | None, reference: Decimal | None, side: str,
              quantity: int) -> tuple[Decimal | None, Decimal | None]:
    if execution is None or reference is None or side not in ("BUY", "SELL"):
        return None, None
    adverse = execution - reference if side == "BUY" else reference - execution
    return (adverse / reference * 10000).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP), adverse * quantity


def _quote_slippage(quote: dict, execution: Decimal | None, side: str, quantity: int):
    tick_time = _finite_decimal(quote.get("tick_time"))
    dispatch_time = _finite_decimal(quote.get("dispatch_time"))
    age = (dispatch_time - tick_time if tick_time is not None and dispatch_time is not None
           and tick_time > 0 and dispatch_time > 0 else None)
    bid = _market_price(quote.get("bid1"))
    ask = _market_price(quote.get("ask1"))
    bid_volume = _finite_decimal(quote.get("bid1_volume"))
    ask_volume = _finite_decimal(quote.get("ask1_volume"))
    valid_bid = bid if bid_volume is not None and bid_volume > 0 else None
    valid_ask = ask if ask_volume is not None and ask_volume > 0 else None
    last = _market_price(quote.get("last"))
    crossed = valid_bid is not None and valid_ask is not None and valid_bid > valid_ask
    mid = ((valid_bid + valid_ask) / 2
           if valid_bid is not None and valid_ask is not None and not crossed else None)
    opposite = None if crossed else {"BUY": valid_ask, "SELL": valid_bid}.get(side)
    if not quote:
        quote_status = "no_snapshot"
    elif age is None or age < 0:
        quote_status = "invalid_time"
    elif age > _MAX_QUOTE_AGE_SECONDS:
        quote_status = "stale"
    elif crossed:
        quote_status = "crossed_book"
    else:
        quote_status = "two_sided" if mid is not None else "incomplete_book"

    mid_bps = mid_amount = last_bps = last_amount = opposite_bps = opposite_amount = None
    if age is not None and 0 <= age <= _MAX_QUOTE_AGE_SECONDS:
        mid_bps, mid_amount = _slippage(execution, mid, side, quantity)
        last_bps, last_amount = _slippage(execution, last, side, quantity)
        opposite_bps, opposite_amount = _slippage(execution, opposite, side, quantity)

    return quote_status, {"quote_tick_time": tick_time, "quote_dispatch_time": dispatch_time,
                          "quote_age_seconds": age, "quote_bid1": bid, "quote_ask1": ask,
                          "quote_bid1_volume": bid_volume, "quote_ask1_volume": ask_volume,
                          "quote_last": last, "quote_mid": mid, "quote_opposite_price": opposite,
                          "quote_opposite_slippage_bps": opposite_bps, "quote_opposite_slippage_amount": opposite_amount,
                          "quote_mid_slippage_bps": mid_bps, "quote_mid_slippage_amount": mid_amount,
                          "quote_last_slippage_bps": last_bps, "quote_last_slippage_amount": last_amount}


def _fill_prices(fill, event: dict, submission, side: str, pretrade_quote=None) -> dict:
    quantity = fill["quantity"]
    execution = _market_price(event.get("traded_price"))
    execution_source = "broker_trade" if execution is not None else None
    if execution is None and quantity > 0:
        execution = _market_price(Decimal(fill["amount_cents"]) / 100 / quantity)
        execution_source = "amount_per_unit"

    submitted = planned = order_price_mode = None
    if isinstance(submission, list) and len(submission) >= 7:
        price = _finite_decimal(submission[4])
        if price == 0:
            order_price_mode = "peer"
        elif price is not None and price > 0:
            submitted, order_price_mode = price, "limit"
        if len(submission) >= 8:
            price = _finite_decimal(submission[7])
            if price is not None and price > 0:
                planned = price
    reference = planned if planned is not None else submitted
    reference_source = "strategy_reference" if planned is not None else "submitted_price" if submitted is not None else None
    price_delta = execution - reference if execution is not None and reference is not None else None
    submitted_delta = execution - submitted if execution is not None and submitted is not None else None
    bps, slippage = _slippage(execution, reference, side, quantity)
    if slippage is not None:
        slippage = slippage.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    quote = pretrade_quote if isinstance(pretrade_quote, dict) else {}
    quote_status, quote_values = _quote_slippage(quote, execution, side, quantity)
    values = {"execution_price": execution, "submitted_price": submitted,
              "reference_price": reference, "price_delta": price_delta,
              "submitted_price_delta": submitted_delta, "slippage_bps": bps, "slippage_amount": slippage,
              **quote_values}
    return {**{k: format(abs(v) if v.is_zero() else v, "f") if v is not None else None for k, v in values.items()},
            "execution_price_source": execution_source, "reference_price_source": reference_source,
            "order_price_mode": order_price_mode, "quote_status": quote_status}


def _has_table(db: sqlite3.Connection, name: str) -> bool:
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def control(db: sqlite3.Connection) -> dict:
    # Never select account_id.
    row = db.execute("SELECT broker_available,headroom,observed_at,blocked,trading_enabled FROM control WHERE id=1"
                     ).fetchone()
    return {"broker_available": amount(row["broker_available"]), "headroom": amount(row["headroom"]),
            "observed_at": row["observed_at"], "blocked": bool(row["blocked"]),
            "trading_enabled": bool(row["trading_enabled"])}


def fee_status(fee) -> str:
    """Same classification as SharedAccountLedger.intent_view()."""
    if fee["final_cents"] is not None:
        return "CONFIRMED"
    if fee["source_id"] is not None:
        return "BUDGET_EXCEEDED"
    return "LEGACY_BOOKED_UNKNOWN" if fee["booked_cents"] is None else "UNCONFIRMED"


def strategy_funds(db: sqlite3.Connection, strategy: str, cash_cents: int) -> dict:
    """The cash split of SharedAccountLedger.view(), computed on the read-only snapshot."""
    held = db.execute("SELECT COALESCE(SUM(remaining_reserve),0) FROM intents WHERE strategy_id=? AND state!='DONE'",
                      (strategy,)).fetchone()[0]
    uncleared = SharedAccountLedger._unsettled_sale_proceeds(db, strategy)
    sale_fees = SharedAccountLedger._sale_fee_reserve(db, strategy)
    buy_fees = SharedAccountLedger._buy_fee_reserve(db, strategy)
    receivable = sum(r["cash_cents"] for r in SharedAccountLedger._strategy_corporate_rows(db,strategy)
                     if r["state"]=="OPEN" and r["cash_state"]=="RECEIVABLE")
    return {
        "accounting_cash": amount(cash_cents),
        "reserved_cash": amount(held + sale_fees + buy_fees),
        "reserved_orders": amount(held),
        "reserved_sale_fees": amount(sale_fees),
        "reserved_buy_fees": amount(buy_fees),
        "unsettled_sale_proceeds": amount(uncleared),
        "available_cash": amount(max(0, cash_cents - held - uncleared - sale_fees - buy_fees)),
        "dividend_receivable": amount(receivable),
    }


def strategy_positions(db: sqlite3.Connection, strategy: str) -> list[dict]:
    """Held securities, plus an empty one only while it really is occupied (design 3.2)."""
    has_ca = _has_table(db, "corporate_actions")
    result = []
    for r in SharedAccountLedger._strategy_position_rows(db,strategy):
        working = db.execute("SELECT COUNT(*) FROM intents WHERE security=? AND strategy_id=? "
                             "AND state NOT IN ('DONE','SELL_SETTLEMENT_PENDING')", (r["security"],strategy)).fetchone()[0]
        shared = r["position_mode"] == "shared"
        busy = shared and SharedAccountLedger._security_execution_pending(db,r["security"])
        action_pending = (shared and r["asset_type"] == "STOCK" and has_ca
                          and SharedAccountLedger._shared_stock_action_pending(db, r["security"]))
        blocked = bool(r["blocked"] or action_pending)
        occupying = db.execute("SELECT strategy_id,intent_id FROM intents WHERE security=? "
                               "AND state NOT IN ('DONE','SELL_SETTLEMENT_PENDING') ORDER BY created_at LIMIT 1",
                               (r["security"],)).fetchone()
        row = {"security":r["security"],"asset_type":r["asset_type"],"quantity":r["quantity"],
               "position_mode":r["position_mode"],"account_quantity":r["account_quantity"],
               "account_sellable":r["account_sellable"],
               "sellable":0 if busy or (shared and blocked) else min(r["quantity"],r["account_sellable"]),
               "symbol_busy":busy,"busy_owner":occupying["strategy_id"] if busy and occupying else None,
               "cost_amount":amount(r["cost_cents"]) if r["cost_cents"] is not None else None,
               "blocked":blocked,"working_orders":working}
        if r["quantity"] > 0:
            result.append({**row, "kind": "HELD"})
            continue
        reasons = []
        if working:
            reasons.append("有未了结委托")
        if has_ca and SharedAccountLedger._bonus_shares_due(db, r["security"]):
            reasons.append("送转股待到账")
        if reasons or blocked:
            result.append({**row, "kind": "OCCUPIED", "reason": "、".join(reasons) or "已锁定"})
    return result


def strategies(db: sqlite3.Connection, day: str) -> list[dict]:
    rows = []
    retired = {r[0][len("retire:"):] for r in db.execute("SELECT transfer_id FROM transfers WHERE transfer_id LIKE 'retire:%'")}
    for s in db.execute("SELECT * FROM strategies ORDER BY strategy_id").fetchall():
        sid = s["strategy_id"]
        if sid in retired:  # history stays in the journal; the overview lists live strategies only
            continue
        counts = db.execute(
            "SELECT COUNT(*) AS total, "
            "COALESCE(SUM(day=?),0) AS today, "
            "COALESCE(SUM(state NOT IN ('DONE','SELL_SETTLEMENT_PENDING')),0) AS working, "
            "COALESCE(SUM(state IN ('PREPARED','DISPATCHING','UNKNOWN')),0) AS uncertain, "
            "MAX(created_at) AS last_order FROM intents WHERE strategy_id=?", (day, sid)).fetchone()
        fills_today = db.execute("SELECT COUNT(*) FROM fills f JOIN intents i ON i.intent_id=f.intent_id "
                                 "WHERE i.strategy_id=? AND f.trade_day=? AND " + _NOT_VOIDED_FILL,
                                 (sid, day)).fetchone()[0]
        fees_open = db.execute("SELECT COUNT(*) FROM fee_accounting f JOIN intents i ON i.intent_id=f.intent_id "
                               "WHERE i.strategy_id=? AND f.final_cents IS NULL", (sid,)).fetchone()[0]
        ca_open = len({r["event_id"] for r in SharedAccountLedger._strategy_corporate_rows(db,sid)
                       if r["state"] in ("OPEN","MANUAL")})
        rows.append({
            "strategy_id":sid,"asset_type":s["asset_type"],"position_mode":s["position_mode"], **strategy_funds(db, sid, s["cash_cents"]),
            "positions": strategy_positions(db, sid),
            "orders_total": counts["total"], "orders_today": counts["today"], "fills_today": fills_today,
            "working_orders": counts["working"], "uncertain_orders": counts["uncertain"],
            "last_order_at": counts["last_order"], "fees_unconfirmed": fees_open, "corporate_actions_open": ca_open,
        })
    return rows


def unowned_holdings(db: sqlite3.Connection) -> list[dict]:
    """Ledger rows that belong to no strategy; holdings the ledger does not know are added by the caller."""
    return [{"security":r["security"],"quantity":r["unassigned_quantity"],"registered":True}
            for r in db.execute("SELECT * FROM instruments WHERE owner='UNASSIGNED' ORDER BY security")]


def instruments(db: sqlite3.Connection) -> list[dict]:
    """Every ledger row, with what is in flight on it: `working` (an order not DONE nor awaiting sale settlement,
    the ledger's own reconcile rule) and `inflight` (every intent not DONE, compared by the mismatch recheck)."""
    has_ca = _has_table(db, "corporate_actions")
    flight: dict[str, list] = {}
    for f in db.execute("SELECT security,intent_id,state,filled FROM intents WHERE state!='DONE' ORDER BY intent_id"):
        flight.setdefault(f["security"], []).append((f["intent_id"], f["state"], f["filled"]))
    rows = []
    for r in SharedAccountLedger._instrument_rows(db):
        mine = flight.get(r["security"], [])
        owners = [{"strategy_id":p["strategy_id"],"quantity":p["quantity"],
                   "cost_amount":amount(p["cost_cents"]) if p["cost_cents"] is not None else None}
                  for p in db.execute("SELECT * FROM strategy_positions WHERE security=? ORDER BY strategy_id",(r["security"],))]
        rows.append({"security":r["security"],"owner":r["owner"],"quantity":r["quantity"],
                     "position_mode":r["position_mode"],"owners":owners,
                     "sellable": r["sellable"], "blocked": bool(r["blocked"]),
                     "working": any(state != "SELL_SETTLEMENT_PENDING" for _, state, _ in mine), "inflight": mine,
                     "bonus_due": bool(has_ca and SharedAccountLedger._bonus_shares_due(db, r["security"]))})
    return rows


def fingerprint(instrument_rows: list[dict], codes) -> tuple:
    """What the ledger says about these securities: unchanged between two reads means no fill, order or ownership
    change touched them in between (PRAGMA data_version cannot tell that across two connections)."""
    wanted = set(codes)
    return tuple((r["security"], r["owner"], r["quantity"], r["sellable"], r["blocked"],
                  tuple(tuple(f) for f in r["inflight"]),r.get("position_mode","exclusive"),
                  tuple((p["strategy_id"],p["quantity"],p["cost_amount"]) for p in r.get("owners",[])))
                 for r in instrument_rows if r["security"] in wanted)


def manual_candidate(row: dict, broker_quantity: int) -> bool:
    """The ledger's own rule for a hand buy (reconcile_positions, 2026-11-09): a strategy's row holding nothing,
    unlocked, with nothing in flight and no bonus shares due, while the broker holds shares. The ledger hands such a
    row back to UNASSIGNED at its next reconcile; until then the page only calls it a suspected hand buy."""
    return (row.get("position_mode","exclusive") == "exclusive" and row["owner"] != "UNASSIGNED" and row["quantity"] == 0 and broker_quantity > 0 and not row["blocked"]
            and not row["working"] and not row["bonus_due"])


def suspects(instrument_rows: list[dict], broker_positions: list[dict]) -> list[str]:
    """Strategy-owned securities whose ledger and broker counts differ with nothing to explain it yet."""
    broker = {p["stock_code"]: p["volume"] for p in broker_positions}
    return [r["security"] for r in instrument_rows
            if r["owner"] != "UNASSIGNED" and not r["blocked"] and not r["working"]
            and broker.get(r["security"], 0) != r["quantity"]
            and not manual_candidate(r, broker.get(r["security"], 0))]


def recent_days(db: sqlite3.Connection, count: int = 5, strategy: str | None = None) -> list[str]:
    sql = "SELECT DISTINCT day FROM intents" + (" WHERE strategy_id=?" if strategy else "") + " ORDER BY day DESC LIMIT ?"
    return [r[0] for r in db.execute(sql, ((strategy,) if strategy else ()) + (count,))]


def _settled_by_hand(db: sqlite3.Connection, intent_ids: list[str]) -> dict[str, str]:
    marks = {}
    for prefix in ("void-lost", "expire"):
        for chunk in range(0, len(intent_ids), 500):
            ids = intent_ids[chunk:chunk + 500]
            marks.update({r[0].split(":", 1)[1]: prefix for r in db.execute(
                "SELECT transfer_id FROM transfers WHERE transfer_id IN (%s)" % ",".join("?" * len(ids)),
                [f"{prefix}:{i}" for i in ids])})
    return marks


def order_result(row, body: dict, child_statuses: list[int], by_hand: str | None) -> str:
    """Design 6.2, first match wins. Only meaningful for DONE intents."""
    if row["state"] != "DONE":
        return ""
    rejection = body.get("local_rejection")
    if rejection and str(rejection).startswith("operator closed unsent order"):
        return "人工确认未发出"
    if rejection:
        return "网关拒绝（未发出）"
    if by_hand == "void-lost":
        return "柜台丢单，已人工冲回"
    if by_hand == "expire":
        return "隔日未了结，已人工关闭"
    if row["filled"] == row["quantity"]:
        return "全部成交"
    if row["filled"] > 0:
        return "部分成交后撤单"
    if 57 in child_statuses:
        return "柜台废单"
    return "已撤单，零成交"


def dispatch_status(row, body: dict, children: list, by_hand: str | None) -> tuple[str, str]:
    """Where the order stood at the moment of reading, as far as the ledger can prove it.

    Only a DONE intent with a gateway rejection, or an operator's recorded close of an unsent order, is "确认未发出".
    PREPARED means "not yet claimed for sending when read" (the next transaction may send it). A provisional ack
    with no bound child is a transport acknowledgement only: the counter's child is still to be confirmed."""
    state, ack, count = row["state"], row["provisional_ack"], len(children)
    rejection = body.get("local_rejection")
    if state == "DONE" and rejection:
        if str(rejection).startswith("operator closed unsent order"):
            return "NOT_SENT", "确认未发出（人工关闭，有记录）"
        return "NOT_SENT", "确认未发出（网关拒绝）"
    if count:
        checked = "子单集合已核验" if row["child_set_verified"] else "子单集合未核验"
        return "CHILDREN", f"已有柜台子单 {count} 笔，{checked}"
    if ack:
        if state == "DONE":
            return "ACK_ONLY", f"只有临时回执 {ack}，没有正式柜台子单记录"
        return "ACK_ONLY", f"已收到临时回执 {ack}，正式柜台子单待核，勿重发"
    if state == "PREPARED":
        return "PREPARED", "已登记，采样时尚未派发"
    if state == "DISPATCHING":
        return "DISPATCHING", "发送中，待核，勿重发"
    if state == "UNKNOWN":
        return "UNKNOWN", "结果不确定，待核，勿重发"
    source = {"void-lost": "柜台丢单冲回", "expire": "隔日人工关闭"}.get(by_hand or "")
    return "NO_CHILD", "没有柜台子单记录" + (f"（{source}）" if source else "")


def fill_status(row) -> str:
    if row["filled"] > 0:
        return f"已确认成交 {row['filled']}/{row['quantity']}"
    return "零成交" if row["state"] == "DONE" else "尚无已确认成交"


def _children(db: sqlite3.Connection, intent_ids: list[str]) -> dict[str, list[dict]]:
    result: dict[str, list[dict]] = {}
    for chunk in range(0, len(intent_ids), 500):
        ids = intent_ids[chunk:chunk + 500]
        for c in db.execute("SELECT intent_id,trade_day,exchange,broker_order_id,quantity,status,reported_filled "
                            "FROM children WHERE intent_id IN (%s) ORDER BY broker_order_id" % ",".join("?" * len(ids)),
                            ids):
            result.setdefault(c["intent_id"], []).append(dict(c))
    return result


def _order_row(row, body: dict, children: list[dict], by_hand: str | None) -> dict:
    statuses = [c["status"] for c in children]
    dispatch, dispatch_label = dispatch_status(row, body, children, by_hand)
    return {
        "intent_id": row["intent_id"], "strategy_id": row["strategy_id"], "request_id": row["request_id"],
        "security": row["security"], "side": row["side"], "quantity": row["quantity"], "filled": row["filled"],
        "price_cap": amount(row["price_cap_cents"]), "fee_cap": amount(row["fee_cap_cents"]),
        "remaining_reserve": amount(row["remaining_reserve"]), "state": row["state"],
        "state_label": STATE_LABEL.get(row["state"], row["state"]),
        "dispatch": dispatch, "dispatch_label": dispatch_label,
        "fill_label": "原成交已冲回" if by_hand == "void-lost" else fill_status(row),
        "provisional_ack": row["provisional_ack"], "child_set_verified": bool(row["child_set_verified"]),
        "result": order_result(row, body, statuses, by_hand), "local_rejection": body.get("local_rejection"),
        "trade_day": row["day"], "created_at": row["created_at"], "order_remark": row["order_remark"],
        "broker_order_ids": [c["broker_order_id"] for c in children],
        "fee_status": fee_status(row), "fee_status_label": FEE_STATUS[fee_status(row)],
    }


def orders(db: sqlite3.Connection, *, strategy: str | None = None, day_from: str | None = None,
           day_to: str | None = None, status: str = "all", side: str | None = None, security: str | None = None,
           limit: int = 100, offset: int = 0) -> dict:
    unbounded = not day_from and status == "open"
    if unbounded:
        day_from = "00000000"       # an old UNKNOWN order must not hide behind the five-day default
    elif not day_from:
        days = recent_days(db, 5, strategy)
        day_from = days[-1] if days else today()
    day_to = day_to or "99999999"
    where, args = ["i.day BETWEEN ? AND ?"], [day_from, day_to]
    if strategy:
        where.append("i.strategy_id=?"); args.append(strategy)
    if status == "open":
        where.append("i.state!='DONE'")
    elif status == "done":
        where.append("i.state='DONE'")
    if side in ("BUY", "SELL"):
        where.append("i.side=?"); args.append(side)
    if security:
        where.append("i.security LIKE ?"); args.append(security.strip().upper() + "%")
    clause = " WHERE " + " AND ".join(where)
    total = db.execute("SELECT COUNT(*) FROM intents i" + clause, args).fetchone()[0]
    rows = db.execute("SELECT i.*,f.booked_cents,f.final_cents,f.source_id FROM intents i "
                      "LEFT JOIN fee_accounting f ON f.intent_id=i.intent_id" + clause +
                      " ORDER BY i.created_at DESC,i.intent_id LIMIT ? OFFSET ?",
                      args + [max(1, min(limit, 200)), max(0, offset)]).fetchall()
    ids = [r["intent_id"] for r in rows]
    children, by_hand = _children(db, ids), _settled_by_hand(db, ids)
    return {"total": total, "day_from": None if unbounded else day_from,
            "day_to": None if day_to == "99999999" else day_to,
            "orders": [_order_row(r, _body(r), children.get(r["intent_id"], []), by_hand.get(r["intent_id"]))
                       for r in rows]}


def order_detail(db: sqlite3.Connection, intent_id: str) -> dict | None:
    row = db.execute("SELECT i.*,f.booked_cents,f.final_cents,f.source_id FROM intents i "
                     "LEFT JOIN fee_accounting f ON f.intent_id=i.intent_id WHERE i.intent_id=?", (intent_id,)).fetchone()
    if row is None:
        return None
    body = _body(row)
    submission = _json(body.get("submission"))
    by_hand = _settled_by_hand(db, [intent_id]).get(intent_id)
    benchmark_submission = None if by_hand == "void-lost" else submission
    children = []
    for c in db.execute("SELECT * FROM children WHERE intent_id=? ORDER BY broker_order_id", (intent_id,)):
        children.append({"trade_day": c["trade_day"], "exchange": c["exchange"],
                         "broker_order_id": c["broker_order_id"], "quantity": c["quantity"], "status": c["status"],
                         "status_label": CHILD_STATUS.get(c["status"], "未知"),
                         "reported_filled": c["reported_filled"], "broker_event": sanitize(_json(c["event_json"]))})
    fills = []
    for f in db.execute("SELECT * FROM fills WHERE intent_id=? ORDER BY trade_day,broker_trade_id", (intent_id,)):
        event = sanitize(_json(f["event_json"])) or {}
        fills.append({"trade_day": f["trade_day"], "broker_order_id": f["broker_order_id"],
                      "broker_trade_id": f["broker_trade_id"], "quantity": f["quantity"],
                      "amount": amount(f["amount_cents"]),
                      "price": str((Decimal(f["amount_cents"]) / 100 / f["quantity"]).quantize(Decimal("0.001")))
                      if f["quantity"] else None,
                      "commission_raw": f["commission_raw"], "traded_time": event.get("traded_time"),
                      "broker_event": event or None,
                      **_fill_prices(f, event, benchmark_submission, row["side"],
                                     None if by_hand == "void-lost" else body.get("pretrade_quote"))})
    related = [{"transfer_id": t["transfer_id"], "reason": t["reason"], "created_at": t["created_at"],
                "amount": signed_amount(t["amount_cents"])}
               for t in db.execute("SELECT * FROM transfers WHERE transfer_id IN (?,?)",
                                   (f"void-lost:{intent_id}", f"expire:{intent_id}"))]
    return {
        **_order_row(row, body, children, by_hand),
        "submission": ({"stock_code": submission[0], "volume": submission[1], "direction": submission[2],
                        "limit_price": submission[3], "send_price": submission[4], "fee_ceiling": submission[5],
                        "order_remark": submission[6], "reference_price": submission[7] if len(submission) >= 8 else None}
                       if isinstance(submission, list) and len(submission) >= 7 else None),
        "booked_fee": None if row["booked_cents"] is None else amount(row["booked_cents"]),
        "final_fee": None if row["final_cents"] is None else amount(row["final_cents"]),
        "fee_source_id": row["source_id"],
        "children": children, "fills": fills, "related_transfers": related,
    }


def trades(db: sqlite3.Connection, *, strategy: str | None = None, day_from: str | None = None,
           day_to: str | None = None, security: str | None = None, side: str | None = None,
           limit: int | None = 200, offset: int = 0) -> dict:
    where, args = ["f.trade_day <= ?", _NOT_VOIDED_FILL], [day_to or "99999999"]
    if strategy:
        where.append("i.strategy_id=?"); args.append(strategy)
    if side in ("BUY", "SELL"):
        where.append("i.side=?"); args.append(side)
    if security:
        where.append("i.security LIKE ?"); args.append(security.strip().upper() + "%")
    base = " FROM fills f JOIN intents i ON i.intent_id=f.intent_id WHERE " + " AND ".join(where)
    if not day_from:
        days = db.execute("SELECT DISTINCT f.trade_day" + base + " ORDER BY f.trade_day DESC LIMIT 5", args).fetchall()
        day_from = days[-1][0] if days else day_to or today()
    base += " AND f.trade_day >= ?"
    args.append(day_from)
    total = db.execute("SELECT COUNT(*)" + base, args).fetchone()[0]
    summary = [{"strategy_id": r["strategy_id"], "count": r["n"], "buy_amount": amount(r["buy"]),
                "sell_amount": amount(r["sell"])} for r in db.execute(
        "SELECT i.strategy_id, COUNT(*) AS n, COALESCE(SUM(CASE WHEN i.side='BUY' THEN f.amount_cents END),0) AS buy,"
        " COALESCE(SUM(CASE WHEN i.side='SELL' THEN f.amount_cents END),0) AS sell" + base +
        " GROUP BY i.strategy_id ORDER BY i.strategy_id", args)]
    rows = []
    query = ("SELECT f.*,i.strategy_id,i.security,i.side,i.request_id,i.request_body" + base +
             " ORDER BY f.trade_day DESC,f.rowid DESC")
    if limit is not None:
        query += " LIMIT ? OFFSET ?"
        args.extend((max(1, min(limit, 500)), max(0, offset)))
    for f in db.execute(query, args):
        event = _json(f["event_json"]) or {}
        body = _body(f)
        submission = _json(body.get("submission"))
        rows.append({"trade_day": f["trade_day"], "strategy_id": f["strategy_id"], "security": f["security"],
                     "side": f["side"], "quantity": f["quantity"], "amount": amount(f["amount_cents"]),
                     "price": str((Decimal(f["amount_cents"]) / 100 / f["quantity"]).quantize(Decimal("0.001")))
                     if f["quantity"] else None,
                     "broker_order_id": f["broker_order_id"], "broker_trade_id": f["broker_trade_id"],
                     "commission_raw": f["commission_raw"], "traded_time": event.get("traded_time"),
                     "intent_id": f["intent_id"], "request_id": f["request_id"], "exchange": f["exchange"],
                     **_fill_prices(f, event, submission, f["side"], body.get("pretrade_quote"))})
    return {"total": total, "day_from": day_from, "day_to": day_to, "summary": summary, "trades": rows}


def transfer_kind(transfer_id: str) -> str:
    prefix = transfer_id.split(":", 1)[0]
    return prefix if prefix in TRANSFER_KIND else "other"


def journal(db: sqlite3.Connection, *, strategy: str | None = None, kind: str | None = None,
            limit: int = 200, offset: int = 0) -> dict:
    rows = db.execute("SELECT * FROM transfers" + (" WHERE source=? OR destination=?" if strategy else "") +
                      " ORDER BY created_at DESC,transfer_id", (strategy, strategy) if strategy else ()).fetchall()
    items = []
    for t in rows:
        k = transfer_kind(t["transfer_id"])
        if kind and k != kind:
            continue
        items.append({"transfer_id": t["transfer_id"], "kind": k, "kind_label": TRANSFER_KIND.get(k, "人工操作"),
                      "source": t["source"], "destination": t["destination"],
                      "amount": signed_amount(t["amount_cents"]),
                      "reason": t["reason"], "created_at": t["created_at"]})
    return {"total": len(items), "items": items[max(0, offset):max(0, offset) + max(1, min(limit, 500))]}


def corporate_actions(db: sqlite3.Connection, owner: str | None = None) -> list[dict]:
    since = (datetime.now(SH)-timedelta(days=30)).strftime("%Y%m%d")
    if owner:
        rows = SharedAccountLedger._strategy_corporate_rows(db,owner)
    else:
        rows = [dict(r) for r in db.execute("SELECT * FROM corporate_actions")]
    result = []
    for r in rows:
        if r["ex_date"]<since and r["state"] not in ("OPEN","MANUAL"):
            continue
        allocations = []
        if not owner and r["owner"]=="__SHARED__":
            allocations = [{"strategy_id":a["strategy_id"],"entitled_qty":a["entitled_qty"],"cash":amount(a["cash_cents"])}
                           for a in db.execute("SELECT * FROM corporate_action_allocations WHERE event_id=? ORDER BY strategy_id",
                                               (r["event_id"],))]
        result.append({"event_id":r["event_id"],"security":r["security"],"owner":r["owner"],
                       "ex_date":r["ex_date"],"record_date":r["record_date"],"entitled_qty":r["entitled_qty"],
                       "cash_per_share":r["cash_per_share"],"cash":amount(r["cash_cents"]),"cash_state":r["cash_state"],
                       "cash_state_label":CA_CASH_STATE.get(r["cash_state"],r["cash_state"]),
                       "shares_expected":r["shares_expected"],"shares_booked":r["shares_booked"],
                       "state":r["state"],"note":r["note"],"allocations":allocations})
    return sorted(result,key=lambda r:(r["ex_date"],r["security"]),reverse=True)


# Known cash moves between the strategies and the cash no strategy owns, by transfer prefix: +1 handed to a strategy
# or the operator, -1 handed back (a retirement, the operator's leftovers). The cash drift report uses the same table.
POOL_FLOWS = {"add-strategy": 1, "op-fund": 1, "retire": -1, "op-ret": -1, "usale-ret": -1}


def pool_net_cents(db: sqlite3.Connection) -> int:
    return sum(POOL_FLOWS.get(tid.split(":", 1)[0], 0) * cents
               for tid, cents in db.execute("SELECT transfer_id, amount_cents FROM transfers"))


def order_remarks(db: sqlite3.Connection) -> dict[str, str]:
    """remark -> strategy: only a hint for a working broker order the ledger has no child for yet."""
    return {r[0]: r[1] for r in db.execute("SELECT order_remark,strategy_id FROM intents WHERE order_remark!=''")}


def child_owners(db: sqlite3.Connection, day: str) -> dict[tuple[str, str], str]:
    """(exchange, broker order id) of the day's ledger children -> strategy: who a working broker order belongs to."""
    return {(r[0], r[1]): r[2] for r in db.execute(
        "SELECT c.exchange,c.broker_order_id,i.strategy_id FROM children c JOIN intents i ON i.intent_id=c.intent_id "
        "WHERE c.trade_day=?", (day,))}


# --- combining ledger rows with broker rows (pure, no I/O) ---

def value_positions(positions: list[dict], broker: dict[str, dict] | None, confirmed: bool = True
                    ) -> tuple[list[dict], str | None, dict]:
    """Mark ledger shares at the broker's per-share value, as account_snapshot() does, without reconciling.

    The total is only given when every held position has a broker mark; otherwise it is None and the valuation
    dict says how many were marked and what they add up to. A count difference is a confirmed `mismatch` only when
    the caller rechecked it on fresh broker data (`confirmed`); else it is `mismatch_pending`."""
    total, held, valued = Decimal(0), 0, 0
    out = []
    for p in positions:
        row = dict(p)
        shared = p.get("position_mode") == "shared"
        if shared:
            cost_amount = Decimal(p["cost_amount"]) if p.get("cost_amount") is not None else None
            row["cost_source"] = "STRATEGY_LEDGER"
            row["cost_price"] = (str((cost_amount/p["quantity"]).quantize(Decimal("0.000001")))
                                 if cost_amount is not None and p["quantity"] else None)
        actual = broker.get(p["security"]) if broker is not None else None
        if broker is not None:
            row["broker_quantity"] = actual["volume"] if actual else 0
            row["broker_sellable"] = actual["can_use_volume"] if actual else 0
            differs = (row["broker_quantity"] != p.get("account_quantity",p["quantity"])
                       and not p["working_orders"] and not p.get("symbol_busy"))
            row["mismatch"] = differs and confirmed
            row["mismatch_pending"] = differs and not confirmed
        if p["quantity"] > 0:
            held += 1
        if actual and actual.get("volume") and p["quantity"] > 0:
            mark = Decimal(str(actual["market_value"])) / actual["volume"]
            value = (mark * p["quantity"]).quantize(Decimal("0.01"))
            row.update(price=str(mark.quantize(Decimal("0.001"))),market_value=str(value))
            if shared:
                row["unrealized"] = str((value-cost_amount).quantize(Decimal("0.01"))) if cost_amount is not None else None
            else:
                cost = Decimal(str(actual.get("open_price") or 0))
                row.update(cost_price=str(cost.quantize(Decimal("0.001"))),cost_source="BROKER_POSITION",
                           unrealized=str(((mark-cost)*p["quantity"]).quantize(Decimal("0.01"))) if cost else None)
            total += value
            valued += 1
        out.append(row)
    complete = broker is not None and valued == held
    valuation = {"held": held, "valued": valued if broker is not None else 0,
                 "partial": str(total) if broker is not None else None}
    return out, (str(total) if complete else None), valuation


MANUAL_VERDICT = "疑似手工持仓（待确认）"


def reconcile(instrument_rows: list[dict], broker_positions: list[dict], confirmed: bool = True) -> list[dict]:
    """Design 5.7: one row per security held by the broker or by a strategy in the ledger.

    A count difference is "有差额" only when the caller rechecked it on fresh broker data (`confirmed`); otherwise
    the two samples may come from different moments and it is "待复核"."""
    broker = {p["stock_code"]: p for p in broker_positions}
    ledger = {r["security"]: r for r in instrument_rows}
    rows = []
    for code in sorted(set(broker) | {c for c, r in ledger.items() if r["quantity"] or r["blocked"]}):
        b, r = broker.get(code), ledger.get(code)
        bq, bs = (b["volume"], b["can_use_volume"]) if b else (0, 0)
        owned = r is not None and r["owner"] != "UNASSIGNED"
        row = {"security": code, "owner": r["owner"] if owned else None, "registered": r is not None,
               "broker_quantity": bq, "broker_sellable": bs,
               "ledger_quantity":r["quantity"] if r else None,"ledger_sellable":r["sellable"] if r else None,
               "position_mode":r.get("position_mode","exclusive") if r else "exclusive",
               "owners":r.get("owners",[]) if r else [],"symbol_busy":bool(r and r["working"])}
        if not owned:
            row.update(diff=None, verdict="不归策略（不比较）")
        else:
            row["diff"] = bq - r["quantity"]
            row["verdict"] = ("锁定" if r["blocked"] else "有在途单（暂不比较）" if r["working"]
                              else "一致" if row["diff"] == 0 else MANUAL_VERDICT if manual_candidate(r, bq)
                              else "有差额" if confirmed else "待复核")
            if row["verdict"] == "一致" and bs != r["sellable"]:
                row["note"] = "总量一致，可卖数不同（T+1、冻结或采样时点）"
        rows.append(row)
    return rows


# Reverse repo: QMT prices it at the annual rate, so its market_value is meaningless; one unit lends 100 yuan
# (11-09 real account: 1450 units of 204001 took exactly 145,000 plus fee out of cash). The standard-bond
# codes are only the exchange's bookkeeping twin of a repo, not a holding.
REPO_FACE = 100
_PLEDGE_CODES = {"888880.SH", "131990.SZ"}


def is_repo(code: str) -> bool:
    return (code.startswith("204") and code.endswith(".SH")) or (code.startswith("1318") and code.endswith(".SZ"))


def unowned_with_broker(unowned: list[dict], instrument_rows: list[dict], broker_positions: list[dict] | None
                        ) -> list[dict]:
    """Holdings no strategy manages: UNASSIGNED rows plus broker holdings the ledger has never registered.

    Without a broker answer only the ledger's own note of the quantity is known (`source: "ledger"`, no value).
    A strategy's empty row facing shares at the broker is listed as `pending` (a suspected hand buy): it belongs to
    no confirmed total until the ledger hands it back."""
    known = {r["security"] for r in instrument_rows}
    broker = {p["stock_code"]: p for p in broker_positions or []}
    source = "broker" if broker_positions is not None else "ledger"

    def value(code, b):
        if is_repo(code):
            return str(b["volume"] * REPO_FACE)
        return str(b["market_value"]) if b else None

    rows = []
    for r in unowned:
        b = broker.get(r["security"])
        qty = b["volume"] if b else (r["quantity"] if broker_positions is None else 0)
        if qty and r["security"] not in _PLEDGE_CODES:
            rows.append({"security": r["security"], "quantity": qty, "registered": True, "source": source,
                         "repo": is_repo(r["security"]), "market_value": value(r["security"], b) if b else None})
    for code, b in broker.items():
        if code not in known and b["volume"] and code not in _PLEDGE_CODES:
            rows.append({"security": code, "quantity": b["volume"], "registered": False, "source": source,
                         "repo": is_repo(code), "market_value": value(code, b)})
    if broker_positions is not None:
        for r in instrument_rows:
            b = broker.get(r["security"])
            if b and manual_candidate(r, b["volume"]):
                rows.append({"security": r["security"], "quantity": b["volume"], "registered": True,
                             "source": source, "repo": False, "market_value": value(r["security"], b),
                             "pending": True, "owner_hint": r["owner"]})
    return sorted(rows, key=lambda x: (x["repo"], bool(x.get("pending")), x["security"]))


def pending_items(*, ctrl: dict, trading: dict, strategy_rows: list[dict], configured: set[str],
                  recon: list[dict] | None, ca: list[dict], unowned: list[dict]) -> list[dict]:
    """Design 5.4: red/yellow are things to handle; gray are notes."""
    items = []

    def add(level, text, hint, strategy=None, security=None):
        items.append({"level": level, "text": text, "hint": hint, "strategy": strategy, "security": security})

    # Trading hours on a day not known to be a holiday: an unverified calendar counts as "cannot trade".
    if trading.get("session_clock") and trading.get("trading_day") is not False and not trading["can_trade"]:
        add("red", "交易时段内不能下单：" + trading["reason"], "策略现在下不了单")
    if ctrl["blocked"]:
        add("red", "账本已锁定", "所有策略都下不了单，要人工对账后解锁")
    for s in strategy_rows:
        sid = s["strategy_id"]
        if s["uncertain_orders"]:
            add("red", f"{sid} 有 {s['uncertain_orders']} 笔委托结果不确定",
                "发没发出去、成没成交不确定，钱或券仍冻结；不能当没成交，不能换号重发", sid)
        other = s["working_orders"] - s["uncertain_orders"]
        if other:
            add("yellow", f"{sid} 有 {other} 笔委托在柜台在途、撤单中或待结算", "收盘前要看是否了结", sid)
        for p in s["positions"]:
            if p["blocked"]:
                add("red", f"{sid} 的 {p['security']} 已锁定", "账本和柜台对这只证券对不上，谁都不能买卖，要人工核对",
                    sid, p["security"])
        if s["fees_unconfirmed"]:
            add("gray", f"{sid} 有 {s['fees_unconfirmed']} 笔委托费用未最终确认", "冻结着一份费用预算", sid)
        if sid not in configured and (Decimal(s["accounting_cash"]) > 0 or s["positions"]):
            add("gray", f"未接入的策略 {sid} 还有现金 {s['accounting_cash']} 元或持仓",
                "钱或券挂在一个当前没配令牌的策略名下", sid)
    for r in recon or []:
        if r["verdict"] == "有差额":
            add("red", f"{r['security']} 柜台 {r['broker_quantity']} 股，账本 {r['ledger_quantity']} 股",
                "已用新的柜台数据复查过；可能有手动买卖或未入账的送转，该策略下一次调用会被拒或锁账本",
                r["owner"], r["security"])
        elif r["verdict"] == "待复核":
            add("yellow", f"{r['security']} 柜台 {r['broker_quantity']} 股，账本 {r['ledger_quantity']} 股：待复核",
                "两份数据可能不是同一时点（例如成交刚入账）；看板复查后仍对不上才会标红", r["owner"], r["security"])
        elif r["verdict"] == MANUAL_VERDICT:
            add("yellow", f"{r['security']} 账本归 {r['owner']} 但为 0 股，柜台有 {r['broker_quantity']} 股：疑似手工持仓",
                "按账本规则，这种空行会在对账时放回无归属；请确认是否为手工买入", r["owner"], r["security"])
    for e in ca:
        if e["state"] in ("OPEN","MANUAL"):
            shared = e["owner"]=="__SHARED__"
            label = "共享策略" if shared else e["owner"]
            add("yellow",f"{label} 的 {e['security']} 分红送转待处理（{e['state']}，{e['cash_state_label']}）",
                "应收分红没确认到账，或需要人工判断",None if shared else e["owner"],e["security"])
            if shared:
                items[-1]["allocations"] = e.get("allocations",[])
    held = [u for u in unowned if not u.get("repo") and not u.get("pending")]
    if held:
        add("gray", f"有 {len(held)} 只不归策略管的持仓", "网关不会动它们；想交给某个策略管要人工领养")
    order = {"red": 0, "yellow": 1, "gray": 2}
    return sorted(items, key=lambda x: order[x["level"]])


def can_trade(checks: list[tuple[bool, str]]) -> tuple[bool, str]:
    """Design 6.0: the first failing condition is the reason."""
    for ok, reason in checks:
        if not ok:
            return False, reason
    return True, ""


def in_session(now: datetime | None = None) -> bool:
    now = (now or datetime.now(SH)).astimezone(SH)
    t = now.hour * 60 + now.minute
    return now.weekday() < 5 and (570 <= t < 690 or 780 <= t < 897)


def activity_state(strategy: str, configured: set[str], act: dict | None, last_order_at: float | None,
                   day: str, now: float | None = None) -> str:
    """Design 3.1: online / active today / idle / not connected."""
    now = time.time() if now is None else now
    if strategy not in configured:
        return "NOT_CONNECTED"
    if act and (act.get("ws") or (act.get("last_seen") and now - act["last_seen"] <= 300)):
        return "ONLINE"
    seen_today = bool(act and act.get("last_seen") and
                      datetime.fromtimestamp(act["last_seen"], SH).strftime("%Y%m%d") == day)
    ordered_today = bool(last_order_at and datetime.fromtimestamp(last_order_at, SH).strftime("%Y%m%d") == day)
    return "ACTIVE_TODAY" if seen_today or ordered_today else "IDLE"
