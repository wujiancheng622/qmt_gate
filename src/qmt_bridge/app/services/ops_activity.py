"""Who has been calling the gateway: in-memory only, for the read-only operator page (/ops/).

The gateway writes no access log, so "is this strategy running" can only come from here. Nothing is persisted: a
restart starts from zero, and the page says since when it has been counting. Only time, method, the last path segment
and the status code are kept; never headers, bodies or tokens.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

STARTED_AT = time.time()
_PREFIX = "/api/v1/strategy-accounts/"
_CALLS = frozenset(("orders", "events", "intents", "trades", "holdings", "refresh", "cancel"))
_lock = threading.Lock()
_activity: dict[str, dict] = {}


def _today() -> str:
    return datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")


def _entry(strategy: str) -> dict:
    row = _activity.get(strategy)
    today = _today()
    if row is None:
        row = _activity[strategy] = {"last_seen": None, "last_call": None, "last_status": None, "ws": 0}
    if row.get("day") != today:
        row.update(day=today, calls_today=0, client_errors_today=0, server_errors_today=0)
    return row


def record_http(path: str, method: str, status: int, known: set[str] | frozenset[str]) -> None:
    """Called by the HTTP middleware; ignores everything but /strategy-accounts/{configured id}/...

    Only a successful (2xx) call proves the strategy itself was there: a wrong token also reaches this path with
    the strategy's name in it. Failed calls are counted, but do not make the strategy "online"."""
    if not path.startswith(_PREFIX):
        return
    parts = path[len(_PREFIX):].split("/")
    strategy = parts[0]
    if strategy not in known:
        return
    tail = next((p for p in reversed(parts[1:]) if p in _CALLS), "account")
    with _lock:
        row = _entry(strategy)
        row.update(last_call=f"{method} {tail}", last_status=status)
        if 200 <= status < 300:
            row["last_seen"] = time.time()
        row["calls_today"] += 1
        if 400 <= status < 500:
            row["client_errors_today"] += 1
        elif status >= 500:
            row["server_errors_today"] += 1


def ws_opened(strategy: str) -> None:
    with _lock:
        row = _entry(strategy)
        row["ws"] += 1
        row["last_seen"] = time.time()


def ws_closed(strategy: str) -> None:
    with _lock:
        row = _entry(strategy)
        row["ws"] = max(0, row["ws"] - 1)
        row["last_seen"] = time.time()


def snapshot() -> dict[str, dict]:
    with _lock:
        return {name: dict(_entry(name)) for name in list(_activity)}
