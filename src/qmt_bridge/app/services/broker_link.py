"""Is QMT logged in to the broker counter right now?

While QMT is disconnected, an order sent through it is accepted locally and silently never reaches the
counter, while quotes and positions keep returning cached data (measured 2026-10-19 13:13-13:29). Two
independent signals, either one closing the gate:

1. QMT's own message log ``<QMT>/userdata/log/XtClient_Message_<YYYYMMDD>.log`` (the lines shown in
   QMT's message panel, ~100 lines a day). The newest line among these decides:
     closed: "登录失败" (any reason), "服务的连接已断开", "服务重连失败", "存在未登录的账号"
     open:   "账号 [..] 登录成功"
   The text is QMT's, not an API: when QMT is upgraded, check these phrases still appear.
2. The core's account status (query_account_status; 0 = OK, the same codes as the log's
   "setloginstatus"). It may be cached by QMT, so it can only close the gate, never open it.

Unreadable log directory -> closed. No such line in the last few days -> nothing recorded, open.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Callable, Optional

CLOSED_MARKERS = ("登录失败", "服务的连接已断开", "服务重连失败", "存在未登录的账号")
OPEN_MARKER = "登录成功"
_MAX_READ_BYTES = 2_000_000
_DAYS_BACK = 7


def _newest_event(path: Path) -> Optional[tuple[bool, str]]:
    """(is_open, line) of the newest relevant line in one log file, None if it has none."""
    size = path.stat().st_size
    with path.open("rb") as handle:
        if size > _MAX_READ_BYTES:
            handle.seek(size - _MAX_READ_BYTES)
        text = handle.read().decode("utf-8", errors="replace")
    for line in reversed(text.splitlines()):
        if "[msg service]" not in line:
            continue
        if OPEN_MARKER in line and "账号" in line and "登录失败" not in line:
            return True, line
        if any(marker in line for marker in CLOSED_MARKERS):
            return False, line
    return None


def log_state(log_dir: str, today: str, days_back: int = _DAYS_BACK) -> tuple[bool, str]:
    """Open/closed from QMT's message log; today's file first, then earlier days."""
    directory = Path(log_dir)
    if not directory.is_dir():
        return False, f"QMT log directory unreadable: {directory}"
    day = time.strptime(today, "%Y%m%d")
    stamp = time.mktime(day)
    for back in range(days_back + 1):
        name = time.strftime("XtClient_Message_%Y%m%d.log", time.localtime(stamp - back * 86400))
        path = directory / name
        if not path.is_file():
            continue
        try:
            event = _newest_event(path)
        except OSError as exc:
            return False, f"QMT message log unreadable: {exc}"
        if event is not None:
            is_open, line = event
            stamp_text = line[:19]
            if is_open:
                return True, ""
            text = re.sub(r"\d{6,}", "<n>", line.split("msg: ", 1)[-1])      # never echo the account number
            text = text.split(", account:")[0].strip()
            return False, f"broker counter link down (QMT log {stamp_text}: {text[:60]})"
    return True, ""


class BrokerLinkGate:
    """Cached check: ``reason()`` is None when orders may be sent, else why not."""

    def __init__(self, log_dir: str, status_fn: Optional[Callable[[], Optional[int]]] = None,
                 *, ttl: float = 2.0, clock: Callable[[], float] = time.time):
        self.log_dir, self.status_fn, self.ttl, self.clock = log_dir, status_fn, ttl, clock
        self._at = 0.0
        self._reason: Optional[str] = None

    def reason(self) -> Optional[str]:
        now = self.clock()
        if now - self._at < self.ttl and self._at:
            return self._reason
        self._reason = self._check(now)
        self._at = now
        return self._reason

    def _check(self, now: float) -> Optional[str]:
        is_open, why = log_state(self.log_dir, time.strftime("%Y%m%d", time.localtime(now)))
        if not is_open:
            return why
        if self.status_fn is not None:
            try:
                status = self.status_fn()
            except Exception:
                status = None   # core unreachable: the write-ready checks already cover that
            if status is not None and status != 0:
                return f"broker account status {status} (0 = logged in)"
        return None
