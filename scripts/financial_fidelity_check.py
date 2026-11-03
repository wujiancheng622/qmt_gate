"""python scripts/financial_fidelity_check.py [Finance dir] [host:port]   (read-only; about 5 minutes)

Exhaustive fidelity check: what QMT's files hold vs what 8002 returns over HTTP.

The reference here shares no code with the gateway reader: records are decoded with struct and datetime, versions are
picked by a separate implementation of the documented rules. Only the field -> position map comes from the schema
(that map is checked separately against QMT's own API and Tushare). Every table, every code, every record:
  A. versions=all, default fields          (decoding, dates, missing values, text, rank, ordering, JSON)
  B. versions=latest and all with as_of on 5 dates for every 4th code chunk (version selection, as-of rules)
  C. explicitly named constant/no_data fields
Two worker threads query at the same time, so the cache and thread pool are exercised under concurrency.
"""
import datetime
import json
import math
import os
import struct
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

ROOT = sys.argv[1] if len(sys.argv) > 1 else os.getenv("QMT_FINANCIAL_ROOT", "D:/国金QMT交易端模拟/datadir/Finance")
BASE = "http://" + (sys.argv[2] if len(sys.argv) > 2 else "127.0.0.1:8002") + "/api/v1/financial/query"
schema = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "qmt_bridge", "financial_schema.json"), encoding="utf-8"))
BJ = datetime.timezone(datetime.timedelta(hours=8))
CHUNK = 150
AS_OF = ["20100430", "20150831", "20200430", "20231031", "20261103"]
stats = Counter()
problems = []
lock = threading.Lock()


def ymd(ms):
    try:
        d = datetime.datetime.fromtimestamp(ms / 1000, BJ)
    except (OverflowError, OSError, ValueError):
        return None
    v = d.year * 10000 + d.month * 100 + d.day
    return v if 19900101 <= v <= 21001231 else None


def decode(spec, fields, rec):
    out = []
    for f in fields:
        if f["type"] == "f8":
            if spec["kind"] == "holders":
                off = f.get("offset")
            else:
                off = None if f.get("slot") is None else f["slot"] * 8
            if off is None:
                out.append(None)
                continue
            v = struct.unpack_from("<d", rec, off)[0]
            if math.isnan(v) or abs(v) >= 1e300 or (v != 0 and abs(v) < 1e-300):
                v = None
            out.append(v)
        elif f["type"] == "i4":
            out.append(struct.unpack_from("<i", rec, f["offset"])[0])
        elif f["type"] == "text":
            if f.get("offset") is None:
                out.append(None)
            else:
                raw = rec[f["offset"]:f["offset"] + f["size"]].split(b"\0", 1)[0]
                out.append(raw.decode("utf-8", "replace").rstrip("\ufffd"))
        else:
            out.append(None)
    return out


