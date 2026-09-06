# coding: utf-8
"""BigQMT 后端原型 —— 只验证，不改动 qmt_gate。

把 `app/services/qmt_handler.QMTService` 的每个方法用 BigQMT 桥重写一遍，
然后拿**真实的 SDK 契约**去校验输出：

  * 路由层实际会返回的 JSON 结构
  * `app/schemas/models` 里的 Pydantic 模型能不能构造出来
  * 结果能不能 `json.dumps` —— FastAPI 序列化不了的东西等于接口挂了
    （BigQMT 会回 numpy 标量和 NaN，两者都过不了 JSON）

跑法（不需要装进项目环境）：

    <venv>/python.exe scripts/bigqmt_prototype.py

前置：QMT 里 BIGQMT_GATE 策略正在跑，项目根目录有
bigqmt_signal_trader_client_config.py。
"""
from __future__ import annotations

import json
import math
import os
import sys
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)                      # 客户端配置
sys.path.insert(0, os.path.join(ROOT, "src"))  # qmt_gate 的 models，用于契约校验

from bigqmt_signal_trader.xtquant_compat import (  # noqa: E402
    StockAccount, XtQuantTrader, configure, xtdata,
)

# qmt_gate 的 /market_data 承诺的整套 bar 字段
BAR_FIELDS = ["time", "open", "high", "low", "close", "volume", "amount",
              "preClose", "suspendFlag", "settle", "openInterest"]
# MiniQMT get_divid_factors 的列名，用来还原 /dividends 的 columns
DIVID_COLUMNS = ["interest", "stockBonus", "stockGift", "allotNum",
                 "allotPrice", "gugai", "dr"]


def _num(value, cast=float):
    """numpy 标量 / NaN -> 原生 Python，不能表示时给 None。

    NaN 必须变成 None：json.dumps 会写出裸 `NaN`，那不是合法 JSON，
    下游解析器直接报错。BigQMT 的 settle 字段就是 NaN。
    """
    if value is None:
        return None
    if hasattr(value, "item"):
        value = value.item()
    try:
        if isinstance(value, float) and math.isnan(value):
            return None
        return cast(value)
    except (TypeError, ValueError):
        return None


