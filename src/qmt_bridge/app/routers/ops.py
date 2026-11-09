"""Read-only operator page for the shared account: GET /ops/ and GET /api/v1/ops/*.

Only GET routes, only from this machine. The ledger is read through SharedAccountLedger.read_only() (mode=ro);
broker data comes from the plain position/asset/order queries, cached for 10 s and never through
account_snapshot()/refresh(), which reconcile and may write or lock the ledger. Mounted only for QMT_ROLE=full with
the shared account on. Design: docs/analysis/gateway-dashboard-design-20261108.md.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
import json
import logging
from pathlib import Path
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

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
# The test client reports this host; a real socket peer never does.
_LOCAL_HOSTS = frozenset(("127.0.0.1", "::1", "testclient"))


def _local_only(request: Request) -> None:
    if (request.client.host if request.client else "") not in _LOCAL_HOSTS:
        raise HTTPException(status_code=403, detail="operator page is local only")


router = APIRouter(dependencies=[Depends(_local_only)])
page_router = APIRouter(dependencies=[Depends(_local_only)])


class _BrokerCache:
    """One query at a time per kind; everyone else gets the same answer for `ttl` seconds (errors included)."""

    def __init__(self):
        self.values: dict[str, tuple[float, object, str | None]] = {}
        self.locks: dict[str, asyncio.Lock] = {}

    async def get(self, key: str, fn, ttl: float = BROKER_TTL) -> tuple[float, object, str | None]:
        hit = self.values.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit
        async with self.locks.setdefault(key, asyncio.Lock()):
            hit = self.values.get(key)
            if hit and time.time() - hit[0] < ttl:
                return hit
            try:
                value, error = await _call_api(fn), None
            except HTTPException as exc:
                value, error = None, str(exc.detail)
            except Exception as exc:  # the page shows the reason; ledger parts still render
                value, error = None, type(exc).__name__
            hit = (time.time(), value, error)
            self.values[key] = hit
            return hit


_cache = _BrokerCache()
_names: dict[str, str] = {}
_name_task: asyncio.Task | None = None


def _assets() -> dict | None:
    a = qmt_service.get_assets()
    if a is None:
        return None
    return {"cash": float(a.cash), "market_value": float(a.market_value), "total_asset": float(a.total_asset)}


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


def _meta() -> dict:
    label = settings.OPS_LABEL or _DEFAULT_LABELS.get(settings.PORT) or f"端口 {settings.PORT}"
    last_ping = getattr(qmt_service, "last_ping_at", 0) or 0
    return {"label": label, "real": "实盘" in label, "port": settings.PORT, "now": time.time(),
            "activity_since": ops_activity.STARTED_AT, "connected": bool(qmt_service.connected),
            "ping_age": round(time.time() - last_ping, 1) if last_ping else None}


def _trading(ctrl: dict, calendar: tuple) -> dict:
    """Design 6.0, in order; the first failing check is the one-line reason."""
    day = ops_view.today()
    trading_day = None if calendar[1] is None else day in calendar[1]
    in_session = ops_view.in_session() and trading_day is not False
    reason = getattr(qmt_service, "write_block_reason", "") or "原因未知"
    checks = [
        (bool(qmt_service.connected), "柜台已连接", "柜台断开"),
        (bool(getattr(qmt_service, "write_ready", False)), "QMT 写通道就绪", "QMT 写通道未就绪：" + reason),
        (settings.TRADING_ENABLED, "进程交易总闸 TRADING_ENABLED",
         "进程交易总闸 TRADING_ENABLED 关闭（改配置后重启网关才能开）"),
        (settings.SHARED_ACCOUNT_MODE == "enforced" and settings.SHARED_ACCOUNT_ORDER_WRITES_ENABLED,
         "共享账户下单写入 SHARED_ACCOUNT_ORDER_WRITES_ENABLED",
         "共享账户下单写入关闭（改配置后重启网关才能开）"),
        (ctrl["trading_enabled"], "账本交易开关", "账本交易开关关闭（要人工调 set_trading()）"),
        (not ctrl["blocked"], "账本未锁定", "账本已锁定，所有策略无法下单"),
        (in_session, "交易时段", "非交易时段"),
    ]
    ok, why = ops_view.can_trade([(c[0], c[2]) for c in checks])
    return {"can_trade": ok, "reason": why, "in_session": in_session, "trading_day": trading_day,
            "checks": [{"ok": bool(c[0]), "label": c[1]} for c in checks]}


async def _broker_positions():
    hit = await _cache.get("positions", qmt_service.get_positions)
    rows = hit[1] if isinstance(hit[1], list) else None
    return rows, {"at": hit[0], "error": hit[2] if rows is None else None}


async def _snapshot(day: str):
    def run(db):
        return {"control": ops_view.control(db), "strategies": ops_view.strategies(db, day),
                "unowned": ops_view.unowned_holdings(db), "instruments": ops_view.instruments(db),
                "corporate_actions": ops_view.corporate_actions(db)}
    return await _read(run)


def _decorate(rows: list[dict], broker_map: dict | None, day: str) -> None:
    configured = set(settings.SHARED_ACCOUNT_TOKENS)
    activity = ops_activity.snapshot()
    for s in rows:
        s["positions"], s["market_value"] = ops_view.value_positions(s["positions"], broker_map)
        s["equity"] = (str(Decimal(s["accounting_cash"]) + Decimal(s["market_value"]))
                       if s["market_value"] is not None else None)
        s["held_count"] = sum(p["kind"] == "HELD" for p in s["positions"])
        s["mismatch"] = any(p.get("mismatch") for p in s["positions"])
        s["activity"] = activity.get(s["strategy_id"])
        s["status"] = ops_view.activity_state(s["strategy_id"], configured, s["activity"], s["last_order_at"], day)


@router.get("/overview")
async def overview():
    day = ops_view.today()
    broker_positions, positions_info = await _broker_positions()
    assets = await _cache.get("assets", _assets)
    calendar = await _cache.get("calendar:" + day, lambda: qmt_service.get_trading_calendar("SH", day, day), 3600)
    snap = await _snapshot(day)
    broker_map = {p["stock_code"]: p for p in broker_positions} if broker_positions is not None else None
    _decorate(snap["strategies"], broker_map, day)
    recon = ops_view.reconcile(snap["instruments"], broker_positions) if broker_positions is not None else None
    unowned = ops_view.unowned_with_broker(snap["unowned"], snap["instruments"], broker_positions)
    trading = _trading(snap["control"], calendar)
    configured = set(settings.SHARED_ACCOUNT_TOKENS)
    pending = ops_view.pending_items(ctrl=snap["control"], trading=trading, strategy_rows=snap["strategies"],
                                     configured=configured, recon=recon, ca=snap["corporate_actions"], unowned=unowned)
    a = assets[1] if isinstance(assets[1], dict) else None
    hk = await _cache.get("hk_positions", qmt_service.get_hk_positions, 60)
    account = {
        "assets": a, "assets_at": assets[0], "assets_error": assets[2],
        # The terminal's own market value already counts reverse repo at face and leaves out HK Connect
        # (11-09 real: 320,903.40 A-shares + 275,000 repo = 595,903.40), so the rest is HK Connect and the like.
        "other_assets": round(a["total_asset"] - a["cash"] - a["market_value"], 2) if a else None,
        "strategy_cash": str(sum(Decimal(s["accounting_cash"]) for s in snap["strategies"])),
        "control": snap["control"],
        "unowned_count": sum(1 for u in unowned if not u["repo"]),
        "unowned_value": str(sum((Decimal(u["market_value"]) for u in unowned
                                  if not u["repo"] and u["market_value"] is not None), Decimal(0))),
        "repo_value": str(sum((Decimal(u["market_value"]) for u in unowned
                               if u["repo"] and u["market_value"] is not None), Decimal(0))),
    }
    hk_rows = [{"security": p["stock_code"], "quantity": p["volume"], "sellable": p["can_use_volume"],
                "market_value": str(p["market_value"]), "channel": p["account_type"]} for p in hk[1] or []]
    codes = ([p["security"] for s in snap["strategies"] for p in s["positions"]] + [u["security"] for u in unowned]
             + [p["security"] for p in hk_rows])
    return ops_view.sanitize({
        "meta": _meta(), "trading": trading, "account": account, "positions_info": positions_info,
        "strategies": snap["strategies"], "pending": pending, "unowned": unowned, "names": _names_for(codes),
        "hk": {"positions": hk_rows, "error": hk[2], "at": hk[0]},
    })


@router.get("/strategies/{strategy_id}")
async def strategy(strategy_id: str):
    day = ops_view.today()
    broker_positions, positions_info = await _broker_positions()

    def run(db):
        rows = [s for s in ops_view.strategies(db, day) if s["strategy_id"] == strategy_id]
        return rows, ops_view.corporate_actions(db, strategy_id), ops_view.journal(db, strategy=strategy_id)
    rows, actions, journal = await _read(run)
    if not rows:
        raise HTTPException(status_code=404, detail="unknown strategy")
    broker_map = {p["stock_code"]: p for p in broker_positions} if broker_positions is not None else None
    _decorate(rows, broker_map, day)
    s = rows[0]
    return ops_view.sanitize({"meta": _meta(), "strategy": s, "positions_info": positions_info,
                              "corporate_actions": actions, "journal": journal,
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
                 security: str | None = None, limit: int = 200, offset: int = 0):
    result = await _read(lambda db: ops_view.trades(db, strategy=strategy or None, day_from=day_from or None,
                                                    day_to=day_to or None, security=security or None,
                                                    limit=limit, offset=offset))
    result["names"] = _names_for(t["security"] for t in result["trades"])
    return ops_view.sanitize(result)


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


@router.get("/reconcile")
async def reconcile():
    broker_positions, positions_info = await _broker_positions()
    assets = await _cache.get("assets", _assets)
    working = await _cache.get("orders", lambda: qmt_service.query_orders(False))

    def run(db):
        return {"instruments": ops_view.instruments(db), "control": ops_view.control(db),
                "strategy_cash": str(Decimal(db.execute("SELECT COALESCE(SUM(cash_cents),0) FROM strategies"
                                                        ).fetchone()[0]) / 100),
                "allocated": ops_view.allocated_from_unallocated(db), "remarks": ops_view.order_remarks(db)}
    snap = await _read(run)
    rows = ops_view.reconcile(snap["instruments"], broker_positions) if broker_positions is not None else None
    a = assets[1] if isinstance(assets[1], dict) else None
    cash = None
    if a:
        broker_cash = Decimal(str(a["cash"])).quantize(Decimal("0.01"))
        cash = {"broker_cash": str(broker_cash), "strategy_cash": snap["strategy_cash"],
                "allocated": snap["allocated"],
                "diff": str(broker_cash - Decimal(snap["strategy_cash"]) + Decimal(snap["allocated"]))}
    open_orders = None
    if isinstance(working[1], list):
        open_orders = [{**o, "owner": snap["remarks"].get(o.get("order_remark") or ""),
                        "status_label": ops_view.CHILD_STATUS.get(o.get("order_status"), "未知")}
                       for o in working[1] if o.get("order_status") not in ops_view.TERMINAL_CHILD]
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