def reference(table, fields, code, versions, as_of):
    spec = schema["tables"][table]
    path = f"{ROOT}/{code[7:]}/86400/{code[:6]}_{spec['file']}.DAT"
    if not os.path.exists(path):
        return None
    data = open(path, "rb").read()
    size = spec["record_bytes"]
    recs = []
    for i in range(len(data) // size):
        r = data[i * size:(i + 1) * size]
        p = ymd(struct.unpack_from("<q", r, spec["period_slot"] * 8)[0])
        a = ymd(struct.unpack_from("<q", r, spec["announce_slot"] * 8)[0])
        if p is None or a is None:
            continue
        if as_of and (a > int(as_of) or p > int(as_of)):
            continue
        recs.append((p, a, i, r))
    rows = []
    for p in sorted({x[0] for x in recs}):
        mine = [x for x in recs if x[0] == p]
        dates = sorted({x[1] for x in mine})
        if spec["kind"] == "holders":
            rank = {x[2]: struct.unpack_from("<i", x[3], 412)[0] for x in mine}
            if versions == "latest":
                newest = {}
                for x in mine:
                    newest[rank[x[2]]] = max(newest.get(rank[x[2]], 0), x[1])
                mine = [x for x in mine if x[1] == newest[rank[x[2]]]]
            for x in sorted(mine, key=lambda x: (rank[x[2]], x[1], x[2])):
                rows.append([code, p, x[1], dates.index(x[1]) + 1, len(dates), dates[0]] + decode(spec, fields, x[3]))
        else:
            last = {}
            for x in sorted(mine, key=lambda x: (x[1], x[2])):
                last[x[1]] = x  # same announce twice: the later record in the file
            keep = dates[-1:] if versions == "latest" else dates
            for a in keep:
                x = last[a]
                rows.append([code, p, a, dates.index(a) + 1, len(dates), dates[0]] + decode(spec, fields, x[3]))
    return rows


def post(body):
    for attempt in range(10):
        req = urllib.request.Request(BASE, json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            return json.loads(urllib.request.urlopen(req, timeout=600).read())
        except urllib.error.HTTPError as e:
            if e.code in (429, 503):
                time.sleep(2 * (attempt + 1))
                continue
            raise
    raise RuntimeError("busy")


def check(table, codes, versions, as_of, explicit=None):
    spec = schema["tables"][table]
    if explicit:
        fields = [f for f in spec["fields"] if f["name"] in explicit]
    else:
        fields = [f for f in spec["fields"] if f["status"] not in ("no_data", "constant")]
    body = {"codes": codes, "tables": [table], "versions": versions, "as_of": as_of}
    if explicit:
        body["fields"] = explicit
    res = post(body)["tables"][table]
    cols = ["code", "period", "announce", "version", "n_versions", "first_announce"] + [f["name"] for f in fields]
    ref = []
    for c in codes:
        r = reference(table, fields, c, versions, as_of)
        if r:
            ref.extend(r)
    with lock:
        stats["requests"] += 1
        stats["rows_compared"] += len(ref)
        stats["cells_compared"] += len(ref) * len(cols)
        if res["columns"] != cols:
            problems.append((table, versions, as_of, "columns differ", res["columns"][:8], cols[:8]))
            return
        if res["rows"] != ref:
            n = max(len(res["rows"]), len(ref))
            bad = [i for i in range(n) if i >= len(res["rows"]) or i >= len(ref) or res["rows"][i] != ref[i]]
            stats["rows_mismatched"] += len(bad)
            i = bad[0]
            problems.append((table, versions, as_of, f"{len(bad)} rows differ of api {len(res['rows'])} / ref {len(ref)}",
                             res["rows"][i] if i < len(res["rows"]) else None, ref[i] if i < len(ref) else None))


def codes_of(table):
    fn = schema["tables"][table]["file"]
    out = []
    for ex in ("SH", "SZ"):
        out += sorted(f"{n[:6]}.{ex}" for n in os.listdir(f"{ROOT}/{ex}/86400") if n.endswith(f"_{fn}.DAT"))
    return out


jobs = []
for table in schema["tables"]:
    codes = codes_of(table)
    chunks = [codes[i:i + CHUNK] for i in range(0, len(codes), CHUNK)]
    for k, ch in enumerate(chunks):
        jobs.append((table, ch, "all", "", None))
        if k % 4 == 0:
            for d in AS_OF:
                jobs.append((table, ch, "latest", d, None))
                jobs.append((table, ch, "all", d, None))
    special = [f["name"] for f in schema["tables"][table]["fields"] if f["status"] in ("no_data", "constant")]
    if special:
        jobs.append((table, chunks[0], "all", "", special))
print("jobs", len(jobs), flush=True)
t0 = time.time()
done = 0
with ThreadPoolExecutor(2) as ex:
    for _ in ex.map(lambda j: check(*j), jobs):
        done += 1
        if done % 50 == 0:
            print(f"{done}/{len(jobs)} {time.time() - t0:.0f}s rows={stats['rows_compared']} mismatched={stats['rows_mismatched']}", flush=True)
print("DONE", dict(stats), f"{time.time() - t0:.0f}s", flush=True)
for p in problems[:20]:
    print("PROBLEM", p, flush=True)
print("problems", len(problems), flush=True)
sys.exit(1 if problems else 0)
