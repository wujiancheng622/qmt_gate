"""Small external SDK facade for the stable, controller-owned QMT pipe.

This module does not construct an SDK, load a key, connect or retry. A caller
injects an already configured PipeControl and optionally the reviewed SDK's
JSON restorer. SharedOrderCoordinator remains the sole financial authority;
this adapter supplies no strategy allocation, readiness or manifest bypass.
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import re
from typing import Callable

from .pipe_control import PipeControlError, READ_METHODS


_ALIASES = {
    "query_stock_asset": "get_asset",
    "query_stock_positions": "get_positions",
    "query_stock_orders": "query_orders",
    "query_stock_trades": "query_trades",
    "order_stock": "submit_order",
    "cancel_order_stock_sysid": "cancel_order",
}
_UNCERTAIN_CANCEL_PREFIXES = (
    "cancel was not confirmed after",
    "cancel status lookup failed after",
)
_STILL_WORKING_CANCEL = re.compile(
    r"cancel was not confirmed after [1-9][0-9]* lookup\(s\): order (\S+) is still status (\d{2})"
)
_NONTERMINAL_ORDER_STATUSES = frozenset({48, 49, 50, 51, 52, 55})


class CancelStillWorking(TimeoutError):
    """The matched core reply identifies the original order as still working."""


def _uncertain_cancel_message(message: str) -> bool:
    message = message.strip().lower()
    return message.startswith(_UNCERTAIN_CANCEL_PREFIXES) or (
        message.startswith("cancel was not confirmed: order ")
        and " was not found after " in message
    )


class CoreRpcClient:
    """The .65 SDK ``client.call`` seam, without ``call_tracked`` followups.

    ``trade_day`` is an explicit immutable deployment boundary supplied by the
    root controller, not inferred from response timestamps. Financial RPC IDs
    are stable for account/day/method/original remark or original contract.
    An exception is an unknown outcome to reconcile, never a reason to retry.

    Raw response validation may be injected before SDK normalization. SDK
    default account/date/amount fields must not be treated as native evidence.
    Canonical positions stay dictionary-shaped; the actual .65 SDK supports
    this shape through ``BigQmtXtTrader._position_items``.
    """
    def __init__(self, control, account_id: str, trade_day: str, *,
                 restore: Callable | None = None, observe: Callable | None = None):
        if type(account_id) is not str or not account_id.isascii() or not account_id.isdigit():
            raise ValueError("explicit account identity required")
        if type(trade_day) is not str or len(trade_day) != 8 or not trade_day.isascii():
            raise ValueError("explicit YYYYMMDD trade day required")
        datetime.strptime(trade_day, "%Y%m%d")
        if getattr(control, "account_id", None) != account_id or not callable(getattr(control, "call", None)):
            raise ValueError("controller account mismatch")
        self._control = control
        self._account_id, self._trade_day = account_id, trade_day
        self._restore = restore if restore is not None else (lambda value: value)
        self._observe = observe
        self._financial_payloads: dict[str, str] = {}

    @property
    def account_id(self) -> str:
        return self._account_id

    @property
    def trade_day(self) -> str:
        return self._trade_day

    def _request_id(self, method: str, identity: str) -> str:
        body = json.dumps([self.account_id, self.trade_day, method, identity],
                          ensure_ascii=True, separators=(",", ":"))
        return "core:" + hashlib.sha256(body.encode("ascii")).hexdigest()

    def call(self, method: str, params=None, *, account_id=None):
        if (getattr(self._control, "account_id", None) != self.account_id
                or account_id is not None and account_id != self.account_id):
            raise PipeControlError("immutable controller account mismatch")
        if params is None:
            params = {}
        if type(params) is not dict:
            raise ValueError("SDK parameters must be an object")
        # Freeze caller-owned data and preserve JSON number/string types.
        try:
            p = json.loads(json.dumps(params, allow_nan=False, ensure_ascii=True))
        except (TypeError, ValueError, OverflowError, RecursionError):
            raise ValueError("invalid SDK JSON parameters") from None
        for field in ("account_id", "accountID", "acct_id"):
            if field in p and p[field] != self.account_id:
                raise PipeControlError("SDK parameter account mismatch")
        canonical = _ALIASES.get(method, method)
        # Same rule as the core: HK Connect sub-accounts may only be named on a position read.
        if "account_type" in p and p["account_type"] != "STOCK" and not (
                canonical == "get_positions" and p["account_type"] in ("HUGANGTONG", "SHENGANGTONG")):
            raise PipeControlError("only the configured cash-stock account is supported")
        if canonical not in READ_METHODS | {"submit_order", "cancel_order"}:
            raise PipeControlError("method outside coordinator SDK facade")
        identity = None
        if canonical == "submit_order":
            identity = p.get("order_remark")
            if (type(identity) is not str or not identity or len(identity) > 128
                    or type(p.get("order_volume")) is not int
                    or p["order_volume"] <= 0
                    or type(p.get("order_type")) is not int or p["order_type"] not in (23, 24)
                    or type(p.get("price_type")) is not int
                    or type(p.get("price")) not in (int, float, str)):
                raise ValueError("explicit original identity and canonical cash order required")
        elif canonical == "cancel_order":
            if "market" in p:
                if p.pop("market") != "":
                    raise ValueError("SDK cancel market must be empty for this fixed core")
            ids = [p[key] for key in ("order_sys_id", "order_sysid", "order_id") if key in p]
            if not ids or any(type(value) is not str or not value or value != ids[0] for value in ids):
                raise ValueError("one original string contract identity required")
            identity = ids[0]
        request_id = self._request_id(canonical, identity) if identity is not None else None
        if request_id is not None:
            encoded = json.dumps(p, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
            prior = self._financial_payloads.setdefault(request_id, encoded)
            if prior != encoded:
                raise ValueError("original financial identity reused with changed parameters")
        # Exactly one call. Exceptions and failed envelope validation propagate.
        result = self._control.call(canonical, p, request_id=request_id)
        if self._observe is not None:
            self._observe(canonical, result)
        restored = self._restore(result)
        if (canonical == "cancel_order" and isinstance(restored, dict)
                and restored.get("success") is False
                and isinstance(restored.get("message"), str)
                and _uncertain_cancel_message(restored["message"])):
            # The bridge observed no terminal status before its settlement
            # deadline. It has not proved native rejection. Returning this
            # dict would let the .65 SDK collapse it into -1, causing the
            # coordinator to misclassify an uncertain cancel as rejected.
            message = restored["message"].strip()
            observed = _STILL_WORKING_CANCEL.fullmatch(message)
            error = (CancelStillWorking if observed and observed[1] == identity
                     and int(observed[2]) in _NONTERMINAL_ORDER_STATUSES else TimeoutError)
            raise error("cancel outcome remains unconfirmed; reconcile without retry")
        return restored
