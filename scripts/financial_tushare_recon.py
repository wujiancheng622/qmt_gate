"""Cross-check the QMT financial files against official Tushare (read-only on both sides).

pull     (run in WSL, where the ETF repo's official Tushare client and token live; resumable):
    wsl -d Ubuntu-24.04 -u wjc -- bash -lc 'cd /home/wjc/src/github/etf/etf_data_fetcher && .venv/bin/python \
        /mnt/d/src/qmt_gate/scripts/financial_tushare_recon.py pull --out /mnt/d/src/qmt_gate/data/financial_recon/tushare'
compare  (Windows venv; reads the Tushare dump and the QMT directory through the gateway's own reader):
    python scripts/financial_tushare_recon.py compare --ts data/financial_recon/tushare \
        --root "D:/国金QMT交易端模拟/datadir/Finance" --out data/financial_recon/summary.json

compare prints and writes: first-version announce dates vs Tushare's first publication, versions whose figures QMT shows
before Tushare published them (split by "on a date the company published a report" or not; pre-listing records are
counted apart), code-periods missing on either side, field agreement by era on version-matched records, and the other
tables (holder counts, top-10 holders, main indicators, share capital). Tushare is a second source, not the truth:
disagreements are listed, never resolved automatically.
"""

import argparse
import glob
import json
import os
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

PERIODS = [f"{y}{q}" for y in range(2007, 2027) for q in ("0331", "0630", "0930", "1231")]
STATEMENTS = {"income": ("income_vip", "ASHAREINCOME"), "balance": ("balancesheet_vip", "ASHAREBALANCESHEET"),
              "cashflow": ("cashflow_vip", "ASHARECASHFLOW")}
# figures that identify a version; operating revenue is QMT revenue_inc = Tushare revenue (not total_revenue)
CORE = {
    "income": {"net_profit_excl_min_int_inc": "n_income_attr_p", "tot_profit": "total_profit", "oper_profit": "operate_profit"},
    "balance": {"tot_assets": "total_assets", "tot_liab": "total_liab", "tot_shrhldr_eqy_excl_min_int": "total_hldr_eqy_exc_min_int"},
    "cashflow": {"net_cash_flows_oper_act": "n_cashflow_act", "net_incr_cash_cash_equ": "n_incr_cash_cash_equ"},
}
ERAS = {"2007-12": (20070101, 20121231), "2013-18": (20130101, 20181231), "2019-26": (20190101, 20261231)}
META = {"ts_code", "ann_date", "f_ann_date", "end_date", "report_type", "comp_type", "end_type", "update_flag", "period", "ann", "fann"}


