"""Fetch validated FtShare inputs for offline backtests and source reconciliation."""

from __future__ import annotations

import argparse
import json
import os
import re
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

ROOT = "https://market.ft.tech/gateway/api/v1/market/data/"
SHANGHAI = timezone(timedelta(hours=8))
PRICE_ROUTES = {
    "stock": "stock-candlesticks",
    "etf": "etf-candlesticks",
    "index": "index-candlesticks",
    "convertible": "convertible-bond-candlesticks",
}
FACTOR_ROUTES = {"stock": "stock-adjust-factor", "etf": "etf-adjust-factor"}
OHLC = ("open", "high", "low", "close")
SYMBOL = re.compile(r"\d{6}\.(?:SH|SZ|BJ|CSI|XSHG|XSHE|BJSE)")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def get_data(route, params, api_key):
    request = Request(ROOT + route + "?" + urlencode(params), headers={"FTSHARE_API_KEY": api_key})
    with build_opener(NoRedirect()).open(request, timeout=25) as response:
        payload = json.load(response)
    if not isinstance(payload, dict) or payload.get("code") != 200 or "data" not in payload:
        raise ValueError(f"FtShare returned an unsuccessful or malformed response for {route}")
    return payload["data"]


def timestamp(day):
    return int(datetime.combine(day, time.min, SHANGHAI).timestamp() * 1000)


def parse_day(value):
    text = str(value)
    if len(text) == 8 and text.isascii() and text.isdigit():
        text = f"{text[:4]}-{text[4:6]}-{text[6:]}"
    return date.fromisoformat(text)


def number(value):
    amount = Decimal(str(value))
    if not amount.is_finite() or amount <= 0:
        raise ValueError("FtShare returned a nonpositive or nonfinite value")
    return amount


def normalize(rows, start, end):
    result = sorted(rows, key=lambda item: item["trade_date"])
    dates = [item["trade_date"] for item in result]
    if len(dates) != len(set(dates)):
        raise ValueError("FtShare returned duplicate trade dates")
    if any(not start.isoformat() <= day <= end.isoformat() for day in dates):
        raise ValueError("FtShare returned a date outside the requested window")
    return result


def fetch_daily(kind, symbol, start, end, api_key):
    rows = []
    cursor = start
    # Stay below the provider's one-year window and row limit.
    while cursor <= end:
        last = min(end, cursor + timedelta(days=299))
        data = get_data(PRICE_ROUTES[kind], {
            "symbol": symbol,
            "interval_unit": "Day",
            "adjust_kind": "none",
            "since_ts_millis": timestamp(cursor),
            "until_ts_millis": timestamp(last + timedelta(days=1)) - 1,
            "limit": 400,
        }, api_key)
        if not isinstance(data, list):
            raise ValueError(f"FtShare expected a bar array for {symbol}")
        window = []
        for record in data:
            day = datetime.fromtimestamp(record["ts_millis"] / 1000, SHANGHAI).date()
            prices = {field: number(record[field]) for field in OHLC}
            if not prices["low"] <= min(prices["open"], prices["close"]) <= max(
                prices["open"], prices["close"]
            ) <= prices["high"]:
                raise ValueError(f"FtShare invalid OHLC for {symbol} on {day}")
            window.append({"trade_date": day.isoformat(), **{k: str(v) for k, v in prices.items()}})
        rows.extend(normalize(window, cursor, last))
        cursor = last + timedelta(days=1)
    return normalize(rows, start, end)


