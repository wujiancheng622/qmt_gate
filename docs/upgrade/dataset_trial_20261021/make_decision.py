import json, re
from pathlib import Path
W = Path("/mnt/d/src/qmt_gate/data/dataset_replica_20261021/iso/work")
req = json.loads((W / "review_request.json").read_text(encoding="utf-8"))
md = (W / "review.md").read_text(encoding="utf-8")
sha = re.search(r"请求指纹：([0-9a-f]{64})", md).group(1)
refs = sorted(k for k in req["evidence_files"] if "crosscheck/evidence" in k)
print("request sha:", sha); print("evidence refs:", refs)
def ref(source, code):
    m = [r for r in refs if r.endswith(f"{source}_{code}.json")]; assert len(m) == 1, (source, code, m); return m[0]
RAW = {}
for src in ("eastmoney", "tencent"):
    for code in ("159915", "159928", "159995"):
        RAW[(src, code)] = json.loads((W.parent.parent / "evidence_raw" / f"{src}_{code}.json").read_text(encoding="utf-8"))
def em_line(code): return RAW[("eastmoney", code)]["data"]["klines"][0]
def tc_line(code): return RAW[("tencent", code)]["data"][f"sz{code}"]["day"][0]
NOTES = {
 "159915": "QMT 2.195 / 714,184,200份 / 1,540,210,397元。东方财富原始日K：收盘2.195、7,141,842手(=714,184,200份)、成交额1,540,210,400；腾讯原始日K：收盘2.195、7,141,842手。两家独立来源与QMT一致；Tushare 2.194 / 685,919,497份 / 1,478,226,445元不被支持（成交量、成交额低约4%）。",
 "159928": "QMT 24,038,200份 / 72,621,969元。腾讯原始日K：240,382手(=24,038,200份)与QMT完全一致；东方财富240,383手（相差1手），成交额72,621,969与QMT一致。Tushare 23,462,593份 / 70,873,147元不被支持（低约2.4%）。",
 "159995": "QMT 收盘1.401 / 3,102,333,600份 / 4,202,301,574元。腾讯原始日K：收盘1.401、31,023,336手与QMT完全一致；东方财富收盘1.401、31,023,337手（相差1手）、成交额4,202,301,568（浮点精度）。Tushare 1.403 / 2,977,979,775份 / 4,028,204,428元不被支持。",
}
items = []
for pending in req["pending_items"]:
    code = pending["instrument_id"].split(".")[0]
    em, tc = ref("eastmoney", code), ref("tencent", code)
    evidence = [
        {"local_ref": em, "kind": "MARKET_DATA_ORIGINAL", "instrument_id": pending["instrument_id"], "trade_date": "20200225",
         "fields": ["close", "volume", "amount"], "unit": "price CNY; volume in hands (100 fund units); amount CNY", "adjustment": "none",
         "title": f"东方财富 push2his 日K原始响应 {pending['instrument_id']} 2020-02-25（fqt=0 不复权）",
         "locator": "data.klines[0]（字段顺序 date,open,close,high,low,volume(手),amount(元),…）",
         "excerpt": em_line(code),
         "identity_basis": f"响应 data.code={RAW[('eastmoney', code)]['data']['code']}、market=0(深交所)、name={RAW[('eastmoney', code)]['data']['name']}，请求 beg=end=20200225、fqt=0"},
        {"local_ref": tc, "kind": "MARKET_DATA_ORIGINAL", "instrument_id": pending["instrument_id"], "trade_date": "20200225",
         "fields": ["close", "volume"], "unit": "price CNY; volume in hands (100 fund units)", "adjustment": "none",
         "title": f"腾讯 fqkline 日K原始响应 {pending['instrument_id']} 2020-02-25（不复权）",
         "locator": f"data.sz{code}.day[0]（date,open,close,high,low,volume(手)）",
         "excerpt": json.dumps(tc_line(code), ensure_ascii=False),
         "identity_basis": f"响应键 sz{code}，名称 {RAW[('tencent', code)]['data']['sz'+code]['qt']['sz'+code][1]}，请求区间 2020-02-25 至 2020-02-25，不复权"},
    ]
    cc = []
    for issue in pending["observed"]["crosscheck_issues"]:
        kind = issue["kind"]
        use = [tc, em] if kind in ("PRICE_DIFF", "VOLUME_DIFF") else [em]
        q, t = issue["qmt"], issue["tushare"]
        em_f, tc_f = em_line(code).split(","), tc_line(code)
        if kind == "PRICE_DIFF":
            note = f"收盘价：QMT={q['close']}；腾讯={tc_f[2]}；东方财富={em_f[2]}；Tushare={t['close']}。两家独立原始行情与QMT一致，Tushare不被支持。"
        elif kind == "VOLUME_DIFF":
            note = (f"成交量(份)：QMT={q['volume']:.0f}；腾讯={float(tc_f[5])*100:.0f}(手x100)；东方财富={int(em_f[5])*100}(手x100)；Tushare={t['volume']:.0f}。"
                    "腾讯与QMT完全一致，东方财富与QMT最多差1手；Tushare偏低，不被支持。")
        else:
            note = (f"成交额(元)：QMT={q['amount']:.3f}；东方财富={float(em_f[6]):.0f}（该源浮点精度）；Tushare={t['amount']:.0f}。东方财富原始成交额与QMT一致，Tushare不被支持。"
                    "腾讯该接口无成交额，所以成交额只有东方财富一个独立来源。")
        cc.append({"item_id": issue["item_id"], "fact_sha256": issue["fact_sha256"], "verdict": "PRIMARY_CORRECT", "evidence_refs": use, "notes": note})
    items.append({"review_id": pending["review_id"], "decision": "ACCEPT", "notes": "两家独立公开行情源的原始日K支持QMT读数，Tushare在这三只ETF的2020-02-25读数偏低；不替换任何行情，生产采用QMT。",
                  "facts": {"events": [], "records": [], "market": [], "crosscheck": cc}, "evidence": evidence})
out = {"items": items, "review_request_sha256": sha}
(W.parent.parent / "review_decision.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
print("decision written:", len(items), "items,", sum(len(i["facts"]["crosscheck"]) for i in items), "crosscheck rows")