# ---------------------------------------------------------------------------------------------------------- pull
def pull(out: Path, sample_size: int) -> None:
    sys.path.insert(0, os.getcwd())
    import pandas as pd
    from tushare_official import OfficialTushareClient  # ETF repo, etf_data_fetcher/
    from tushare_runtime import load_tushare_runtime_settings

    client = OfficialTushareClient(load_tushare_runtime_settings(Path("config.yaml")).token)
    out.mkdir(parents=True, exist_ok=True)

    def call(api, **kw):
        for a in range(6):
            try:
                return client.query(api, **kw)
            except Exception as e:  # noqa: BLE001 - network or rate limit; back off and retry
                print("retry", api, kw, str(e)[:120], flush=True)
                time.sleep(5 + 15 * a)
        raise SystemExit(f"failed {api} {kw}")

    def paged(api, **kw):
        parts, offset = [], 0
        while True:
            d = call(api, limit=5000, offset=offset, **kw)
            parts.append(d)
            time.sleep(0.15)
            if len(d) < 5000:
                return pd.concat(parts, ignore_index=True)
            offset += len(d)

    def save(name, make):
        f = out / name
        if not f.exists():
            make().to_csv(f, index=False)
            print("pulled", name, flush=True)

    today = time.strftime("%Y%m%d")
    periods = [p for p in PERIODS if p <= today]
    save("stock_basic.csv.gz", lambda: pd.concat([call("stock_basic", list_status=s, fields="ts_code,name,list_date,delist_date,list_status")
                                                  for s in ("L", "D", "P")], ignore_index=True))
    for name, (api, _) in STATEMENTS.items():
        for p in periods:
            for rt in (1, 4, 5):
                save(f"{name}_{p}_{rt}.csv.gz", lambda: paged(api, period=p, report_type=str(rt)))
    for p in periods:
        save(f"indicator_{p}.csv.gz", lambda: paged("fina_indicator_vip", period=p))
    basic = pd.read_csv(out / "stock_basic.csv.gz")
    basic = basic[(basic.list_status == "L") & basic.ts_code.str[-2:].isin(["SH", "SZ"])].sort_values("ts_code")
    sample = basic.ts_code.tolist()[:: max(1, len(basic) // sample_size)]
    pd.Series(sample, name="ts_code").to_csv(out / "sample.csv", index=False)
    for api, tag in (("top10_holders", "top10"), ("top10_floatholders", "float10"), ("stk_holdernumber", "holdnum")):
        for code in sample:
            save(f"{tag}_{code}.csv.gz", lambda: paged(api, ts_code=code))
    for d in ("20101231", "20151231", "20191231", "20231229", time.strftime("%Y%m%d")):
        save(f"daily_basic_{d}.csv.gz", lambda: call("daily_basic", trade_date=d, fields="ts_code,trade_date,total_share,float_share,free_share"))
    client.close()
    print("DONE", flush=True)


# ------------------------------------------------------------------------------------------------------- compare
def compare(ts_dir: Path, root: str, out: Path, csv_dir: Path) -> dict:
    import numpy as np
    import pandas as pd

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    os.environ.setdefault("ACCOUNT_ID", "RECON_ONLY")
    from qmt_bridge.financial_dat import FinancialStore

    store = FinancialStore(root, cache_mb=1024)
    st = store.status()
    if st["possibly_downloading"]:
        print("WARNING: QMT seems to be downloading (files changed within 10 min); results may move", flush=True)
    listed = pd.read_csv(ts_dir / "stock_basic.csv.gz").set_index("ts_code").list_date.astype(int).to_dict()
    summary = {"root": root, "qmt_newest_file": st["newest_file_mtime"], "checked_at": time.strftime("%Y-%m-%d %H:%M")}
    csv_dir.mkdir(parents=True, exist_ok=True)

    def close(a, b):
        return np.abs(a - b) <= np.maximum(0.51, 1e-6 * np.abs(b))

    def frame(res, table):
        t = res["tables"][table]
        return pd.DataFrame(t["rows"], columns=t["columns"])

    def qmt_all(table):
        parts = [frame(store.query("all", [table], None, p, p, versions="all"), table) for p in PERIODS]
        return pd.concat([p for p in parts if len(p)], ignore_index=True)

    def ts_all(name):
        parts = [pd.read_csv(f, low_memory=False) for f in sorted(glob.glob(str(ts_dir / f"{name}_*.csv.gz")))]
        d = pd.concat([p.dropna(axis=1, how="all") for p in parts if len(p)], ignore_index=True)
        d = d[d.ts_code.str[-2:].isin(["SH", "SZ"])].copy()
        d["period"] = d.end_date.astype(int)
        d["ann"] = pd.to_numeric(d.ann_date, errors="coerce")
        d["fann"] = pd.to_numeric(d.get("f_ann_date", d.ann_date), errors="coerce").fillna(d.ann)
        return d.reset_index(drop=True)

    for name, (_, table) in STATEMENTS.items():
        print(f"== {name}", flush=True)
        ts, q = ts_all(name), qmt_all(table)
        qk, tk = list(CORE[name]), list(CORE[name].values())
        groups = {k: g.index.to_numpy() for k, g in ts.groupby(["ts_code", "period"])}
        tv_all = ts[tk].to_numpy(float)
        first_all = np.fmin(ts.fann.to_numpy(float), ts.ann.to_numpy(float))
        rtype = ts.report_type.to_numpy()
        report_days = defaultdict(set)
        for code, d in zip(ts.ts_code, first_all):
            if d == d:
                report_days[code].add(int(d))
        c, first = Counter(), Counter()
        early_rows, pairs = [], []
        for i, (code, per, ann, ver, vals) in enumerate(zip(q.code, q.period, q.announce, q.version, q[qk].to_numpy(float))):
            pre = ann < listed.get(code, 0)
            idx = groups.get((code, per))
            if idx is None:
                c["pre-listing: no Tushare record" if pre else "no Tushare record"] += 1
                continue
            if ver == 1 and not pre:
                d0 = np.nanmin(first_all[idx])
                first["equal" if ann == d0 else "QMT later" if ann > d0 else "QMT EARLIER"] += 1
            tv = tv_all[idx]
            both = np.isfinite(vals) & np.isfinite(tv)
            same = (~both | close(np.nan_to_num(vals)[None, :], np.nan_to_num(tv))).all(1) & both.any(1)
            if not same.any():
                c["pre-listing: figures not in Tushare" if pre else "figures not in Tushare"] += 1
                continue
            j = idx[same]
            pairs.append((i, j[np.argmin(np.where(rtype[j] == 1, 0, 1))]))
            d = np.nanmin(first_all[j])
            if ann >= d:
                c["pre-listing: ok" if pre else ("same day" if ann == d else "QMT later")] += 1
            elif pre:
                c["pre-listing: earlier (harmless, not tradable)"] += 1
            else:
                on_report = int(ann) in report_days[code]
                c["EARLIER, on a company report date" if on_report else "EARLIER, unexplained"] += 1
                early_rows.append((code, per, int(ann), int(ver), int(d), on_report))
        listed_codes = set(q.code)
        tl = ts[(ts.report_type == 1) & (ts.period >= 20070930)]
        qp = set(zip(q.code, q.period))
        missing = {(a, b) for a, b, f in zip(tl.ts_code, tl.period, tl.fann) if a in listed_codes and (a, b) not in qp
                   and f == f and f >= listed.get(a, 0)}
        firsts = sum(first.values())
        res = {"versions": len(q), "classes": dict(c), "first_version_vs_tushare_first": dict(first),
               "first_version_equal_rate": round(first["equal"] / max(firsts, 1), 4),
               "tushare_listed_periods_missing_in_qmt": len(missing)}
        pd.DataFrame(early_rows, columns=["code", "period", "qmt_announce", "version", "tushare_first", "on_report_date"]).to_csv(
            csv_dir / f"{name}_earlier_than_tushare.csv", index=False)
        # field agreement on version-matched pairs, by era
        P = np.array(pairs)
        fields = [f for f in q.columns if f not in ("code", "period", "announce", "version", "n_versions", "first_announce")]
        cols = [x for x in ts.columns if x not in META]
        per_p = q.period.to_numpy()[P[:, 0]]
        agree = {}
        for era, (lo, hi) in ERAS.items():
            m = P[(per_p >= lo) & (per_p <= hi)]
            m = m[np.random.RandomState(1).permutation(len(m))[:30000]]
            A = q.loc[m[:, 0], fields].apply(pd.to_numeric, errors="coerce").to_numpy(float)
            B = ts.loc[m[:, 1], cols].apply(pd.to_numeric, errors="coerce").to_numpy(float)
            for k, f in enumerate(fields):
                a = A[:, k]
                mask = np.isfinite(a) & (a != 0)
                if mask.sum() < 30:
                    continue
                hits = np.isfinite(B[mask]) & close(a[mask, None], B[mask])
                cnt = hits.sum(0)
                b = int(cnt.argmax())
                both = int((np.isfinite(B[mask, b]) & (B[mask, b] != 0)).sum())
                agree.setdefault(f, {})[era] = [cols[b], int(cnt[b]), both]
        weak = {f: v for f, v in agree.items() if any(x[2] >= 30 and x[1] < 0.9 * x[2] for x in v.values()) or len({x[0] for x in v.values()}) > 1}
        res["fields_compared"], res["fields_to_review"] = len(agree), sorted(weak)
        summary[table] = res
        summary[table + "_field_agreement"] = agree
        print(json.dumps(res, ensure_ascii=False), flush=True)

    # ---- other tables, on the Tushare sample
    sample = pd.read_csv(ts_dir / "sample.csv").ts_code.tolist()
    first_report = defaultdict(set)
    for name in STATEMENTS:
        for f in glob.glob(str(ts_dir / f"{name}_*_1.csv.gz")):
            d = pd.read_csv(f, usecols=["ts_code", "f_ann_date"]).dropna()
            for code, a in zip(d.ts_code, d.f_ann_date.astype(int)):
                first_report[code].add(a)

    def announce_check(qdf, tdf, qval, tval, key_ts="end_date"):
        tdf = tdf.dropna(subset=[key_ts, "ann_date"]).copy()
        tdf[key_ts], tdf["ann_date"] = tdf[key_ts].astype(int), tdf.ann_date.astype(int)
        t1 = tdf.groupby(["ts_code", key_ts]).agg(ts_first=("ann_date", "min"), ts_val=(tval, "last")).reset_index()
        q1 = qdf.groupby(["code", "period"]).agg(q_first=("first_announce", "min"), q_val=(qval, "last")).reset_index()
        j = q1.merge(t1, left_on=["code", "period"], right_on=["ts_code", key_ts])
        j = j[j.q_first >= j.code.map(listed).fillna(0)]  # prospectus data before listing cannot be traded on
        early = j[j.q_first < j.ts_first]
        on_rep = early.apply(lambda r: int(r.q_first) in first_report[r.code], axis=1) if len(early) else pd.Series(dtype=bool)
        gap = (pd.to_datetime(early.ts_first.astype(str)) - pd.to_datetime(early.q_first.astype(str))).dt.days if len(early) else pd.Series(dtype=int)
        out_ = {"joined": len(j), "value_equal": round(float((np.abs(j.q_val - j.ts_val) <= 1).mean()), 4) if len(j) else None,
                "qmt_first_equal": round(float((j.q_first == j.ts_first).mean()), 4) if len(j) else None,
                "qmt_earlier": int(len(early)), "qmt_earlier_on_report_date": int(on_rep.sum()),
                "qmt_earlier_unexplained_over_1_day": int(((~on_rep) & (gap > 1)).sum()) if len(early) else 0,
                "earlier_gap_days_p50_p90": [float(gap.quantile(.5)), float(gap.quantile(.9))] if len(early) else None}
        out_["unexplained_rate"] = round(out_["qmt_earlier_unexplained_over_1_day"] / max(len(j), 1), 4)
        return out_, early

    def ts_files(tag):
        parts = [pd.read_csv(f) for f in glob.glob(str(ts_dir / f"{tag}_*.csv.gz")) if os.path.getsize(f) > 30]
        return pd.concat([p for p in parts if len(p)], ignore_index=True)

    holdnum = frame(store.query(sample, ["SHAREHOLDER"], ["shareholder"]), "SHAREHOLDER")
    summary["SHAREHOLDER"], early = announce_check(holdnum, ts_files("holdnum"), "shareholder", "holder_num")
    early.to_csv(csv_dir / "holder_number_earlier_than_tushare.csv", index=False)
    top = frame(store.query(sample, ["TOP10HOLDER"], ["rank", "name", "quantity"]), "TOP10HOLDER")
    top_ts = ts_files("top10")
    summary["TOP10HOLDER"], _ = announce_check(top[top["rank"] == 1], top_ts[top_ts.groupby(["ts_code", "end_date", "ann_date"]).hold_amount.rank(ascending=False, method="first") == 1],
                                               "quantity", "hold_amount")
    ind_parts = [pd.read_csv(f, low_memory=False, usecols=lambda c: c in ("ts_code", "ann_date", "end_date", "eps"))
                 for f in glob.glob(str(ts_dir / "indicator_*.csv.gz")) if os.path.getsize(f) > 30]
    ind = pd.concat([p for p in ind_parts if len(p)], ignore_index=True)
    pershare = frame(store.query(sample, ["PERSHAREINDEX"], ["s_fa_eps_basic"]), "PERSHAREINDEX")
    summary["PERSHAREINDEX"], _ = announce_check(pershare, ind[ind.ts_code.isin(sample)], "s_fa_eps_basic", "eps")
    summary["PERSHAREINDEX"].pop("value_equal")  # eps is rounded differently on the two sides; dates are the point here

    # holder lists as multisets of (amount) per code-period, Tushare duplicates removed
    for tag, table in (("top10", "TOP10HOLDER"), ("float10", "TOP10FLOWHOLDER")):
        qh = frame(store.query(sample, [table], ["quantity"]), table)
        th = ts_files(tag)
        th = th[th.end_date.astype(int) % 10000 % 100 >= 28].drop_duplicates(["ts_code", "end_date", "ann_date", "holder_name", "hold_amount"])
        th = th[th.ann_date == th.groupby(["ts_code", "end_date"]).ann_date.transform("max")]
        qg = qh.groupby(["code", "period"]).quantity.apply(list).to_dict()
        by_era, tot = Counter(), Counter()
        for (code, per), g in th.groupby(["ts_code", "end_date"]):
            qa = qg.get((code, int(per)))
            if qa is None:
                continue
            era = next(e for e, (lo, hi) in ERAS.items() if lo <= per <= hi) if per >= 20070101 else "before 2007"
            left = list(qa)
            for amt in g.hold_amount:
                k = next((i for i, x in enumerate(left) if abs(x - amt) <= max(1, 1e-4 * amt)), None)
                by_era[(era, "matched" if k is not None else "unmatched")] += 1
                if k is not None:
                    left.pop(k)
        summary[table + "_amount_match"] = {e: round(by_era[(e, "matched")] / max(1, by_era[(e, "matched")] + by_era[(e, "unmatched")]), 4)
                                            for e in ["before 2007"] + list(ERAS)}
    # share capital on trading days: the latest change effective that day
    cap = {}
    for f in sorted(glob.glob(str(ts_dir / "daily_basic_*.csv.gz"))):
        day = Path(f).name.split("_")[2][:8]
        b = pd.read_csv(f).set_index("ts_code")
        res = frame(store.query("all", ["CAPITALSTRUCTURE"], ["total_capital", "circulating_capital", "free_float_capital"], as_of=day), "CAPITALSTRUCTURE")
        last = res.sort_values(["code", "period", "announce"]).groupby("code").tail(1).set_index("code").join(b, how="inner")

        def rate(a, x):
            k = (last[a] > 0) & (last[x] > 0)
            return round(float((np.abs(last[a][k] / (last[x][k] * 10000) - 1) < 0.001).mean()), 4)

        cap[day] = {"n": len(last), "total": rate("total_capital", "total_share"), "float": rate("circulating_capital", "float_share"),
                    "free_float": rate("free_float_capital", "free_share")}
    summary["CAPITALSTRUCTURE_vs_daily_basic"] = cap
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    for k in ("SHAREHOLDER", "TOP10HOLDER", "PERSHAREINDEX", "TOP10HOLDER_amount_match", "TOP10FLOWHOLDER_amount_match", "CAPITALSTRUCTURE_vs_daily_basic"):
        print(k, json.dumps(summary[k], ensure_ascii=False), flush=True)
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pull")
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--sample", type=int, default=300, help="stocks for the per-stock holder APIs")
    c = sub.add_parser("compare")
    c.add_argument("--ts", required=True, type=Path)
    c.add_argument("--root", default=os.getenv("QMT_FINANCIAL_ROOT", "D:/国金QMT交易端模拟/datadir/Finance"))
    c.add_argument("--out", type=Path, default=Path("data/financial_recon/summary.json"))
    c.add_argument("--csv", type=Path, default=None, help="where the lists of disagreeing records go (default: next to --out)")
    a = ap.parse_args()
    if a.cmd == "pull":
        pull(a.out, a.sample)
    else:
        compare(a.ts, a.root, a.out, a.csv or a.out.parent)
