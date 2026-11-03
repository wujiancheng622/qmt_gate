"""Read-only access to QMT's locally stored financial statements (Finance/<SH|SZ>/86400/<code>_700x.DAT).

QMT's own `get_raw_financial_data` collapses report versions, so it cannot give "what was known on date D". The .DAT
files keep every announced version of a report period (original, later restatements), so this reader returns them with
their announce dates and can answer "as of" queries. Nothing here talks to QMT or the broker; it only reads files.

Layout (see financial_schema.json): fixed-size records of little-endian 8-byte slots (int64 milliseconds in Beijing time,
float64, or fixed text); DBL_MAX means "no value". A file can be rewritten by QMT while a download runs, so a read is
accepted only when the file's size and mtime did not change while it was read and it has been quiet for a moment.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import OrderedDict
from datetime import datetime
from pathlib import Path
from typing import Optional

import numpy as np

SCHEMA_PATH = Path(__file__).with_name("financial_schema.json")
CODE_RE = re.compile(r"^\d{6}\.(SH|SZ|BJ)$")
_MISSING = 1e300  # DBL_MAX is stored for "no value"; anything this large is not a real figure
_TINY = 1e-300  # a float this small is an integer or padding, not a figure
_DAY_MS = 86_400_000
_BEIJING_MS = 8 * 3_600_000
_MAX_CELLS = 5_000_000
_ROW_BATCH = 2000
_BUSY_SECONDS = 60
_SETTLE_SECONDS = 0.5


class FinancialQueryError(ValueError):
    """The request itself is wrong (maps to HTTP 422)."""


class FinancialUnavailable(RuntimeError):
    """The data directory is missing or not configured (maps to HTTP 503)."""


def _ymd(ms: np.ndarray) -> np.ndarray:
    """int64 milliseconds (Beijing time) -> yyyymmdd integers."""
    days = ((ms + _BEIJING_MS) // _DAY_MS).astype("datetime64[D]")
    months = days.astype("datetime64[M]")
    year = days.astype("datetime64[Y]").astype(np.int64) + 1970
    month = months.astype(np.int64) % 12 + 1
    day = (days - months).astype(np.int64) + 1
    return year * 10000 + month * 100 + day


def encode_result(result: dict) -> bytes:
    """Query result -> JSON bytes, in small batches: one json.dumps over millions of cells holds the GIL for seconds and
    freezes every other request, including the /health probe the supervisor kills the service on."""
    head = {k: v for k, v in result.items() if k != "tables"}
    parts = [json.dumps(head, ensure_ascii=False, allow_nan=False)[:-1], ', "tables": {']
    for t, (name, table) in enumerate(result["tables"].items()):
        rows = table["rows"]
        parts.append(("," if t else "") + json.dumps(name, ensure_ascii=False) + ': {"columns": '
                     + json.dumps(table["columns"], ensure_ascii=False) + ', "files": '
                     + json.dumps(table["files"], ensure_ascii=False) + ', "rows": [')
        for i in range(0, len(rows), _ROW_BATCH):
            parts.append(("," if i else "") + json.dumps(rows[i:i + _ROW_BATCH], ensure_ascii=False, allow_nan=False)[1:-1])
        parts.append("]}")
    parts.append("}}")
    return "".join(parts).encode("utf-8")


def _check_date(value: str, name: str) -> int:
    if value is None or value == "":
        return 0
    if len(value) != 8 or not value.isdigit():
        raise FinancialQueryError(f"{name} must be YYYYMMDD")
    try:
        datetime.strptime(value, "%Y%m%d")
    except ValueError as exc:
        raise FinancialQueryError(f"{name} is not a valid date") from exc
    return int(value)


class FinancialStore:
    def __init__(self, root: str, cache_mb: int = 512, schema_path: Optional[Path] = None):
        self.root = Path(root) if root else None
        self.schema = json.loads((schema_path or SCHEMA_PATH).read_text(encoding="utf-8"))
        self._tables = self.schema["tables"]
        self._cache: "OrderedDict[str, tuple]" = OrderedDict()
        self._cache_bytes = 0
        self._cache_limit = cache_mb * 1024 * 1024
        self._lock = threading.Lock()
        self._status_cache: Optional[tuple] = None

    # ---- schema -------------------------------------------------------------------------------------------------
    def describe(self) -> dict:
        return {
            "source": self.schema["source"],
            "byte_order": self.schema["byte_order"],
            "coverage": "QMT keeps only currently listed Shanghai/Shenzhen stocks: delisted stocks and Beijing "
                        "exchange are absent, so cross-check or supplement with another source for those",
            "units": "amounts in yuan, share counts in shares (QMT raw values); ratios exactly as QMT stores them",
            "field_status": {
                "verified": "slot confirmed by comparing QMT's own API answer and/or Tushare against the file",
                "order": "slot taken from the position in QMT's field list; every testable neighbour followed the same rule",
                "constant": "file holds a constant, not data (served only when named explicitly)",
                "no_data": "no record from 2007 to 2026 holds a value for this field (always null)",
            },
            "tables": {
                name: {
                    "label": t["label"], "file": t["file"], "kind": t["kind"], "note": t.get("note"),
                    "fields": [
                        {k: f[k] for k in ("name", "label", "status", "alias", "note", "evidence") if k in f}
                        for f in t["fields"]
                    ],
                }
                for name, t in self._tables.items()
            },
        }

    def _resolve_fields(self, table: str, wanted: Optional[list]) -> list:
        fields = self._tables[table]["fields"]
        if not wanted:
            return [f for f in fields if f["status"] not in ("no_data", "constant")]
        by_name = {}
        for f in fields:
            by_name[f["name"]] = f
            for a in f.get("alias", []):
                by_name.setdefault(a, f)
        out = []
        for w in wanted:
            if "." in w:
                tb, _, nm = w.partition(".")
                if tb != table:
                    continue
                w = nm
            f = by_name.get(w)
            if f is not None and f not in out:
                out.append(f)
        return out

    # ---- files --------------------------------------------------------------------------------------------------
    def _require_root(self) -> Path:
        if self.root is None or not self.root.is_dir():
            raise FinancialUnavailable("financial data directory is not configured or missing (QMT_FINANCIAL_ROOT)")
        return self.root

    def _path(self, code: str, file_no: str) -> Path:
        root = self._require_root()
        return root / code[7:] / "86400" / f"{code[:6]}_{file_no}.DAT"

    def list_codes(self, file_no: str = "7002") -> list:
        root = self._require_root()
        codes = []
        for ex in ("SH", "SZ", "BJ"):
            d = root / ex / "86400"
            if d.is_dir():
                suffix = f"_{file_no}.DAT"
                codes += sorted(f"{n[:6]}.{ex}" for n in os.listdir(d) if n.endswith(suffix))
        return codes

    def _read_raw(self, path: Path, rec_bytes: int):
        """(int64 matrix [records, slots], mtime_ns, trailing_partial_bytes) or None when absent."""
        key = str(path)
        for attempt in range(4):
            try:
                st = path.stat()
            except FileNotFoundError:
                return None
            with self._lock:
                hit = self._cache.get(key)
                if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
                    self._cache.move_to_end(key)
                    return hit[2], st.st_mtime_ns, hit[3]
            data = path.read_bytes()
            st2 = path.stat()
            unsettled = time.time() - st2.st_mtime_ns / 1e9 < _SETTLE_SECONDS
            if unsettled or (st2.st_mtime_ns, st2.st_size) != (st.st_mtime_ns, st.st_size) or len(data) != st.st_size:
                time.sleep(_SETTLE_SECONDS)  # QMT is rewriting this file; a half-written copy must not be served or cached
                continue
            n = rec_bytes // 8
            whole = len(data) // rec_bytes
            mat = np.frombuffer(data, dtype="<i8", count=whole * n).reshape(whole, n)
            partial = len(data) - whole * rec_bytes
            with self._lock:
                old = self._cache.pop(key, None)
                if old:
                    self._cache_bytes -= old[2].nbytes
                self._cache[key] = (st.st_mtime_ns, st.st_size, mat, partial)
                self._cache_bytes += mat.nbytes
                while self._cache_bytes > self._cache_limit and len(self._cache) > 1:
                    _, ev = self._cache.popitem(last=False)
                    self._cache_bytes -= ev[2].nbytes
            return mat, st.st_mtime_ns, partial
        raise FinancialUnavailable(f"{path.name} kept changing while being read; retry shortly")

    # ---- status -------------------------------------------------------------------------------------------------
    def status(self) -> dict:
        now = time.time()
        if self._status_cache and now - self._status_cache[0] < 30:
            return self._status_cache[1]
        root = self._require_root()
        out = {}
        for name, t in self._tables.items():
            suffix = f"_{t['file']}.DAT"
            count, newest, oldest = 0, 0.0, None
            for ex in ("SH", "SZ", "BJ"):
                d = root / ex / "86400"
                if not d.is_dir():
                    continue
                with os.scandir(d) as it:
                    for e in it:
                        if e.name.endswith(suffix):
                            m = e.stat().st_mtime
                            count += 1
                            newest = max(newest, m)
                            oldest = m if oldest is None else min(oldest, m)
            out[name] = {
                "files": count,
                "newest_file_mtime": datetime.fromtimestamp(newest).isoformat(timespec="seconds") if count else None,
                "oldest_file_mtime": datetime.fromtimestamp(oldest).isoformat(timespec="seconds") if count else None,
            }
        result = {"root_configured": True, "tables": out, "checked_at": datetime.now().isoformat(timespec="seconds")}
        self._status_cache = (now, result)
        return result

    # ---- query --------------------------------------------------------------------------------------------------
    def query(self, codes, tables, fields: Optional[list] = None, start_period: str = "", end_period: str = "",
              as_of: str = "", versions: str = "latest") -> dict:
        self._require_root()
        if versions not in ("latest", "all"):
            raise FinancialQueryError("versions must be 'latest' or 'all'")
        start, end, asof = _check_date(start_period, "start_period"), _check_date(end_period, "end_period"), _check_date(as_of, "as_of")
        if start and end and start > end:
            raise FinancialQueryError("start_period must not be later than end_period")
        if tables == "all" or tables == ["all"]:
            tables = list(self._tables)
        if not isinstance(tables, list) or not tables:
            raise FinancialQueryError("tables must be a non-empty list or 'all'")
        for t in tables:
            if t not in self._tables:
                raise FinancialQueryError(f"unknown table {t!r}; known: {', '.join(self._tables)}")
        if codes == "all":
            codes = self.list_codes(self._tables[tables[0]]["file"])
        if not isinstance(codes, list) or not codes:
            raise FinancialQueryError("codes must be a non-empty list or 'all'")
        for c in codes:
            if not CODE_RE.match(str(c)):
                raise FinancialQueryError(f"invalid stock code (expected 600519.SH style): {c!r}")
        wanted = list(fields) if fields else None

        warnings, out_tables = [], {}
        budget = _MAX_CELLS
        for table in tables:
            spec = self._tables[table]
            flds = self._resolve_fields(table, wanted)
            if wanted and not flds:
                warnings.append(f"{table}: none of the requested fields exist in this table")
            columns = ["code", "period", "announce", "version", "n_versions"] + [f["name"] for f in flds]
            rows, files = [], {}
            missing, fresh = [], 0
            for code in codes:
                got = self._read_raw(self._path(code, spec["file"]), spec["record_bytes"])
                if got is None:
                    missing.append(code)
                    continue
                mat, mtime_ns, partial = got
                fresh += time.time() - mtime_ns / 1e9 < _BUSY_SECONDS
                if partial:
                    warnings.append(f"{code} {table}: {partial} trailing bytes ignored (file being written?)")
                files[code] = {
                    "mtime": datetime.fromtimestamp(mtime_ns / 1e9).isoformat(timespec="seconds"),
                    "records": int(len(mat)),
                }
                new = self._rows(spec, flds, code, mat, start, end, asof, versions, warnings)
                if new:
                    files[code]["latest_announce"] = max(r[2] for r in new)
                    budget -= len(new) * len(columns)
                    if budget < 0:
                        raise FinancialQueryError(
                            f"result would exceed {_MAX_CELLS:,} cells; query fewer codes/fields or a shorter period range")
                    rows.extend(new)
            if fresh:
                warnings.append(f"{table}: {fresh} file(s) changed in the last {_BUSY_SECONDS} s; QMT may be downloading, "
                                "results can be incomplete until it finishes")
            if missing:
                warnings.append(f"{table}: no QMT file for {len(missing)} code(s): {', '.join(missing[:10])}"
                                + (" ..." if len(missing) > 10 else ""))
            out_tables[table] = {"columns": columns, "rows": rows, "files": files}
        return {
            "source": "QMT local DAT files (read-only)",
            "as_of": as_of or None,
            "versions": versions,
            "tables": out_tables,
            "warnings": warnings,
        }

    def _rows(self, spec, flds, code, mat, start, end, asof, versions, warnings) -> list:
        period_slot, announce_slot = spec["period_slot"], spec["announce_slot"]
        period = _ymd(mat[:, period_slot])
        announce = _ymd(mat[:, announce_slot])
        ok = (period >= 19900101) & (period <= 21001231) & (announce >= 19900101) & (announce <= 21001231)
        if not ok.all():
            warnings.append(f"{code} {spec['label']}: {int((~ok).sum())} record(s) with invalid dates skipped")
        sel = ok.copy()
        if asof:
            # Both must have happened: a period after as_of is a change announced ahead of its effective date, or a
            # holder list dated later whose rows reuse older announce dates.
            sel &= (announce <= asof) & (period <= asof)
        if start:
            sel &= period >= start
        if end:
            sel &= period <= end
        idx = np.nonzero(sel)[0]
        if not len(idx):
            return []
        if spec["kind"] == "holders":
            return self._holder_rows(spec, flds, code, mat, period, announce, idx, versions)
        # order: by period, then announce date, then file order (a later record of the same version wins)
        order = idx[np.lexsort((idx, announce[idx], period[idx]))]
        by_period = {}  # period -> [(announce, record index)]
        for i in order:
            vers = by_period.setdefault(int(period[i]), [])
            if vers and vers[-1][0] == int(announce[i]):
                vers[-1] = (vers[-1][0], i)
            else:
                vers.append((int(announce[i]), i))
        rows = []
        for p, vers in by_period.items():
            keep = vers[-1:] if versions == "latest" else vers
            first_no = len(vers) - len(keep) + 1
            for k, (a, i) in enumerate(keep):
                rows.append([code, p, a, first_no + k, len(vers)] + self._values(spec, flds, mat[i]))
        return rows

    def _holder_rows(self, spec, flds, code, mat, period, announce, idx, versions) -> list:
        """One row per holder. The announce date belongs to the row, not the list: a list often re-publishes rank 2-10
        with their older date and only rank 1 with a new one. So "latest" is the newest visible row of each rank."""
        rank = mat[:, spec["rank_slot"]] >> 32
        rows = []
        for p in sorted({int(x) for x in period[idx]}):
            mine = idx[period[idx] == p]
            dates = sorted({int(x) for x in announce[mine]})
            if versions == "latest":
                newest = {}
                for i in mine:
                    newest[int(rank[i])] = max(newest.get(int(rank[i]), 0), int(announce[i]))
                mine = [i for i in mine if int(announce[i]) == newest[int(rank[i])]]
            for i in sorted(mine, key=lambda i: (int(rank[i]), int(announce[i]), int(i))):
                a = int(announce[i])
                rows.append([code, p, a, dates.index(a) + 1, len(dates)] + self._values(spec, flds, mat[i]))
        return rows

    @staticmethod
    def _values(spec, flds, rec) -> list:
        vals = []
        dbl = rec.view("<f8")
        raw = rec.tobytes() if spec["kind"] == "holders" else None
        for f in flds:
            t = f["type"]
            if t == "f8":
                if spec["kind"] == "holders":
                    v = float(np.frombuffer(raw, "<f8", 1, f["offset"])[0]) if f.get("offset") is not None else None
                elif f.get("slot") is None:
                    v = None
                else:
                    v = float(dbl[f["slot"]])
                if v is None or v != v or abs(v) >= _MISSING or (v != 0 and abs(v) < _TINY):
                    v = None
                vals.append(v)
            elif t == "i4":
                vals.append(int(np.frombuffer(raw, "<i4", 1, f["offset"])[0]) if f.get("offset") is not None else None)
            elif t == "text":
                if f.get("offset") is None:
                    vals.append(None)
                else:
                    b = raw[f["offset"]:f["offset"] + f["size"]].split(b"\0", 1)[0]
                    vals.append(b.decode("utf-8", "replace"))
            else:
                vals.append(None)
        return vals