class BigQmtBackend:
    """和 QMTService 同名同签名的方法，底层换成 BigQMT 桥。"""

    def __init__(self):
        configure()
        self.trader = XtQuantTrader("", 1)
        self.trader.start()
        self.trader.connect()
        self.account_id = self.trader.client.account_id
        self.account = StockAccount(self.account_id, "STOCK")
        self.connected = True

    # ---------- 账户 ----------
    def get_assets(self):
        assets = self.trader.query_stock_asset(self.account)
        if assets is None:
            raise RuntimeError("QMT asset query unavailable")
        return assets

    def get_positions(self):
        positions = self.trader.query_stock_positions(self.account)
        if positions is None:
            raise RuntimeError("QMT position query unavailable")
        return [
            {
                "account_id": getattr(p, "account_id", self.account_id),
                "stock_code": p.stock_code,
                "volume": p.volume,
                "can_use_volume": p.can_use_volume,
                "open_price": p.open_price,
                "market_value": p.market_value,
            }
            for p in positions
        ]

    def query_orders(self, cancelable_only=False):
        orders = self.trader.query_stock_orders(self.account, cancelable_only)
        if orders is None:
            raise RuntimeError("QMT order query unavailable")
        return [
            {
                # OrderId 是 int 子类，str() 拿到的是柜台合同编号
                "order_id": str(o.order_id),
                "stock_code": o.stock_code,
                "order_status": o.order_status,
                "order_volume": o.order_volume,
                "price": o.price,
                "traded_volume": o.traded_volume,
                "strategy_name": o.strategy_name,
                "order_remark": o.order_remark,
                "direction": o.direction,
                "offset_flag": o.offset_flag,
                "order_type": o.order_type,
                "order_time": o.order_time,
            }
            for o in orders
        ]

    def query_trades(self):
        trades = self.trader.query_stock_trades(self.account)
        if trades is None:
            raise RuntimeError("QMT trade query unavailable")
        return [
            {
                "order_id": str(t.order_id),
                "stock_code": t.stock_code,
                "traded_price": t.traded_price,
                "traded_volume": t.traded_volume,
                "traded_time": t.traded_time,
                "traded_amount": t.traded_amount,
                "strategy_name": t.strategy_name,
                "order_remark": t.order_remark,
                "direction": t.direction,
                "offset_flag": t.offset_flag,
            }
            for t in trades
        ]

    # ---------- 行情 ----------
    def get_market_data(self, stock_code, count=10, start_time=None, end_time=None,
                        download=False, period="1d", dividend_type="front",
                        fill_data=True):
        """走 get_market_data_ex —— 大 QMT 上 get_market_data 恒返回空表。

        布局也反过来了：MiniQMT 给 {字段: 表(行=股票)}，这里是
        {代码: 表(行=时间, 列=字段)}，所以按行读而不是 .loc[code, col]。
        """
        if period in ("1m", "5m") and not download:
            download = True

        if download:
            xtdata.download_history_data(
                stock_code=stock_code, period=period,
                start_time=start_time or "20200101", end_time=end_time or "",
                dividend_type=dividend_type,
            )
            if count == 0:
                return {"stock_code": stock_code, "bars": [],
                        "dividend_type": dividend_type, "fill_data": fill_data}

        data = xtdata.get_market_data_ex(
            field_list=BAR_FIELDS, stock_list=[stock_code], period=period,
            start_time=start_time or "", end_time=end_time or "", count=count,
            dividend_type=dividend_type, fill_data=fill_data,
        )
        if data is None:
            raise RuntimeError("QMT market data unavailable")
        frame = data.get(stock_code)
        if frame is None or not len(frame):
            raise RuntimeError("QMT market data unavailable for %s" % stock_code)

        columns = set(frame.columns)
        bars = []
        for _, row in frame.iterrows():
            bars.append({
                "time": _num(row.get("time"), int),
                "open": _num(row.get("open")),
                "high": _num(row.get("high")),
                "low": _num(row.get("low")),
                "close": _num(row.get("close")),
                "volume": _num(row.get("volume")),
                "amount": _num(row.get("amount")),
                "preClose": _num(row.get("preClose")) if "preClose" in columns else None,
                "suspendFlag": _num(row.get("suspendFlag"), int) if "suspendFlag" in columns else None,
                "settle": _num(row.get("settle")) if "settle" in columns else None,
                "open_interest": _num(row.get("openInterest"), int) if "openInterest" in columns else 0,
            })
        return {"stock_code": stock_code, "dividend_type": dividend_type,
                "fill_data": fill_data, "bars": bars}

    def get_market_data_ex(self, field_list=None, stock_list=None, period="1d",
                           start_time="", end_time="", count=-1,
                           dividend_type="front", fill_data=True):
        if not stock_list:
            return {}
        if not field_list:
            field_list = ["time", "open", "high", "low", "close", "volume", "amount"]

        data = xtdata.get_market_data_ex(
            field_list=field_list, stock_list=stock_list, period=period,
            start_time=start_time, end_time=end_time, count=count,
            dividend_type=dividend_type, fill_data=fill_data,
        )
        if data is None:
            raise RuntimeError("QMT batch market data unavailable")

        result = {}
        for stock in stock_list:
            frame = data.get(stock)
            if frame is None or not len(frame):
                result[stock] = []
                continue
            rows = []
            for _, row in frame.iterrows():
                bar = {}
                for field in field_list:
                    if field in frame.columns:
                        bar[field] = _num(row.get(field))
                if bar:
                    rows.append(bar)
            result[stock] = rows
        return result

    def get_tick_data(self, stock_code, count=100):
        tick = xtdata.get_full_tick([stock_code])
        if not tick:
            return {}
        return tick.get(stock_code) or {}

    def get_instrument_detail(self, stock_code):
        data = xtdata.get_instrument_detail(stock_code)
        if not data:
            raise RuntimeError("QMT instrument query unavailable for %s" % stock_code)
        return data

    def get_sector_list(self):
        # 大 QMT 枚举不了真实板块；不传 allow_fallback 会直接抛。
        # 传了则只有 13 个写死的常用名，不是终端的真实板块表。
        return xtdata.get_sector_list(allow_fallback=True)

    def get_stock_list_in_sector(self, sector_name):
        return xtdata.get_stock_list_in_sector(sector_name)

    # ---------- 日历 ----------
    def get_trading_calendar(self, market="SH", start_time="", end_time=""):
        try:
            dates = xtdata.get_trading_calendar(market, start_time, end_time)
        except Exception as exc:
            raise RuntimeError("QMT holiday calendar unavailable: %s" % exc) from exc
        if dates is None:
            raise RuntimeError("QMT calendar query unavailable")
        return [_as_yyyymmdd(d) for d in dates]

    def get_trading_dates(self, market, start_time, end_time):
        dates = xtdata.get_trading_dates(market, start_time, end_time, -1)
        if dates is None:
            raise RuntimeError("QMT historical calendar unavailable")
        # BigQMT 给 'YYYYMMDD' 字符串，MiniQMT 给毫秒时间戳 —— 两种都要认
        return [_as_yyyymmdd(d) for d in dates]

    # ---------- 扩展 ----------
    def get_divid_factors(self, stock_code):
        raw = xtdata.get_divid_factors(stock_code)
        if raw is None:
            raise RuntimeError("QMT dividend query unavailable for %s" % stock_code)
        if not raw:
            return {"columns": [], "rows": [], "index": [], "count": 0}
        # BigQMT 给 {毫秒时间戳字符串: [7 个因子]}，不是 DataFrame
        index = sorted(raw, key=lambda k: int(k))
        rows = [[_num(v) for v in raw[k]] for k in index]
        width = max((len(r) for r in rows), default=0)
        columns = DIVID_COLUMNS[:width] if width <= len(DIVID_COLUMNS) else \
            DIVID_COLUMNS + ["col%d" % i for i in range(len(DIVID_COLUMNS), width)]
        return {"columns": columns, "rows": rows,
                "index": [_as_yyyymmdd(k) for k in index], "count": len(rows)}

    def get_financial_data(self, stock_code):
        raw = xtdata.get_financial_data([stock_code])
        if raw is None or not len(raw):
            return {}
        return {"_raw_type": type(raw).__name__, "_len": len(raw)}


