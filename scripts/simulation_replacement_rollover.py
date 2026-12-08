"""Reconcile paired replacements and optionally correct confirmed excess on the selected account."""
import argparse
from datetime import datetime, time, timedelta
import json
from pathlib import Path
import re
import sqlite3
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener
from zoneinfo import ZoneInfo

from dotenv import dotenv_values

if __package__:
    from .write_ready_alert import ROOT, send_mail
else:
    from write_ready_alert import ROOT, send_mail


def candidate_strategies(ledger, day):
    with sqlite3.connect(ledger.resolve().as_uri() + "?mode=ro", uri=True) as db:
        return [r[0] for r in db.execute(
            "SELECT DISTINCT strategy_id FROM intents WHERE day=? AND request_id LIKE ? ORDER BY strategy_id",
            (day, "sim-replace:%"),
        )]


def verify_gateway(call, *, real_policy=False):
    meta = call("GET", "/api/v1/ops/overview")["meta"]
    if meta.get("port") != (8003 if real_policy else 8001) or meta.get("real") is not real_policy:
        raise RuntimeError("Gateway identity does not match the selected replacement scope")
    return call("GET", "/health")


def replacement_tokens(settings_file, real_policy):
    if real_policy:
        return {"policy": settings_file.read_text(encoding="utf-8-sig").strip()}
    return json.loads(dotenv_values(settings_file)["SHARED_ACCOUNT_TOKENS_JSON"])


def save_receipt(directory, name, report):
    directory.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=directory, delete=False, mode="w", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    Path(stream.name).replace(directory/name)


def capture_closed_session(now, ledger, settings_file, receipt_root, call, *, real_policy=False):
    """Refresh only today's registered pairs while native trades still cover today."""
    if now.time() < time(15, 5):
        return {"status": "WAIT_FOR_CLOSE"}
    health = verify_gateway(call, real_policy=real_policy)
    if (health.get("real_policy_order_replacement_enabled") is not True if real_policy
            else health.get("simulation_replacement_rollover_version") != 1):
        return {"status": "ROLLOVER_VERSION_UNAVAILABLE"}
    day = now.strftime("%Y%m%d")
    strategies = candidate_strategies(ledger, day)
    if real_policy:
        strategies = [s for s in strategies if s == "policy"]
    if not strategies:
        return {"status": "NO_REPLACEMENTS"}
    tokens = replacement_tokens(settings_file, real_policy)
    observed, errors = [], []
    for strategy in strategies:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", strategy):
            raise RuntimeError("Invalid simulation strategy identity")
        path = f"/api/v1/strategy-accounts/{strategy}"
        review = path + "/simulation-replacement-review?" + urlencode({"day": day})
        try:
            current = call("GET", review, tokens[strategy])
            if current["event_day"] != day:
                raise RuntimeError("Unexpected replacement capture date")
            # A fill in each order can be visible in holdings before the first refresh.
            # A second pass lets both scoped fill receipts inform aggregate reconciliation.
            for _ in range(2):
                for pair in current["orders"]:
                    for role in ("original","replacement"):
                        if pair[f"{role}_state"] == "DONE":
                            continue
                        iid = pair[f"{role}_intent_id"]
                        if not re.fullmatch(r"[0-9a-f]{32}", iid):
                            raise RuntimeError("Invalid simulation order identity")
                        call("POST", f"{path}/orders/{iid}/refresh", tokens[strategy])
                current = call("GET", review, tokens[strategy])
                if current["event_day"] != day:
                    raise RuntimeError("Replacement capture crossed the trading session")
            observed.extend({"strategy": strategy, **row} for row in current["orders"])
        except Exception as exc:
            errors.append({"strategy": strategy, "error": type(exc).__name__})
    result = {"status":"REVIEW_REQUIRED" if errors else "CAPTURED", "original_session":day,
              "observed_at":now.isoformat(), "reviewed":observed, "errors":errors}
    save_receipt(receipt_root, f"close_capture_{day}.json", result)
    return result


