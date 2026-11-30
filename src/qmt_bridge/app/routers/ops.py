"""Read-only operator page for the shared account: GET /ops/ and GET /api/v1/ops/*.

Only GET routes, only from this machine. The ledger is read through SharedAccountLedger.read_only() (mode=ro);
broker data comes from the plain position/asset/order queries, cached for 10 s and never through
account_snapshot()/refresh(), which reconcile and may write or lock the ledger. Mounted only for QMT_ROLE=full with
the shared account on. Design: docs/analysis/gateway-dashboard-design-20261108.md.
"""

from __future__ import annotations

import asyncio
import csv
from decimal import Decimal
from io import StringIO
import json
import logging
import math
from pathlib import Path
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from ..core.config import settings
from ..services import ops_activity, ops_view
from ..services.qmt_handler import qmt_service
from ..services.shared_account import AccountBlocked, SharedAccountLedger
from .api import _call_api

logger = logging.getLogger(__name__)

PAGE = Path(__file__).resolve().parents[1] / "static" / "ops.html"
DRIFT_HISTORY = Path(__file__).resolve().parents[4] / "runtime" / "alert" / "cash_drift_history.json"
_DEFAULT_LABELS = {8001: "模拟盘", 8003: "实盘"}
_DRIFT_KEYS = {8001: "sim", 8003: "real"}
BROKER_TTL = 10
CALENDAR_TTL, CALENDAR_ERROR_TTL = 3600, 60
HK_TTL, HK_TTL_IN_SESSION = 60, 300          # HK Connect holdings are hand-kept: read them rarely while trading
# A count difference seen on cached broker data triggers one fresh, account-wide position read: at most one every
# RECHECK_GAP seconds, RECHECK_BACKOFF after a failed read.
RECHECK_GAP, RECHECK_BACKOFF = 5, 30
_HK_LABELS = {"HUGANGTONG": "沪港通", "SHENGANGTONG": "深港通"}
# The test client reports this host; a real socket peer never does.
_LOCAL_HOSTS = frozenset(("127.0.0.1", "::1", "testclient"))


def _local_only(request: Request) -> None:
    if (request.client.host if request.client else "") not in _LOCAL_HOSTS:
        raise HTTPException(status_code=403, detail="operator page is local only")


router = APIRouter(dependencies=[Depends(_local_only)])
page_router = APIRouter(dependencies=[Depends(_local_only)])


class _BrokerCache:
    """One query at a time per kind; everyone else gets the same answer for `ttl` seconds (errors for `error_ttl`).

    A hit is (finished_at, value, error, started_at). It also holds the mismatch-recheck throttle, so a fresh cache
    starts with a fresh throttle."""

    def __init__(self):
        self.values: dict[str, tuple[float, object, str | None, float]] = {}
        self.locks: dict[str, asyncio.Lock] = {}
        self.recheck_lock = asyncio.Lock()
        self.recheck_next = 0.0
        self.checked: tuple | None = None    # (broker sample start, ledger fingerprint) of the last stable recheck

    @staticmethod
    def _fresh(hit, ttl: float, error_ttl: float | None) -> bool:
        return bool(hit) and time.time() - hit[0] < (ttl if hit[2] is None or error_ttl is None else error_ttl)

    async def get(self, key: str, fn, ttl: float = BROKER_TTL, error_ttl: float | None = None
                  ) -> tuple[float, object, str | None, float]:
        hit = self.values.get(key)
        if self._fresh(hit, ttl, error_ttl):
            return hit
        async with self.locks.setdefault(key, asyncio.Lock()):
            hit = self.values.get(key)
            if self._fresh(hit, ttl, error_ttl):
                return hit
            started = time.time()
            try:
                value, error = await _call_api(fn), None
            except HTTPException as exc:
                value, error = None, str(exc.detail)
            except Exception as exc:  # the page shows the reason; ledger parts still render
                value, error = None, type(exc).__name__
            hit = (time.time(), value, error, started)
            self.values[key] = hit
            return hit


_cache = _BrokerCache()
_names: dict[str, str] = {}
_name_task: asyncio.Task | None = None


