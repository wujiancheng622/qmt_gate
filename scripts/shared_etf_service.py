"""Bounded two-ETF simulation service, using only strategy-scoped order writes.

The fixed test rule holds 100 shares of the stronger five-completed-session
ETF (510300/510500); it is not R5 and makes no profitability claim. At most
one rotation per trading day. Never sell today's T+1-unavailable shares.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, time as clock_time
from decimal import Decimal
import json
import os
from pathlib import Path
import time
from zoneinfo import ZoneInfo

from dotenv import dotenv_values
from qmt_bridge.sdk import QMTClient, QMTClientConfig, OrderNotSubmittedError

ROOT = Path(__file__).resolve().parents[1]
OWNER = "etf_probe"
POOL = ("510300.SH", "510500.SH")
ZONE = ZoneInfo("Asia/Shanghai")
MAX_NOTIONAL = Decimal("1000")


async def recover_display(client, token, state, now):
    """Confirm recovery using gateway/ledger GETs, including outside sessions.

    No native holdings, cash, refresh or write is used by this display check.
    Merely waiting for a session cannot erase a real fault.
    """
    health = await client.get_health()
    if health.get("connected") is not True or "模拟" not in str(health.get("server_package_dir", "")):
        raise RuntimeError("simulation gateway is unavailable")
    pending = await client.get_strategy_pending_intents(OWNER, token)
    last = state.get("last_submission", {}).get("intent_id")
    progress = await client.get_strategy_order(OWNER, token, last) if last else None
    state["pending"] = pending["intents"]
    state["last_order_pending"] = any(r["intent_id"] == last for r in pending["intents"])
    if progress:
        state["last_submission"]["status"] = progress["state"]
    if not pending["intents"] and (not last or progress["state"] == "DONE"):
        if state.get("last_error"):
            state["last_recovered_error"] = state.pop("last_error")
        state["consecutive_failures"] = 0
        state["last_successful_reconciliation_at"] = now.isoformat()


def broker_session(now: datetime) -> bool:
    """Do not reconcile overnight/maintenance snapshots as active holdings."""
    local = now.astimezone(ZONE)
    return local.weekday() < 5 and (
        clock_time(9,30) <= local.time() < clock_time(11,30)
        or clock_time(13) <= local.time() < clock_time(15))


def pick(bars_by_code: dict, today: str) -> tuple[str, dict]:
    scores = {}
    for code in POOL:
        points = {}
        for row in bars_by_code[code]:
            day = datetime.fromtimestamp(row["time"] / 1000, ZONE).strftime("%Y%m%d")
            if day >= today:
                continue
            value = Decimal(str(row["close"]))
            if day in points or not value.is_finite() or value <= 0:
                raise ValueError("invalid completed daily history")
            points[day] = value
        dates = sorted(points)[-6:]
        if len(dates) != 6:
            raise ValueError("six completed sessions required")
        scores[code] = points[dates[-1]] / points[dates[0]] - 1
    return max(POOL, key=lambda code: (scores[code], code)), {k: str(v) for k,v in scores.items()}


def action(view: dict, winner: str) -> tuple[str, str] | None:
    if view.get("blocked") or view.get("trading_enabled") is not True:
        raise RuntimeError("shared account disabled or blocked")
    held = [p for p in view["positions"] if p["quantity"] > 0]
    if len(held) > 1 or any(p["security"] not in POOL or p["quantity"] != 100 for p in held):
        raise RuntimeError("unexpected test holdings; operator reconciliation required")
    if not held:
        return "BUY", winner
    current = held[0]
    if current["security"] == winner or current["sellable"] < 100:
        return None
    return "SELL", current["security"]


def confirmed_zero_cancel(progress: dict | None, side: str, code: str, day: str) -> bool:
    """Only a fully bound, zero-fill cancellation permits one new attempt."""
    if not progress or (progress.get("strategy_id") != OWNER
                        or progress.get("state") != "DONE" or progress.get("filled") != 0
                        or progress.get("side") != side or progress.get("security") != code
                        or progress.get("trade_day") != day or progress.get("quantity") != 100):
        return False
    children = progress.get("children", [])
    return bool(children) and sum(c.get("quantity", 0) for c in children) == 100 and all(
        c.get("status") == 54 and c.get("reported_filled") == 0 for c in children)


def save(path: Path, state: dict) -> None:
    state["heartbeat"] = datetime.now(ZONE).isoformat()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


async def run(args) -> None:
    if bool(args.validation_rotation_day) != bool(args.validation_target):
        raise ValueError("validation day and target must be supplied together")
    if args.validation_rotation_day:
        datetime.strptime(args.validation_rotation_day, "%Y%m%d")
        if args.validation_target not in POOL:
            raise ValueError("validation target must be one of the two authorized ETFs")
    values = dotenv_values(ROOT / ".env")
    if values.get("SHARED_ACCOUNT_MODE") != "enforced" or values.get("SHARED_ACCOUNT_ORDER_WRITES_ENABLED", "").lower() != "true":
        raise RuntimeError("requires the unified enforced writer")
    if not args.simulation_confirmed:
        raise RuntimeError("explicit simulation confirmation required")
    account = values["ACCOUNT_ID"]
    token = json.loads(values["SHARED_ACCOUNT_TOKENS_JSON"])[OWNER]
    path = ROOT / "data/shared_etf_service.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    # A held byte-range lock survives accidental duplicate launches and is
    # released by Windows itself if the process terminates unexpectedly.
    import msvcrt
    with (ROOT / "data/shared_etf_service.lock").open("a+b") as lock:
        if lock.tell() == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"requests": {}, "completed_days": []}
        state.setdefault("pending_since", {})
        state.setdefault("cancel_attempted", [])
        if state.get("account_id", account) != account:
            raise RuntimeError("service state belongs to another physical account")
        state.update(pid=os.getpid(), account_id=account, strategy_id=OWNER, status="STARTING",
                     validation_rotation_day=args.validation_rotation_day,validation_target=args.validation_target)
        client = QMTClient(QMTClientConfig(timeout=20, max_retries=1))
        if account != "8880656477":
            raise RuntimeError("service state is not the explicitly confirmed simulation account")
        started = time.monotonic()
        failures = 0
        # Clean up stale persisted display fields on restart, but verify the
        # authenticated ledger first. Failure is preserved for the main loop.
        if state.get("last_error") and not broker_session(datetime.now(ZONE)):
            try:
                await recover_display(client, token, state, datetime.now(ZONE))
            except Exception:
                pass
        while not args.seconds or time.monotonic() - started < args.seconds:
            now = datetime.now(ZONE)
            day = now.strftime("%Y%m%d")
            if not broker_session(now):
                state["status"] = "WAITING_SESSION"
                save(path,state)
                if args.once:
                    return
                await asyncio.sleep(10)
                continue
            try:
                health = await client.get_health()
                if (health.get("connected") is not True
                        or "模拟" not in str(health.get("server_package_dir", ""))):
                    raise RuntimeError("runtime is not the explicitly confirmed simulation terminal")
                pending = await client.get_strategy_pending_intents(OWNER, token)
                for row in pending["intents"]:
                    identity = row["intent_id"]
                    progress = await client.refresh_strategy_order(OWNER, token, identity)
                    first_seen = state["pending_since"].setdefault(identity, time.time())
                    if (progress.get("reason") == "BROKER_ORDER_STILL_WORKING"
                            and time.time() - first_seen >= 90
                            and identity not in state["cancel_attempted"]):
                        # Persist one cancel attempt before HTTP too. A cancel
                        # ACK never releases resources; refresh proves finality.
                        state["cancel_attempted"].append(identity)
                        save(path,state)
                        state["last_cancel"] = await client.cancel_strategy_order(OWNER,token,identity)
                pending = await client.get_strategy_pending_intents(OWNER, token)
                view = await client.get_strategy_account(OWNER, token)
                state["account"] = view
                state["pending"] = pending["intents"]
                last = state.get("last_submission", {}).get("intent_id")
                last_progress = None
                state["last_order_pending"] = any(r["intent_id"] == last for r in pending["intents"])
                # Clear current fault indicators only after a successful
                # authenticated reconciliation, never on a clock-only wait.
                if last and not state["last_order_pending"]:
                    last_progress = await client.get_strategy_order(OWNER, token, last)
                    state["last_submission"]["status"] = last_progress["state"]
                if state.get("last_error"):
                    state["last_recovered_error"] = state.pop("last_error")
                state["consecutive_failures"] = 0
                state["last_successful_reconciliation_at"] = now.isoformat()
                in_session = now.weekday() < 5 and (
                    clock_time(9,35) <= now.time() < clock_time(11,25)
                    or clock_time(13,5) <= now.time() < clock_time(14,40))
                state["status"] = "RUNNING" if in_session else "WAITING_SESSION"
                if state.get("operator_hold_reason"):
                    # A discovered accounting discrepancy survives process
                    # restarts. Continue reads/recovery, but never send a new
                    # order until an operator has reconciled and cleared it.
                    state["status"] = "WAITING_OPERATOR_REVIEW"
                elif in_session and not pending["intents"] and day not in state["completed_days"]:
                    calendar = await client.get_trading_calendar("SH", day, day)
                    if day not in calendar:
                        raise RuntimeError("exchange calendar does not confirm the day")
                    history = {}
                    for code in POOL:
                        history[code] = (await client.get_kline(code, period="1d", count=10, dividend_type="none", fill_data=False, download=False))["bars"]
                    winner, scores = pick(history, day)
                    state["signal_winner"] = winner
                    if args.validation_rotation_day == day:
                        # A dated execution-only scenario authorized by the
                        # user; retain the genuine signal separately and never
                        # claim that this forced target is a profitable signal.
                        winner = args.validation_target
                        state["t_plus_one_evidence"] = {"day":day,"positions":view["positions"],"target":winner}
                    state.update(winner=winner, momentum_5=scores)
                    planned = action(view, winner)
                    if planned:
                        side, code = planned
                        key = f"etfsvc:{day}:{side}:{code}"
                        if confirmed_zero_cancel(last_progress, side, code, day):
                            prior = last_progress.get("request_id")
                            if prior == key:
                                key += ":retry1"
                            elif prior == key + ":retry1":
                                state.update(status="STOPPED_KNOWN_UNFILLED",
                                             last_error="confirmed zero-fill retry exhausted; operator required")
                                save(path, state)
                                return
                        # Persist exact economics before HTTP; a lost response
                        # can only replay this same request, never a new price.
                        body = state["requests"].get(key)
                        if body is None:
                            tick = await client.get_tick(code)
                            detail = await client.get_instrument_info(code)
                            quote = tick["askPrice" if side == "BUY" else "bidPrice"][0]
                            price = Decimal(str(quote))
                            step = Decimal(str(detail["PriceTick"]))
                            price = (price / step).to_integral_value() * step
                            retry_market = key.endswith(":retry1")
                            worst_price = Decimal(str(detail["UpStopPrice"])) if retry_market else price
                            if (not price.is_finite() or price <= 0 or price*100 > MAX_NOTIONAL and side == "BUY"
                                    or price*100 + 10 > Decimal(view["available_cash"]) and side == "BUY"):
                                raise RuntimeError("test order exceeds its 1000 CNY size or cash ceiling")
                            if (not worst_price.is_finite() or worst_price <= 0
                                    or side == "BUY" and (worst_price*100 > MAX_NOTIONAL
                                        or worst_price*100+10 > Decimal(view["available_cash"]))):
                                raise RuntimeError("bounded retry exceeds the authoritative price/cash ceiling")
                            body = {"request_id":key,"stock_code":code,"volume":100,
                                    "direction":23 if side == "BUY" else 24,
                                    "limit_price":"0" if retry_market else str(price),"fee_ceiling":"10",
                                    "order_remark":f"ETFS:{day}:{side}:{code}"}
                            if retry_market:
                                body["send_price"] = "0"
                                body["order_remark"] += ":retry1"
                            state["requests"][key] = body
                            save(path,state)
                        try:
                            reply = await client.submit_strategy_order(OWNER, token, body)
                        except OrderNotSubmittedError as exc:
                            state.update(status="ADMISSION_REJECTED",last_error=str(exc))
                            state["completed_days"].append(day)
                        else:
                            state["last_submission"] = reply
                            # An ACK/UNKNOWN is not a completed buy or rotation.
                    elif any(p["quantity"] > 0 for p in view["positions"]):
                        if any(p["quantity"] > 0 and p["security"] == winner for p in view["positions"]):
                            state["completed_days"].append(day)
                        else:
                            state["status"] = "WAITING_T_PLUS_ONE"
                failures = 0
            except Exception as exc:
                failures += 1
                state.update(status="WAITING_RECOVERY",last_error=str(exc),consecutive_failures=failures)
                # Transport/data failures never generate another request.
                if failures >= 12:
                    state["status"] = "STOPPED_FAULT"
                    save(path,state)
                    raise
            save(path,state)
            if args.once:
                return
            await asyncio.sleep(10)
        state["status"] = "STOPPED_DURATION"
        save(path,state)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulation-confirmed", action="store_true")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--seconds", type=int, default=0)
    parser.add_argument("--validation-rotation-day", default="")
    parser.add_argument("--validation-target", default="")
    asyncio.run(run(parser.parse_args()))