def check(today, ledger, settings_file, receipt_root, call, deliver, *, correct=False, notify=True, real_policy=False):
    health = verify_gateway(call, real_policy=real_policy)
    gate = "real_policy_order_replacement_enabled" if real_policy else "simulation_order_replacement_enabled"
    if health.get(gate) is not True:
        return {"status": "DISABLED"}
    if not real_policy and health.get("simulation_replacement_rollover_version") != 1:
        return {"status": "ROLLOVER_VERSION_UNAVAILABLE"}
    today_key = today.strftime("%Y%m%d")
    dates = call("GET", "/api/v1/trading_calendar?" + urlencode({
        "market": "SH", "start_time": (today - timedelta(days=14)).strftime("%Y%m%d"),
        "end_time": today_key,
    }))["calendar"]
    if today_key not in dates:
        return {"status": "NO_VERIFIED_SESSION"}
    previous = max((v for v in dates if v < today_key), default=None)
    if previous is None:
        raise RuntimeError("No confirmed prior trading session")
    strategies = candidate_strategies(ledger, previous)
    if real_policy:
        strategies = [s for s in strategies if s == "policy"]
    if not strategies:
        return {"status": "NO_REPLACEMENTS"}
    tokens = replacement_tokens(settings_file, real_policy)
    observed, errors = [], []
    for strategy in strategies:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", strategy):
            raise RuntimeError("Invalid simulation strategy identity")
        path = f"/api/v1/strategy-accounts/{strategy}/simulation-replacement-"
        query = "?" + urlencode({"day": previous})
        try:
            report = call("POST", path + "rollover" + query, tokens[strategy])
        except Exception as exc:
            errors.append({"strategy": strategy, "error": type(exc).__name__})
            # A failed expiry cannot erase the fills already committed by the gateway.
            try:
                report = call("GET", path + "review" + query, tokens[strategy])
            except Exception:
                continue
        if report["event_day"] != previous:
            raise RuntimeError("Prior-session review returned a different date")
        observed.extend({"strategy": strategy, **row} for row in report["orders"])
    late = [r for r in observed if (r.get("late_original_filled") or 0) > 0 or (r.get("confirmed_excess") or 0) > 0]
    unresolved = [r for r in observed if r["original_state"]!="DONE" or r["replacement_state"]!="DONE"]
    corrections = []
    if correct:
        for row in late:
            if row["strategy"] == "v12" or not row.get("confirmed_excess"):
                continue  # The daily V12 planner will use the full reconciled account.
            strategy, original = row["strategy"], row["original_intent_id"]
            if not re.fullmatch(r"[0-9a-f]{32}", original):
                raise RuntimeError("Invalid original simulation intent")
            path = f"/api/v1/strategy-accounts/{strategy}/orders/{original}/simulation-excess-correction"
            try:
                if row.get("correction"):
                    order = row["correction"]
                else:
                    order = call("POST", path, tokens[strategy])
                if order.get("intent_id") and order.get("state") != "DONE":
                    iid = order["intent_id"]
                    if not re.fullmatch(r"[0-9a-f]{32}", iid):
                        raise RuntimeError("Invalid correction intent")
                    order = call("POST", f"/api/v1/strategy-accounts/{strategy}/orders/{iid}/refresh", tokens[strategy])
                status = "REJECTED" if order.get("local_rejection") else order.get("state", order.get("status"))
                corrections.append({"strategy": strategy, "original_intent_id": original,
                                    "security": row["security"], "result": status, "excess":row["confirmed_excess"],
                                    "filled": order.get("filled"), "intent_id": order.get("intent_id")})
            except Exception as exc:
                errors.append({"strategy": strategy, "error": type(exc).__name__})
    mailed = "NOT_REQUIRED"
    if late and notify:
        receipt_root.mkdir(parents=True, exist_ok=True)
        claimed, prior_mail = [], []
        for row in late:
            original = row["original_intent_id"]
            if not re.fullmatch(r"[0-9a-f]{32}", original):
                raise RuntimeError("Invalid original simulation intent")
            marker = receipt_root / f"late_original_fill_{previous}_{original}.json"
            try:
                with marker.open("x", encoding="utf-8") as f:
                    json.dump({"status": "SENDING"}, f)
            except FileExistsError:
                prior_mail.append(json.loads(marker.read_text(encoding="utf-8"))["status"])
            else:
                claimed.append((row, marker))
        mailed = next((s for s in prior_mail if s != "SENT"), "SENT")
        if claimed:
            try:
                lines = [f"{r['strategy']} {r['security']} {r['side']} "
                         f"原单累计成交 {r.get('original_filled', r.get('late_original_filled'))} 份，"
                         f"补单成交 {r['replacement_filled']} 份，确认超目标 {r.get('confirmed_excess') or 0} 份"
                         for r, _ in claimed]
                for row in corrections:
                    if any(r["original_intent_id"] == row["original_intent_id"] for r, _ in claimed):
                        lines.append(f"{row['strategy']} {row['security']} 修正状态 {row['result']}，"
                                     f"已确认成交 {row['filled'] if row['filled'] is not None else '待核实'} 份")
                deliver(f"{'实盘 Policy' if real_policy else '模拟盘'} {previous} 原单后续成交", "\n".join(lines))
                delivery = "SENT"
            except Exception:
                delivery = "UNCONFIRMED"
            for _, marker in claimed:
                marker.write_text(json.dumps({"status": delivery}), encoding="utf-8")
            if delivery != "SENT":
                mailed = delivery
    uncorrected = [r for r in corrections if r["result"]!="DONE" or r["filled"]!=r["excess"]]
    result = {"status": "REVIEW_REQUIRED" if errors or unresolved or uncorrected or mailed in ("SENDING","UNCONFIRMED") else "CHECKED",
            "original_session": previous, "reviewed": observed, "late": late, "unresolved": unresolved,
            "corrections":corrections, "uncorrected":uncorrected, "errors": errors, "mail": mailed}
    result["observed_at"] = datetime.now(ZoneInfo("Asia/Shanghai")).isoformat()
    result["review_session"] = today_key
    result["gateway"] = "http://127.0.0.1:8003" if real_policy else "http://127.0.0.1:8001"
    save_receipt(receipt_root, f"rollover_check_{previous}_{today_key}.json", result)
    return result