def _assets() -> dict | None:
    a = qmt_service.get_assets()
    if a is None:
        return None
    values = {"cash": float(a.cash), "market_value": float(a.market_value), "total_asset": float(a.total_asset)}
    if not all(math.isfinite(v) for v in values.values()):
        # A NaN would make the whole overview unserializable; show the asset cards as unavailable instead.
        raise HTTPException(status_code=503, detail="柜台资产数值异常（非有限数）")
    return values


async def _fill_names(codes: list[str]) -> None:
    for code in codes[:80]:
        try:
            detail = await _call_api(qmt_service.get_instrument_detail, code)
        except Exception:
            continue                      # busy or disconnected: try again on a later page load
        _names[code] = (detail.get("InstrumentName") if isinstance(detail, dict) else None) or ""
        await asyncio.sleep(0.05)


def _names_for(codes) -> dict[str, str]:
    """Names learned so far; missing ones are looked up once, in the background, one at a time."""
    global _name_task
    codes = sorted(set(codes))
    missing = [c for c in codes if c not in _names]
    if missing and qmt_service.connected and (_name_task is None or _name_task.done()):
        _name_task = asyncio.get_running_loop().create_task(_fill_names(missing))
    return {c: _names[c] for c in codes if _names.get(c)}


def _ledger() -> SharedAccountLedger:
    if not Path(settings.SHARED_ACCOUNT_DB).is_file():
        raise HTTPException(status_code=503, detail="Shared account ledger not initialized")
    return SharedAccountLedger(settings.SHARED_ACCOUNT_DB, settings.ACCOUNT_ID)


async def _read(fn):
    ledger = _ledger()

    def run():
        with ledger.read_only() as db:
            return fn(db)
    try:
        return await asyncio.to_thread(run)
    except AccountBlocked as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _health() -> dict:
    """One reading of the gateway's own connection state, taken after the broker reads of a request, so the header
    and the can-trade line of one response never disagree."""
    last_ping = getattr(qmt_service, "last_ping_at", 0) or 0
    return {"connected": bool(qmt_service.connected), "write_ready": bool(getattr(qmt_service, "write_ready", False)),
            "reason": getattr(qmt_service, "write_block_reason", "") or "原因未知", "last_ping": last_ping,
            "at": time.time()}


def _meta(health: dict | None = None) -> dict:
    health = health or _health()
    label = settings.OPS_LABEL or _DEFAULT_LABELS.get(settings.PORT) or f"端口 {settings.PORT}"
    return {"label": label, "real": "实盘" in label, "port": settings.PORT, "now": health["at"],
            "activity_since": ops_activity.STARTED_AT, "connected": health["connected"],
            "ping_age": round(health["at"] - health["last_ping"], 1) if health["last_ping"] else None}


def _trading(ctrl: dict, calendar: tuple, health: dict) -> dict:
    """Design 6.0, in order; the first failing check is the one-line reason.

    The trading day has three states: confirmed (True), holiday (False), unverified (None, the calendar query
    failed). Like the order path, an unverified day is never green."""
    day = ops_view.today()
    trading_day = day in calendar[1] if isinstance(calendar[1], list) else None
    clock = ops_view.in_session()
    checks = [
        (health["connected"], "柜台已连接", "柜台断开"),
        (health["write_ready"], "QMT 写通道就绪", "QMT 写通道未就绪：" + health["reason"]),
        (settings.TRADING_ENABLED, "进程交易总闸 TRADING_ENABLED",
         "进程交易总闸 TRADING_ENABLED 关闭（改配置后重启网关才能开）"),
        (settings.SHARED_ACCOUNT_MODE == "enforced" and settings.SHARED_ACCOUNT_ORDER_WRITES_ENABLED,
         "共享账户下单写入 SHARED_ACCOUNT_ORDER_WRITES_ENABLED",
         "共享账户下单写入关闭（改配置后重启网关才能开）"),
        (ctrl["trading_enabled"], "账本交易开关", "账本交易开关关闭（要人工调 set_trading()）"),
        (not ctrl["blocked"], "账本未锁定", "账本已锁定，所有策略无法下单"),
        (trading_day is True, "今天是交易日",
         "交易日未核实（交易日历查不到）" if trading_day is None else "今天休市"),
        (clock, "交易时段", "非交易时段"),
    ]
    ok, why = ops_view.can_trade([(c[0], c[2]) for c in checks])
    return {"can_trade": ok, "reason": why, "trading_day": trading_day, "session_clock": clock,
            "in_session": clock and trading_day is True,
            "checks": [{"ok": bool(c[0]), "label": c[1]} for c in checks]}


