"""Market query contracts and configurable per-request resource limits.

There are no strategy names, retention assumptions or account permissions here.
Limits describe one deployed adapter, not which history a consumer may use.
"""
from dataclasses import dataclass, fields
from datetime import datetime, timedelta
from numbers import Real
import math

from .pipe_control import PipeControlError

BAR_PERIODS = frozenset(("1m", "5m", "15m", "30m", "60m", "1d", "2d", "1w", "1mon"))
ADJUSTMENTS = frozenset(("none", "front", "back", "front_ratio", "back_ratio"))


class BarQueryError(PipeControlError, ValueError):
    """Invalid query or resource budget; HTTP treats it as caller input."""


@dataclass(frozen=True)
class BarReadLimits:
    """Defaults match the currently deployed core's request envelope.

    Operators may tighten these budgets. Increasing a budget cannot extend a
    backend's real capability. Response size is a separate local budget: the
    native positive-count cap is not a cap on count=-1 result rows. The local
    response budget counts all symbols and overlapping pages together.
    """
    max_symbols: int = 20
    max_count: int = 5000
    max_all_symbols: int = 4
    max_all_intraday_days: int = 7
    max_all_daily_days: int = 3660
    max_response_rows: int = 100000
    max_requests: int = 128

    def __post_init__(self):
        for field in fields(self):
            value = getattr(self, field.name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{field.name} must be a positive integer")


def validate_bar_read(params, limits):
    """Validate the caller's query without rewriting its data semantics."""
    p = dict(params)
    period = p.get("period", "1d")
    if period not in BAR_PERIODS:
        raise BarQueryError("unsupported market-data period")
    if period == "1mon":
        # 2026-11-09 real terminal, twice: one 1mon read (A share or HK) hung the
        # native reader and every dated bar read timed out for ~5 minutes after.
        raise BarQueryError("1mon is disabled: it stalls the terminal's bar reader; aggregate 1d bars instead")
    codes = p.get("stock_list")
    if (type(codes) is not list or not 1 <= len(codes) <= limits.max_symbols
            or any(type(code) is not str or not code.strip() for code in codes)):
        raise BarQueryError("explicit securities exceed the adapter's query budget")
    count = p.get("count", -1)
    if type(count) is not int or count != -1 and not 1 <= count <= limits.max_count:
        raise BarQueryError("count exceeds the adapter's query budget")
    if p.get("dividend_type", "none") not in ADJUSTMENTS:
        raise BarQueryError("unsupported native adjustment mode")
    if "fill_data" in p and type(p["fill_data"]) is not bool:
        raise BarQueryError("fill_data must be a boolean")
    if "subscribe" in p and p["subscribe"] is not None and type(p["subscribe"]) is not bool:
        raise BarQueryError("subscribe must be a boolean or omitted")
    if p.get("subscribe") is None:
        p.pop("subscribe", None)
    if p.get("download", False) is not False:
        raise BarQueryError("data preparation requires a separate authorized capability")
    p.pop("download", None)
    bounds = []
    for name in ("start_time", "end_time"):
        value = p.get(name, "")
        if value is None:
            value = ""
            p[name] = value
        if type(value) is not str or value and (not value.isascii() or not value.isdigit() or len(value) not in (8, 14)):
            raise BarQueryError("market-data dates must be YYYYMMDD or YYYYMMDDhhmmss")
        try:
            bounds.append(datetime.strptime(value, "%Y%m%d" if len(value) == 8 else "%Y%m%d%H%M%S") if value else None)
        except ValueError:
            raise BarQueryError("invalid market-data date") from None
    first, last = bounds
    if first and last:
        end_label = p["end_time"] + "235959" if len(p["end_time"]) == 8 else p["end_time"]
        if p["start_time"].ljust(14, "0") > end_label:
            raise BarQueryError("market-data window is reversed")
    if count == -1 and (not first or not last):
        raise BarQueryError("count=-1 requires an explicit bounded window")
    return p


def validate_core_bar_read(params, limits):
    """Validate one native page, rather than restricting a logical interval."""
    p = validate_bar_read(params, limits)
    if p.get("count", -1) == -1:
        first = datetime.strptime(p["start_time"][:8], "%Y%m%d")
        last = datetime.strptime(p["end_time"][:8], "%Y%m%d")
        # Mirrors the current core, including its short-window branch for2d.
        maximum = limits.max_all_daily_days if p.get("period", "1d") in ("1d", "1w", "1mon") else limits.max_all_intraday_days
        if len(p["stock_list"]) > limits.max_all_symbols or (last - first).days > maximum:
            raise BarQueryError("native page exceeds the deployed core capability")
    return p


def plan_bar_reads(params, limits):
    """Split an explicit logical window outside QMT, with bounded work.

    Adjacent pages overlap a boundary day. Merge verifies common bars instead
    of silently choosing one version of an adjusted or aggregate candle.
    """
    p = validate_bar_read(params, limits)
    if p.get("count", -1) != -1:
        return [p]
    maximum = limits.max_all_daily_days if p.get("period", "1d") in ("1d", "1w", "1mon") else limits.max_all_intraday_days
    first = datetime.strptime(p["start_time"][:8], "%Y%m%d").date()
    last = datetime.strptime(p["end_time"][:8], "%Y%m%d").date()
    pages = []
    for offset in range(0, len(p["stock_list"]), limits.max_all_symbols):
        current, start = first, p["start_time"]
        while True:
            finish = current + timedelta(days=min(maximum, (last-current).days))
            end = p["end_time"] if finish == last else finish.strftime("%Y%m%d") + "235959"
            page = dict(p, stock_list=p["stock_list"][offset:offset+limits.max_all_symbols],
                        start_time=start, end_time=end)
            pages.append(validate_core_bar_read(page, limits))
            if len(pages) > limits.max_requests:
                raise BarQueryError("logical query exceeds max_requests; reduce symbols/range or configure a suitable budget")
            if finish == last:
                break
            current, start = finish, finish.strftime("%Y%m%d") + "000000"
    return pages


def merge_bar_frames(frames):
    """Preserve raw fields; conflicting overlapping bars are an error."""
    if len(frames) == 1 and not frames[0].index.has_duplicates:
        return frames[0]
    import pandas as pd
    merged = pd.concat(frames)
    # The terminal sets a window's first HK bar preClose to its own close (seen on
    # 03968.HK). Pages run oldest first, so the kept earlier copy has the real one.
    overlaps = merged[merged.index.duplicated(keep=False)].drop(columns=["preClose"], errors="ignore")
    for _, group in overlaps.groupby(level=0, sort=False):
        if any(not group.iloc[0].equals(group.iloc[i]) for i in range(1, len(group))):
            raise PipeControlError("native overlapping bars disagree; history cannot be merged reliably")
    return merged[~merged.index.duplicated(keep="first")].sort_index()


def validate_bar_result(data, params, limits):
    """Check shape, size and usable native labels, without inventing a date.

    Native count/window and aggregate-bar label semantics are preserved. A
    consumer's freshness, completed-bar and coverage rules belong upstream.
    """
    if data is None:
        return
    if not isinstance(data, dict):
        raise PipeControlError("market-data response must map securities to frames")
    for frame in data.values():
        count = params.get("count", -1)
        maximum = min(count, limits.max_response_rows) if count > 0 else limits.max_response_rows
        if not hasattr(frame, "iterrows") or len(frame) > maximum:
            raise PipeControlError("market-data response exceeds its shape or size budget")
        for index, row in frame.iterrows():
            label = index if isinstance(index, str) else None
            if hasattr(index, "strftime"):
                try:
                    label = index.strftime("%Y%m%d%H%M%S")
                except (ValueError, TypeError):
                    label = None
            value = row.get("stime", row.get("time", index))
            if not isinstance(label, str) or len(label) not in (8, 14) or not label.isascii() or not label.isdigit():
                label = value if type(value) is str else None
            if label is not None and len(label) in (8, 14) and label.isascii() and label.isdigit():
                try:
                    datetime.strptime(label, "%Y%m%d" if len(label) == 8 else "%Y%m%d%H%M%S")
                    continue
                except ValueError:
                    pass
            if (isinstance(value, Real) and not isinstance(value, bool)
                    and math.isfinite(value) and value >= 10**9):
                try:
                    datetime.fromtimestamp(value / 1000 if value >= 10**12 else value)
                    continue
                except (ValueError, OSError, OverflowError):
                    pass
            raise PipeControlError("market-data response lacks a valid native date")