def verify_zero_fill(receipt, original_session, expected, now):
    day = now.astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
    observed = datetime.fromisoformat(receipt["observed_at"])
    if (receipt.get("gateway") != "http://127.0.0.1:8001"
            or receipt.get("original_session") != original_session or original_session >= day
            or receipt.get("review_session") != day or observed.utcoffset() is None
            or observed.astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d") != day or observed > now):
        raise ValueError("Expected a current next-session simulation receipt")
    strategies = {strategy for strategy, _, _ in expected}
    if any(row.get("strategy") in strategies for row in receipt["errors"]):
        raise ValueError("A scoped rollover operation failed")
    for strategy, code, intent in expected:
        matches = [r for r in receipt["reviewed"] if r.get("original_intent_id") == intent]
        if len(matches) != 1:
            raise ValueError("Original intent is missing or repeated in the receipt")
        r = matches[0]
        if (r.get("strategy") != strategy or r.get("security") != code
                or r.get("original_state") != "DONE" or r.get("original_execution") != "NO_FILL"
                or type(r.get("original_filled")) is not int or r["original_filled"] != 0):
            raise ValueError("Original is not verified closed without any fills")
    return {"status":"VERIFIED_ZERO_FILL", "original_session":original_session,
            "review_session":day, "original_count":len(expected)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--correct", action="store_true", help="Submit only confirmed excess corrections on the selected gateway")
    parser.add_argument("--real-policy", action="store_true", help="Use only the real Policy strategy on 8003")
    parser.add_argument("--no-mail", action="store_true", help="Only prepare the next session before open")
    parser.add_argument("--capture-today", action="store_true", help="Refresh today's authorized pairs after close")
    parser.add_argument("--verify-zero-fill", type=Path, metavar="RECEIPT", help="Validate a stored receipt without any gateway call")
    parser.add_argument("--original-session", metavar="YYYYMMDD")
    parser.add_argument("--expected-original", nargs=3, action="append", metavar=("STRATEGY","CODE","INTENT"))
    args = parser.parse_args()
    if args.verify_zero_fill is not None:
        if (args.real_policy or args.correct or args.capture_today or not re.fullmatch(r"[0-9]{8}", args.original_session or "")
                or not args.expected_original):
            parser.error("Receipt validation requires its original session and specific intents")
        try:
            receipt = json.loads(args.verify_zero_fill.read_text(encoding="utf-8"))
            result = verify_zero_fill(receipt, args.original_session, args.expected_original,
                                      datetime.now(ZoneInfo("Asia/Shanghai")))
        except (KeyError, OSError, TypeError, ValueError):
            print(json.dumps({"status":"ZERO_FILL_UNVERIFIED"}))
            raise SystemExit(1) from None
        print(json.dumps(result))
        return
    if args.correct and args.capture_today:
        parser.error("Cannot correct and capture in the same run")
    opener = build_opener(ProxyHandler({}))

    base_url = "http://127.0.0.1:8003" if args.real_policy else "http://127.0.0.1:8001"

    def call(method, path, token=None):
        headers = {"X-Strategy-Token": token} if token else {}
        req = Request(base_url + path, method=method, headers=headers)
        with opener.open(req, timeout=12) as response:
            return json.load(response)

    try:
        now = datetime.now(ZoneInfo("Asia/Shanghai"))
        if args.real_policy:
            common = (ROOT/"data/real_rw/shared_account.sqlite3", ROOT/"data/real_rw/policy-token.txt",
                      ROOT/"runtime/alert/real_policy_replacement_rollover", call)
        else:
            common = (ROOT/"data/shared_account.sqlite3", ROOT/"runtime/service/backend.env",
                      ROOT/"runtime/alert/simulation_replacement_rollover", call)
        result = (capture_closed_session(now, *common, real_policy=args.real_policy) if args.capture_today else
                  check(now.date(), *common, send_mail, correct=args.correct, notify=not args.no_mail,
                        real_policy=args.real_policy))
    except Exception as exc:
        print(json.dumps({"status":"REVIEW_REQUIRED","error":type(exc).__name__}))
        raise SystemExit(1) from None
    print(json.dumps(result, ensure_ascii=False))
    if result["status"] == "REVIEW_REQUIRED":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