async def _broker_positions():
    hit = await _cache.get("positions", qmt_service.get_positions)
    rows = hit[1] if isinstance(hit[1], list) else None
    return rows, {"at": hit[0], "error": hit[2] if rows is None else None, "recheck": None}


async def _ledger_and_positions(read_fn):
    """Broker positions and a ledger snapshot that can be compared with each other.

    `read_fn(db)` must return a dict with "instruments" (ops_view.instruments). Cached broker data may predate the
    ledger snapshot (a fill booked in between), so a count difference found on it is rechecked once on a fresh,
    account-wide position read taken after the snapshot, with no ledger transaction open meanwhile; the ledger rows
    of the suspected securities are then read again and must be unchanged. Returns (rows, info, snapshot,
    confirmed): `confirmed` is False when a difference could not be rechecked that way (throttled, failed, or the
    ledger moved), and the page then calls it "待复核" instead of "有差额"."""
    rows, info = await _broker_positions()
    snapped = time.time()
    snap = await _read(read_fn)
    if rows is None:
        return rows, info, snap, True
    codes = ops_view.suspects(snap["instruments"], rows)
    if not codes:
        return rows, info, snap, True
    before = ops_view.fingerprint(snap["instruments"], codes)
    cache = _cache
    hit = cache.values.get("positions")
    if hit and cache.checked == (hit[3], before):        # this very broker sample was already compared with
        info["recheck"] = "stable"                       # these very ledger rows
        return rows, info, snap, True
    async with cache.recheck_lock:
        hit = cache.values.get("positions")
        if not (hit and hit[3] >= snapped and isinstance(hit[1], list)):     # nobody sampled after our snapshot
            if time.time() < cache.recheck_next:
                info["recheck"] = "throttled"
                return rows, info, snap, False
            cache.values.pop("positions", None)
            hit = await cache.get("positions", qmt_service.get_positions)
            cache.recheck_next = time.time() + (RECHECK_GAP if isinstance(hit[1], list) else RECHECK_BACKOFF)
    if not isinstance(hit[1], list):
        info["recheck"] = "failed"
        return rows, info, snap, False
    again = await _read(read_fn)
    stable = ops_view.fingerprint(again["instruments"], codes) == before
    if stable:
        cache.checked = (hit[3], before)
    return hit[1], {"at": hit[0], "error": None, "recheck": "stable" if stable else "changed"}, again, stable


def _hk_view(hit) -> dict:
    """HK Connect holdings per channel: a failing channel never hides the other one's rows."""
    at, value, error = hit[0], hit[1], hit[2]
    if not isinstance(value, dict):
        return {"positions": [], "channels": [], "error": error or "查询失败", "at": at}
    positions, channels = [], []
    for kind, label in _HK_LABELS.items():
        part = value.get(kind) or {"error": "没有返回", "at": at}
        rows = part.get("rows")
        if rows is None:
            channels.append({"channel": kind, "label": label, "status": "error", "error": part.get("error"),
                             "at": part.get("at")})
            continue
        channels.append({"channel": kind, "label": label, "status": "ok" if rows else "empty", "count": len(rows),
                         "at": part.get("at")})
        positions += [{"security": p["stock_code"], "raw_code": p.get("raw_code"), "quantity": p["volume"],
                       "sellable": p["can_use_volume"], "market_value": str(p["market_value"]), "channel": kind}
                      for p in rows]
    return {"positions": positions, "channels": channels, "error": None, "at": at}