def fetch_factors(kind, symbol, start, end, api_key):
    route = FACTOR_ROUTES[kind]
    size = 500
    page = 1
    total = None
    rows = []
    while total is None or len(rows) < total:
        payload = get_data(route, {
            "symbol": symbol,
            "start_date": start.strftime("%Y%m%d"),
            "end_date": end.strftime("%Y%m%d"),
            "page": page,
            "page_size": size,
        }, api_key)
        page_rows = payload["records"]
        reported_total = int(payload["total"])
        if (
            payload["pageNum"] != page
            or reported_total < 0
            or (total is not None and reported_total != total)
            or (not page_rows and len(rows) < reported_total)
        ):
            raise ValueError("FtShare cumulative-factor pagination changed or was incomplete")
        total = reported_total
        for row in page_rows:
            if row["symbol"] != symbol:
                raise ValueError("FtShare returned a factor for a different symbol")
            rows.append({
                "trade_date": parse_day(row["trade_date"]).isoformat(),
                "ex_adj_factor": str(number(row["ex_adj_factor"])),
            })
        if len(rows) > total:
            raise ValueError("FtShare returned more factor records than declared")
        page += 1
    return normalize(rows, start, end)


def fetch_calendar(start, end, api_key):
    payload = get_data("time/trading-calendar", {
        "market": "cn",
        "start_date": start.strftime("%Y%m%d"),
        "end_date": end.strftime("%Y%m%d"),
    }, api_key)
    return normalize([
        {"trade_date": parse_day(value).isoformat()} for value in payload["trade_dates"]
    ], start, end)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", choices=("daily", "factors", "calendar"))
    parser.add_argument("--kind", choices=PRICE_ROUTES)
    parser.add_argument("--symbol")
    parser.add_argument("--start", required=True, type=parse_day)
    parser.add_argument("--end", required=True, type=parse_day)
    parser.add_argument("--expect-dates", type=Path, help="JSON array of dates expected from a reference source")
    args = parser.parse_args()
    if args.start > args.end:
        parser.error("--start must not exceed --end")
    if args.dataset != "calendar" and (not args.kind or not args.symbol or not SYMBOL.fullmatch(args.symbol)):
        parser.error("daily and factors require --kind and an explicit --symbol with exchange suffix")
    if args.dataset == "factors" and (args.kind not in FACTOR_ROUTES or args.symbol[-3:] not in (".SH", ".SZ", ".BJ")):
        parser.error("factors require stock or etf and a canonical .SH/.SZ/.BJ symbol")
    if args.dataset == "calendar" and (args.kind or args.symbol):
        parser.error("calendar is the CN market calendar; omit --kind and --symbol")
    api_key = os.environ.get("FTSHARE_API_KEY", "").strip()
    if not api_key:
        parser.error("FTSHARE_API_KEY is required in the process environment")

    try:
        if args.dataset == "calendar":
            rows = fetch_calendar(args.start, args.end, api_key)
        else:
            fetch = fetch_daily if args.dataset == "daily" else fetch_factors
            rows = fetch(args.kind, args.symbol, args.start, args.end, api_key)
        expected = None
        if args.expect_dates:
            raw_dates = json.loads(args.expect_dates.read_text(encoding="utf-8-sig"))
            if not isinstance(raw_dates, list):
                raise ValueError("expected a JSON array of reference dates")
            expected = {parse_day(value).isoformat() for value in raw_dates}
            if not expected or any(not args.start.isoformat() <= day <= args.end.isoformat() for day in expected):
                raise ValueError("expected dates must be nonempty and lie within the requested window")
    except (OSError, ValueError, TypeError, KeyError, InvalidOperation) as exc:
        parser.exit(1, f"FtShare research fetch failed: {exc}\n")

    actual = {row["trade_date"] for row in rows}
    missing = sorted(expected - actual) if expected is not None else None
    extra = sorted(actual - expected) if expected is not None else None
    print(json.dumps({
        "source": "FtShare",
        "dataset": args.dataset,
        "kind": args.kind,
        "symbol": args.symbol,
        "start": args.start.isoformat(),
        "end": args.end.isoformat(),
        "adjustment": "none" if args.dataset == "daily" else None,
        "coverage": "unchecked" if expected is None else "differs" if missing or extra else "matches_reference",
        "missing_dates": missing,
        "extra_dates": extra,
        "rows": rows,
    }, ensure_ascii=False))
    return 2 if missing or extra or (not rows and args.dataset != "calendar") else 0


if __name__ == "__main__":
    raise SystemExit(main())