def _as_yyyymmdd(value):
    """日期归一：接受 'YYYYMMDD' 字符串或毫秒时间戳，统一输出 8 位字符串。"""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    text = str(value)
    if len(text) == 8 and text.isdigit():
        return text
    try:
        return datetime.fromtimestamp(int(value) / 1000,
                                      ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
    except (TypeError, ValueError, OSError):
        return text


# ======================================================================
# 契约校验
# ======================================================================
CODE = "510300.SH"
RESULTS = []


def check(name, endpoint, fn, verify=None):
    """跑一个接口，验 JSON 可序列化 + 契约，记录结论。"""
    try:
        value = fn()
    except Exception as exc:
        RESULTS.append((name, endpoint, "FAIL", "%s: %s" % (type(exc).__name__, str(exc)[:120])))
        print("  [FAIL] %-24s %s" % (name, str(exc)[:120]))
        if os.environ.get("PROTO_TRACE"):
            traceback.print_exc()
        return None

    try:
        json.dumps(value, allow_nan=False, default=str)
    except (ValueError, TypeError) as exc:
        RESULTS.append((name, endpoint, "FAIL", "JSON 序列化失败: %s" % str(exc)[:90]))
        print("  [FAIL] %-24s JSON 序列化失败: %s" % (name, str(exc)[:90]))
        return value

    note = ""
    if verify is not None:
        try:
            note = verify(value) or ""
        except Exception as exc:
            RESULTS.append((name, endpoint, "FAIL", "契约不符: %s" % str(exc)[:110]))
            print("  [FAIL] %-24s 契约不符: %s" % (name, str(exc)[:110]))
            return value

    status = "WARN" if note.startswith("!") else "OK"
    RESULTS.append((name, endpoint, status, note.lstrip("!")))
    print("  [%s] %-24s %s" % (" ok " if status == "OK" else "warn", name, note.lstrip("!")))
    return value


def main():
    from qmt_bridge.app.schemas.models import AssetResponse, Position

    print("=" * 78)
    print("BigQMT 后端原型 —— 非下单接口全量契约验证")
    print("=" * 78)
    be = BigQmtBackend()
    print("account = %s\n" % be.account_id)

    # ---- /assets ----
    def v_assets(a):
        cash = float(getattr(a, "cash", 0.0) or 0.0)
        mv = float(getattr(a, "market_value", 0.0) or 0.0)
        total = float(getattr(a, "total_asset", cash + mv) or (cash + mv))
        AssetResponse(cash=cash, market_value=mv, total_asset=total)
        return "AssetResponse 构造成功 total=%.2f" % total

    print("-- 账户 " + "-" * 60)
    check("get_assets", "GET /assets", be.get_assets, v_assets)

    def v_positions(rows):
        for r in rows:
            Position(**{k: v for k, v in r.items() if k != "account_id"})
        return "Position x%d 全部构造成功" % len(rows)

    check("get_positions", "GET /positions", be.get_positions, v_positions)

    ORDER_FIELDS = ["order_id", "stock_code", "order_status", "order_volume", "price",
                    "traded_volume", "strategy_name", "order_remark", "direction",
                    "offset_flag", "order_type", "order_time"]
    TRADE_FIELDS = ["order_id", "stock_code", "traded_price", "traded_volume",
                    "traded_time", "traded_amount", "strategy_name", "order_remark",
                    "direction", "offset_flag"]

    def v_rows(fields, label):
        def _v(rows):
            if not rows:
                return "!返回空列表，字段未经实际数据验证"
            missing = [f for f in fields if f not in rows[0]]
            if missing:
                raise AssertionError("缺字段 %s" % missing)
            nulls = [f for f in fields if rows[0].get(f) is None]
            return "%d 条，%d 字段齐全%s" % (
                len(rows), len(fields), ("（%s 为 null）" % ",".join(nulls)) if nulls else "")
        return _v

    check("query_orders", "GET /orders", be.query_orders, v_rows(ORDER_FIELDS, "order"))
    check("query_trades", "GET /trades", be.query_trades, v_rows(TRADE_FIELDS, "trade"))

    # ---- 行情 ----
    print("\n-- 行情 " + "-" * 60)

    def v_bars(period, expect_fields=True):
        def _v(payload):
            for key in ("stock_code", "dividend_type", "fill_data", "bars"):
                if key not in payload:
                    raise AssertionError("响应缺 %s" % key)
            bars = payload["bars"]
            if not bars:
                raise AssertionError("bars 为空")
            b = bars[0]
            need = ["time", "open", "high", "low", "close", "volume", "amount",
                    "preClose", "suspendFlag", "settle", "open_interest"]
            missing = [f for f in need if f not in b]
            if missing:
                raise AssertionError("bar 缺字段 %s" % missing)
            nulls = [f for f in need if b.get(f) is None]
            return "%s %d 根, 11 字段齐全%s" % (
                period, len(bars), ("（%s 为 null）" % ",".join(nulls)) if nulls else "")
        return _v

    check("get_market_data 1d", "GET /market_data",
          lambda: be.get_market_data(CODE, count=5, period="1d"), v_bars("1d"))
    check("get_market_data 1d 不复权", "GET /market_data",
          lambda: be.get_market_data(CODE, count=5, period="1d",
                                     dividend_type="none", fill_data=False), v_bars("1d"))
    check("get_market_data 1m", "GET /market_data",
          lambda: be.get_market_data(CODE, count=5, period="1m"), v_bars("1m"))
    check("get_market_data 5m", "GET /market_data",
          lambda: be.get_market_data(CODE, count=5, period="5m"), v_bars("5m"))
    check("get_market_data 区间", "GET /market_data",
          lambda: be.get_market_data(CODE, count=-1, start_time="20260801",
                                     end_time="20260904"), v_bars("区间"))

    def v_batch(payload):
        if not isinstance(payload, dict):
            raise AssertionError("应为 dict")
        empty = [k for k, v in payload.items() if not v]
        if empty:
            raise AssertionError("这些代码返回空: %s" % empty)
        first = list(payload.values())[0][0]
        return "%d 只, 每只 %d 根, 字段=%s" % (
            len(payload), len(list(payload.values())[0]), sorted(first))

    check("get_market_data_ex", "POST /market_data/batch",
          lambda: be.get_market_data_ex(
              stock_list=[CODE, "159919.SZ", "510500.SH"], period="1d", count=3),
          v_batch)

    check("download_history_data", "POST /data/download",
          lambda: be.get_market_data(CODE, count=0, download=True, period="1d",
                                     start_time="20260801", end_time="20260904"),
          lambda p: "下载已触发, bars=%d (契约就是空)" % len(p["bars"]))

    def v_tick(t):
        if not t:
            raise AssertionError("返回空")
        need = ["lastPrice", "open", "high", "low", "volume", "amount"]
        missing = [f for f in need if f not in t]
        if missing:
            raise AssertionError("缺字段 %s" % missing)
        return "%d 字段, lastPrice=%s" % (len(t), t.get("lastPrice"))

    check("get_tick_data", "GET /tick", lambda: be.get_tick_data(CODE), v_tick)

    def v_instrument(d):
        need = ["InstrumentID", "InstrumentName", "UpStopPrice", "DownStopPrice", "PreClose"]
        missing = [f for f in need if f not in d]
        if missing:
            raise AssertionError("缺字段 %s（示例代码在读这些）" % missing)
        return "%d 字段, %s" % (len(d), d.get("InstrumentName"))

    check("get_instrument_detail", "GET /instrument",
          lambda: be.get_instrument_detail(CODE), v_instrument)

    # ---- 板块 ----
    print("\n-- 板块 " + "-" * 60)
    check("get_sector_list", "GET /sectors", be.get_sector_list,
          lambda s: "!只有 %d 个兜底板块名，非终端真实板块表" % len(s))
    check("get_stock_list_in_sector", "GET /sector_stocks",
          lambda: be.get_stock_list_in_sector("沪深A股"),
          lambda s: "%d 只成分股" % len(s))

    # ---- 日历 ----
    print("\n-- 日历 " + "-" * 60)

    def v_cal(dates):
        if not dates:
            raise AssertionError("返回空")
        bad = [d for d in dates if not (len(d) == 8 and d.isdigit())]
        if bad:
            raise AssertionError("非 YYYYMMDD: %r" % bad[:3])
        return "%d 天, %s .. %s" % (len(dates), dates[0], dates[-1])

    check("get_trading_calendar", "GET /trading_calendar",
          lambda: be.get_trading_calendar("SH", "20260801", "20260910"), v_cal)
    check("get_trading_dates", "GET /trading_dates",
          lambda: be.get_trading_dates("SH", "20260801", "20260904"), v_cal)

    # ---- 扩展 ----
    print("\n-- 扩展 " + "-" * 60)

    def v_divid(d):
        for key in ("columns", "rows", "index", "count"):
            if key not in d:
                raise AssertionError("缺 %s" % key)
        if d["count"] == 0:
            return "!无分红记录"
        return "%d 条, columns=%s, index[0]=%s" % (d["count"], d["columns"], d["index"][0])

    check("get_divid_factors", "GET /dividends",
          lambda: be.get_divid_factors(CODE), v_divid)
    check("get_financial_data", "GET /financial",
          lambda: be.get_financial_data("600000.SH"),
          lambda d: "!返回 %r —— 大 QMT 上拿不到财务数据" % (d or "{}"))

    # ---- 汇总 ----
    print("\n" + "=" * 78)
    print("%-26s %-26s %s" % ("接口", "qmt_gate 端点", "结论"))
    print("-" * 78)
    for name, endpoint, status, note in RESULTS:
        mark = {"OK": "PASS", "WARN": "WARN", "FAIL": "FAIL"}[status]
        print("%-26s %-26s [%s] %s" % (name, endpoint, mark, note))
    print("-" * 78)
    counts = {s: sum(1 for r in RESULTS if r[2] == s) for s in ("OK", "WARN", "FAIL")}
    print("PASS %(OK)d   WARN %(WARN)d   FAIL %(FAIL)d" % counts)
    print("=" * 78)


if __name__ == "__main__":
    main()