def _decorate(rows: list[dict], broker_map: dict | None, day: str, confirmed: bool) -> None:
    configured = set(settings.SHARED_ACCOUNT_TOKENS)
    activity = ops_activity.snapshot()
    for s in rows:
        s["positions"], s["market_value"], s["valuation"] = ops_view.value_positions(s["positions"], broker_map,
                                                                                     confirmed)
        s["equity"] = (str(Decimal(s["accounting_cash"]) + Decimal(s["market_value"]))
                       if s["market_value"] is not None else None)
        s["held_count"] = sum(p["kind"] == "HELD" for p in s["positions"])
        s["mismatch"] = any(p.get("mismatch") for p in s["positions"])
        s["mismatch_pending"] = any(p.get("mismatch_pending") for p in s["positions"])
        s["activity"] = activity.get(s["strategy_id"])
        s["status"] = ops_view.activity_state(s["strategy_id"], configured, s["activity"], s["last_order_at"], day)


def _broker_map(rows):
    return {p["stock_code"]: p for p in rows} if rows is not None else None


@router.get("/overview")
async def overview():
    day = ops_view.today()

    def run(db):
        return {"control": ops_view.control(db), "strategies": ops_view.strategies(db, day),
                "unowned": ops_view.unowned_holdings(db), "instruments": ops_view.instruments(db),
                "corporate_actions": ops_view.corporate_actions(db)}
    broker_positions, positions_info, snap, confirmed = await _ledger_and_positions(run)
    assets = await _cache.get("assets", _assets)
    calendar = await _cache.get("calendar:" + day, lambda: qmt_service.get_trading_calendar("SH", day, day),
                                CALENDAR_TTL, error_ttl=CALENDAR_ERROR_TTL)
    hk = await _cache.get("hk_positions", qmt_service.get_hk_positions,
                          HK_TTL_IN_SESSION if ops_view.in_session() else HK_TTL)
    health = _health()                       # after every broker read of this response
    _decorate(snap["strategies"], _broker_map(broker_positions), day, confirmed)
    recon = (ops_view.reconcile(snap["instruments"], broker_positions, confirmed)
             if broker_positions is not None else None)
    unowned = ops_view.unowned_with_broker(snap["unowned"], snap["instruments"], broker_positions)
    trading = _trading(snap["control"], calendar, health)
    configured = set(settings.SHARED_ACCOUNT_TOKENS)
    pending = ops_view.pending_items(ctrl=snap["control"], trading=trading, strategy_rows=snap["strategies"],
                                     configured=configured, recon=recon, ca=snap["corporate_actions"], unowned=unowned)
    a = assets[1] if isinstance(assets[1], dict) else None
    confirmed_unowned = [u for u in unowned if not u.get("pending")]
    account = {
        "assets": a, "assets_at": assets[0], "assets_error": assets[2],
        # The terminal's own market value already counts reverse repo at face and leaves out HK Connect
        # (11-09 real: 320,903.40 A-shares + 275,000 repo = 595,903.40), so the rest is HK Connect and the like.
        "other_assets": round(a["total_asset"] - a["cash"] - a["market_value"], 2) if a else None,
        "strategy_cash": str(sum(Decimal(s["accounting_cash"]) for s in snap["strategies"])),
        "control": snap["control"],
        "unowned_count": sum(1 for u in confirmed_unowned if not u["repo"]),
        "unowned_pending": sum(1 for u in unowned if u.get("pending")),
        # Without a broker answer the value of these holdings is unknown, not zero.
        "unowned_value": (str(sum((Decimal(u["market_value"]) for u in confirmed_unowned
                                   if not u["repo"] and u["market_value"] is not None), Decimal(0)))
                          if broker_positions is not None else None),
        "repo_value": (str(sum((Decimal(u["market_value"]) for u in confirmed_unowned
                                if u["repo"] and u["market_value"] is not None), Decimal(0)))
                       if broker_positions is not None else None),
    }
    hk_view = _hk_view(hk)
    codes = ([p["security"] for s in snap["strategies"] for p in s["positions"]] + [u["security"] for u in unowned]
             + [p["security"] for p in hk_view["positions"]])
    return ops_view.sanitize({
        "meta": _meta(health), "trading": trading, "account": account, "positions_info": positions_info,
        "strategies": snap["strategies"], "pending": pending, "unowned": unowned, "names": _names_for(codes),
        "hk": hk_view,
    })


@router.get("/strategies/{strategy_id}")
async def strategy(strategy_id: str):
    day = ops_view.today()

    def run(db):
        return {"rows": [s for s in ops_view.strategies(db, day) if s["strategy_id"] == strategy_id],
                "actions": ops_view.corporate_actions(db, strategy_id),
                "journal": ops_view.journal(db, strategy=strategy_id), "instruments": ops_view.instruments(db)}
    broker_positions, positions_info, snap, confirmed = await _ledger_and_positions(run)
    rows = snap["rows"]
    if not rows:
        raise HTTPException(status_code=404, detail="unknown strategy")
    _decorate(rows, _broker_map(broker_positions), day, confirmed)
    s = rows[0]
    return ops_view.sanitize({"meta": _meta(), "strategy": s, "positions_info": positions_info,
                              "corporate_actions": snap["actions"], "journal": snap["journal"],
                              "names": _names_for(p["security"] for p in s["positions"])})


@router.get("/orders")
async def orders(strategy: str | None = None, day_from: str | None = None, day_to: str | None = None,
                 status: str = "all", side: str | None = None, security: str | None = None,
                 limit: int = 100, offset: int = 0):
    result = await _read(lambda db: ops_view.orders(db, strategy=strategy or None, day_from=day_from or None,
                                                    day_to=day_to or None, status=status, side=side or None,
                                                    security=security or None, limit=limit, offset=offset))
    result["names"] = _names_for(o["security"] for o in result["orders"])
    return ops_view.sanitize(result)


@router.get("/orders/{intent_id}")
async def order(intent_id: str):
    result = await _read(lambda db: ops_view.order_detail(db, intent_id))
    if result is None:
        raise HTTPException(status_code=404, detail="unknown order")
    result["names"] = _names_for([result["security"]])
    return ops_view.sanitize(result)


@router.get("/trades")
async def trades(strategy: str | None = None, day_from: str | None = None, day_to: str | None = None,
                 security: str | None = None, side: str | None = None, limit: int = 200, offset: int = 0):
    result = await _read(lambda db: ops_view.trades(db, strategy=strategy or None, day_from=day_from or None,
                                                    day_to=day_to or None, security=security or None, side=side,
                                                    limit=limit, offset=offset))
    result["csv_available"] = True
    result["names"] = _names_for(t["security"] for t in result["trades"])
    return ops_view.sanitize(result)


@router.get("/trades.csv")
async def trades_csv(strategy: str | None = None, day_from: str | None = None, day_to: str | None = None,
                     security: str | None = None, side: str | None = None):
    def export(db):
        result = ops_view.trades(db, strategy=strategy or None, day_from=day_from or None,
                                 day_to=day_to or None, security=security or None, side=side, limit=None)
        fields = ("gateway_port", "trade_day", "traded_time", "strategy_id", "security", "side", "quantity",
                  "order_price_mode", "submitted_price", "execution_price", "execution_price_source", "submitted_price_delta",
                  "reference_price", "reference_price_source", "price_delta", "slippage_bps", "slippage_amount",
                  "quote_status", "quote_tick_time", "quote_dispatch_time", "quote_age_seconds",
                  "quote_bid1", "quote_ask1", "quote_bid1_volume", "quote_ask1_volume",
                  "quote_last", "quote_mid", "quote_mid_slippage_bps", "quote_mid_slippage_amount",
                  "quote_opposite_price", "quote_opposite_slippage_bps", "quote_opposite_slippage_amount",
                  "quote_last_slippage_bps", "quote_last_slippage_amount",
                  "amount", "commission_raw", "intent_id", "request_id", "exchange", "broker_order_id", "broker_trade_id")
        identifiers = ("strategy_id", "security", "intent_id", "request_id", "exchange", "broker_order_id", "broker_trade_id")
        output = StringIO()
        writer = csv.DictWriter(output, fields, extrasaction="ignore")
        writer.writeheader()
        for row in result["trades"]:
            for key in identifiers:
                value = row[key]
                if value and value.lstrip(" ").startswith(("=", "+", "-", "@", "\t", "\r", "\n", "＝", "＋", "－", "＠")):
                    row[key] = "'" + value
            writer.writerow({"gateway_port": settings.PORT, **row})
        return output.getvalue().encode("utf-8-sig")

    data = await _read(export)
    return Response(data, media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="qmt-trades-{settings.PORT}.csv"',
                             "Cache-Control": "no-store"})


@router.get("/journal")
async def journal(strategy: str | None = None, kind: str | None = None, limit: int = 200, offset: int = 0):
    return ops_view.sanitize(await _read(lambda db: ops_view.journal(db, strategy=strategy or None,
                                                                     kind=kind or None, limit=limit, offset=offset)))


def _drift_history() -> list[dict]:
    key = _DRIFT_KEYS.get(settings.PORT)
    try:
        return json.loads(DRIFT_HISTORY.read_text(encoding="utf-8")).get(key, [])[-10:] if key else []
    except (OSError, ValueError, AttributeError):
        return []


def _owner(order: dict, children: dict, remarks: dict) -> tuple[str | None, str]:
    """Who a working broker order belongs to: the ledger child with the same exchange and order id today; failing
    that, the remark is only a guess (a hand order may carry the same text); else nobody."""
    exchange = str(order.get("stock_code") or "").rpartition(".")[2]
    owner = children.get((exchange, str(order.get("order_id") or "")))
    if owner:
        return owner, "child"
    guess = remarks.get(order.get("order_remark") or "")
    return (guess, "remark") if guess else (None, "none")


@router.get("/reconcile")
async def reconcile():
    day = ops_view.today()

    def run(db):
        return {"instruments": ops_view.instruments(db), "control": ops_view.control(db),
                "strategy_cash": str(Decimal(db.execute("SELECT COALESCE(SUM(cash_cents),0) FROM strategies"
                                                        ).fetchone()[0]) / 100),
                "pool_net": ops_view.signed_amount(ops_view.pool_net_cents(db)),
                "remarks": ops_view.order_remarks(db), "children": ops_view.child_owners(db, day)}
    broker_positions, positions_info, snap, confirmed = await _ledger_and_positions(run)
    assets = await _cache.get("assets", _assets)
    working = await _cache.get("orders", lambda: qmt_service.query_orders(False))
    rows = (ops_view.reconcile(snap["instruments"], broker_positions, confirmed)
            if broker_positions is not None else None)
    a = assets[1] if isinstance(assets[1], dict) else None
    cash = None
    if a:
        broker_cash = Decimal(str(a["cash"])).quantize(Decimal("0.01"))
        cash = {"broker_cash": str(broker_cash), "strategy_cash": snap["strategy_cash"],
                "pool_net": snap["pool_net"],
                "diff": str(broker_cash - Decimal(snap["strategy_cash"]) + Decimal(snap["pool_net"]))}
    open_orders = None
    if isinstance(working[1], list):
        open_orders = []
        for o in working[1]:
            if o.get("order_status") in ops_view.TERMINAL_CHILD:
                continue
            owner, basis = _owner(o, snap["children"], snap["remarks"])
            open_orders.append({**o, "owner": owner, "owner_basis": basis,
                                "status_label": ops_view.CHILD_STATUS.get(o.get("order_status"), "未知")})
    codes = [r["security"] for r in rows or []]
    return ops_view.sanitize({
        "meta": _meta(), "positions": rows, "positions_info": positions_info, "control": snap["control"],
        "cash": cash, "assets_at": assets[0], "assets_error": assets[2], "drift_history": _drift_history(),
        "open_orders": open_orders, "orders_at": working[0], "orders_error": working[2] if open_orders is None else None,
        "names": _names_for(codes),
    })


@page_router.get("/ops", include_in_schema=False)
async def page_redirect():
    return RedirectResponse("/ops/")


@page_router.get("/ops/", include_in_schema=False)
async def page():
    return HTMLResponse(PAGE.read_text(encoding="utf-8"), headers={"Cache-Control": "no-store"})
