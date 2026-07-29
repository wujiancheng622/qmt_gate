"""QMT / xtquant 适配层。

这是整个 QMT-bridge 项目最核心的服务模块，负责把底层的 QMT/xtquant 能力
包装成统一、稳定、可被路由层调用的方法。

本模块主要承担 5 类职责：

1. 管理与 QMT 的连接生命周期
2. 封装交易接口，例如下单、撤单、查委托、查成交
3. 封装行情接口，例如 K 线、Tick、板块、合约详情
4. 接收 QMT 回调，并将事件放入队列供 WebSocket 推送使用
"""

import logging
import queue
import threading
import time
from typing import Dict, List, Set

from xtquant import xtconstant
from xtquant.xttrader import XtQuantTrader, XtQuantTraderCallback
from xtquant.xttype import StockAccount

from ..core.config import settings
from ..schemas.models import OrderRequest

logger = logging.getLogger(__name__)


def _mask_account(account_id: object) -> str:
    value = str(account_id or "")
    return f"{value[:2]}***{value[-2:]}" if len(value) >= 5 else "***"


class QMTService(XtQuantTraderCallback):
    """QMT 服务单例。

    为什么做成单例：

    - 整个进程里通常只需要一个 QMT 连接上下文
    - 避免多个实例同时连同一个账户，导致状态混乱
    - 方便让路由层通过全局 `qmt_service` 访问同一份连接状态和事件队列
    """

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(QMTService, cls).__new__(cls)
            cls._instance.initialized = False
        return cls._instance

    def __init__(self):
        if self.initialized:
            return

        # 账户、路径、会话号都属于“连接级”信息，在服务实例初始化时一次性确定。
        self.account_id = settings.ACCOUNT_ID
        self.mini_qmt_path = settings.MINI_QMT_PATH
        self.session_id = int(time.time())
        self.queue = queue.Queue()  # 订单/成交回调通过该队列向 WebSocket 层传递
        self.connected = False  # 当前是否已完成 QMT 连接

        # 重连相关状态
        self._reconnect_thread = None
        self._reconnect_stop = threading.Event()
        # 记录已推送过的 order_id 和 成交记录，用于重连后去重
        self._pushed_order_ids: Set[str] = set()
        self._pushed_trade_keys: Set[str] = set()

        self.trader = XtQuantTrader(self.mini_qmt_path, self.session_id)
        self.account = StockAccount(self.account_id)

        self.initialized = True

    def start(self):
        """启动 QMT 服务并尝试建立连接。"""

        print("Starting QMT Service...")
        self.trader.register_callback(self)
        self.trader.start()
        res = self.trader.connect()

        if res == 0:
            self.connected = True
            # 连接成功后订阅账户，后续订单/成交回调才会被推送回来。
            self.trader.subscribe(self.account)
            print("QMT Connected successfully")
        else:
            print(f"QMT Connection failed: {res}")
            # 首次启动连接失败也启动后台重连
            self._start_reconnect()

    def stop(self):
        """停止底层 trader、重连线程并标记连接断开。"""

        # 先停重连线程，避免在 trader.stop() 过程中又触发重连
        self._stop_reconnect()
        self.trader.stop()
        self.connected = False

    def submit_order(self, order: OrderRequest) -> int:
        """提交订单到 QMT。

        这里不直接关心 HTTP 或 JSON，只接受已经过 Pydantic 校验的 `OrderRequest`。
        """

        if not self.connected:
            raise RuntimeError("QMT not connected")

        # 指定价格走限价；price=0 表示使用交易所对手方最优价。
        # 不使用裸数字，避免把 LATEST_PRICE(5) 误当成对手方最优价。
        price_type = (
            xtconstant.FIX_PRICE
            if float(order.price) > 0
            else xtconstant.MARKET_PEER_PRICE_FIRST
        )
        return self.trader.order_stock(
            self.account,
            order.stock_code,
            order.direction.value,
            int(order.volume),
            price_type,
            order.price,
            order.strategy_id,
            order.order_remark,
        )

    def get_assets(self):
        """获取账户资产。

        返回值是 xtquant 返回的资产对象。
        """

        if not self.connected:
            raise RuntimeError("QMT not connected")
        assets = self.trader.query_stock_asset(self.account)
        if assets is None:
            raise RuntimeError("QMT asset query unavailable")
        return assets

    def get_positions(self) -> List[Dict]:
        """获取持仓列表，并统一整理成字典列表。"""

        if not self.connected:
            raise RuntimeError("QMT not connected")

        # 注意：query_stock_position(account, code) 只返回单只股票持仓，
        # query_stock_positions(account) 才返回全部持仓列表。
        positions = self.trader.query_stock_positions(self.account)
        if positions is None:
            raise RuntimeError("QMT position query unavailable")
        if not positions:
            return []

        return [
            {
                "account_id": getattr(p, "account_id", self.account_id),
                "stock_code": p.stock_code,
                "volume": p.volume,
                "can_use_volume": p.can_use_volume,
                "open_price": p.open_price,
                "market_value": p.market_value
            }
            for p in positions
        ]

    def get_market_data(self, stock_code: str, count: int = 10, start_time: str = None, end_time: str = None, download: bool = False, period: str = "1d", dividend_type: str = "front"):
        """获取单只证券行情，并整理为 JSON 友好的 bars 结构。

        这是桥接层最关键的方法之一，因为 `xtdata.get_market_data()` 返回的是
        更偏 DataFrame/矩阵风格的数据，而 HTTP API 更适合返回按 bar 组织的列表。
        """

        try:
            from xtquant import xtdata
        except ImportError:
            raise RuntimeError("xtdata module not available in current environment")

        # 分钟级别数据需要先下载历史数据
        if period in ["1m", "5m"] and not download:
            print(f"Warning: {period} data requires download=True for historical data. Auto-enabling download.")
            download = True

        if download:
            # 下载动作与查询动作解耦是为了兼顾：
            # - 初次拉分钟线时先补历史
            # - 后续查询仍走统一接口
            download_start = start_time if start_time else "20200101"
            download_end = end_time if end_time else ""
            print(f"Downloading {period} history for {stock_code} from {download_start} to {download_end}")
            xtdata.download_history_data(
                stock_code=stock_code,
                period=period,
                start_time=download_start,
                end_time=download_end,
            )
            
        data = xtdata.get_market_data(
            field_list=["time", "open", "high", "low", "close", "volume", "amount", "settle", "openInterest"],
            stock_list=[stock_code],
            period=period,
            count=count,
            start_time=start_time if start_time else "",
            end_time=end_time if end_time else "",
            dividend_type=dividend_type,
            fill_data=True,
        )

        # xtdata 返回的是 field -> DataFrame 的结构，
        # 每个字段一张表、行是股票、列是时间点。
        # 下面要把它重新组装成客户端更容易消费的 bars 列表。
        # 注意：xtdata 的字段名使用驼峰（如 openInterest），不是下划线
        time_df = data.get("time")
        open_df = data.get("open")
        high_df = data.get("high")
        low_df = data.get("low")
        close_df = data.get("close")
        volume_df = data.get("volume")
        amount_df = data.get("amount")
        settle_df = data.get("settle")
        oi_df = data.get("openInterest")

        # 调试日志：返回数据概况，帮助排查空数据问题
        if time_df is None:
            print(f"DEBUG get_market_data: time_df is None. data keys={list(data.keys()) if data else 'empty'}")
        elif stock_code not in time_df.index:
            print(f"DEBUG get_market_data: stock_code '{stock_code}' not in index. index={list(time_df.index)}")

        if time_df is None or stock_code not in time_df.index:
            return {"stock_code": stock_code, "bars": []}

        columns = list(time_df.columns)
        result: List[Dict] = []

        for col in columns:
            result.append(
                {
                    "time": int(time_df.loc[stock_code, col]),
                    "open": float(open_df.loc[stock_code, col]) if open_df is not None else None,
                    "high": float(high_df.loc[stock_code, col]) if high_df is not None else None,
                    "low": float(low_df.loc[stock_code, col]) if low_df is not None else None,
                    "close": float(close_df.loc[stock_code, col]) if close_df is not None else None,
                    "volume": int(volume_df.loc[stock_code, col]) if volume_df is not None else 0,
                    "amount": float(amount_df.loc[stock_code, col]) if amount_df is not None else 0.0,
                    "settle": float(settle_df.loc[stock_code, col]) if settle_df is not None else None,
                    "open_interest": int(oi_df.loc[stock_code, col]) if oi_df is not None else 0,
                }
            )
        return {"stock_code": stock_code, "bars": result}

    def get_tick_data(self, stock_code: str, count: int = 100):
        """获取最新 Tick。"""

        from xtquant import xtdata
        tick = xtdata.get_full_tick([stock_code])
        if not tick:
            return {}
        data = tick.get(stock_code)
        if not data:
            return {}
        # 直接返回 xtdata 原始字段名，方便对照 xtdata 文档
        return data

    def get_sector_list(self):
        """获取板块列表。"""

        from xtquant import xtdata
        return xtdata.get_sector_list()

    def get_stock_list_in_sector(self, sector_name: str):
        """获取指定板块下的证券列表。"""

        from xtquant import xtdata
        return xtdata.get_stock_list_in_sector(sector_name)

    def get_instrument_detail(self, stock_code: str):
        """获取证券基础信息。"""

        from xtquant import xtdata
        data = xtdata.get_instrument_detail(stock_code)
        return data if data else {}

    def get_trading_calendar(
        self,
        market: str = "SH",
        start_time: str = "",
        end_time: str = "",
    ) -> list[str]:
        """获取指定市场交易日历（含节假日与周末的精确跳过）。

        - market      SH / SZ（xtdata 目前只支持这两个）
        - start_time  '20200101' 8 位字符串，为空表示历史起点
        - end_time    '20261231' 8 位字符串，为空表示当前时间
        - 返回        8 位日期字符串 list
        """

        from xtquant import xtdata

        return xtdata.get_trading_calendar(market, start_time, end_time)

    def cancel_order(self, order_id: str):
        """撤单。"""

        if not self.connected:
            raise RuntimeError("QMT not connected")
        return self.trader.cancel_order_stock(self.account, int(order_id))

    def query_orders(self, cancelable_only: bool = False):
        """查询委托列表，并整理成可 JSON 序列化的结构。"""

        if not self.connected:
            raise RuntimeError("QMT not connected")
        orders = self.trader.query_stock_orders(self.account, cancelable_only)
        if orders is None:
            raise RuntimeError("QMT order query unavailable")
        return [
            {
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
                "order_time": o.order_time
            }
            for o in orders
        ]

    def query_trades(self):
        """查询成交列表，并整理成可 JSON 序列化的结构。"""

        if not self.connected:
            raise RuntimeError("QMT not connected")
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
                "offset_flag": t.offset_flag
            }
            for t in trades
        ]

    # --- 扩展能力 ---
    def get_financial_data(self, stock_code: str):
        """获取财务数据。

        xtdata.get_financial_data 返回 {stock: {table: DataFrame}} 结构，
        DataFrame 无法直接 JSON 序列化，这里转成 dict 再返回。
        """

        from xtquant import xtdata
        raw = xtdata.get_financial_data([stock_code])
        if not raw:
            return {}
        # 把每张 DataFrame 转成 {columns: [...], rows: [[...], ...]}
        result = {}
        for stock, tables in raw.items():
            stock_data = {}
            for table_name, df in tables.items():
                if df is None or (hasattr(df, "empty") and df.empty):
                    stock_data[table_name] = {"columns": [], "rows": [], "count": 0}
                else:
                    stock_data[table_name] = {
                        "columns": list(df.columns),
                        "rows": df.values.tolist(),
                        "count": len(df),
                    }
            result[stock] = stock_data
        return result

    def get_divid_factors(self, stock_code: str):
        """获取分红送转因子。

        xtdata.get_divid_factors 返回 DataFrame，无法直接 JSON 序列化，
        这里转成 dict 再返回。
        """

        from xtquant import xtdata
        df = xtdata.get_divid_factors(stock_code)
        if df is None or (hasattr(df, "empty") and df.empty):
            return {"columns": [], "rows": [], "count": 0}
        return {
            "columns": list(df.columns),
            "rows": df.values.tolist(),
            "index": list(df.index),
            "count": len(df),
        }

    def subscribe_whole_quote(self, market_list: List[str]):
        """订阅全市场行情。"""

        from xtquant import xtdata
        xtdata.subscribe_whole_quote(market_list)

    def get_market_data_ex(self, field_list: List[str] = None, stock_list: List[str] = None, period: str = "1d", start_time: str = "", end_time: str = "", count: int = -1, dividend_type: str = "front", fill_data: bool = True):
        """获取批量行情，并转换成按股票分组的 JSON 结构。

        返回结构示意：

        {
            "600000.SH": [{"time": ..., "open": ..., "close": ...}, ...],
            "600036.SH": [...]
        }
        """

        from xtquant import xtdata

        if not field_list:
            field_list = ["time", "open", "high", "low", "close", "volume", "amount"]

        if not stock_list:
            return {}

        # 先下载再查询，确保本地有缓存
        for stock in stock_list:
            dl_start = start_time if start_time else "20200101"
            xtdata.download_history_data(stock_code=stock, period=period, start_time=dl_start, end_time=end_time)

        data = xtdata.get_market_data(
            field_list=field_list,
            stock_list=stock_list,
            period=period,
            start_time=start_time,
            end_time=end_time,
            count=count,
            dividend_type=dividend_type,
            fill_data=fill_data
        )

        # 调试日志：检查返回数据
        if "time" not in data or data.get("time") is None:
            print(f"DEBUG get_market_data_ex: no time field. period={period} count={count} start={start_time} end={end_time} data_keys={list(data.keys()) if data else 'empty'}")
        else:
            time_df = data["time"]
            print(f"DEBUG get_market_data_ex: time_df shape={time_df.shape} index={list(time_df.index)} cols_count={len(time_df.columns)}")

        # 这里的核心工作仍然是“DataFrame 风格 -> JSON 风格”的转换。
        result = {}

        for stock in stock_list:
            stock_data = []
            if "time" not in data or data["time"] is None:
                result[stock] = []
                continue

            time_df = data["time"]
            if stock not in time_df.index:
                result[stock] = []
                continue

            columns = list(time_df.columns)

            for col in columns:
                bar = {}
                for field in field_list:
                    if field in data and data[field] is not None:
                        field_df = data[field]
                        if stock in field_df.index:
                            val = field_df.loc[stock, col]
                            # numpy / pandas 标量先转成原生 Python 类型，
                            # 否则后续 JSON 序列化可能出现兼容性问题。
                            if hasattr(val, "item"):
                                val = val.item()
                            bar[field] = val
                if bar:
                    stock_data.append(bar)

            result[stock] = stock_data

        return result

    # --- Callbacks ---
    def on_stock_order(self, order):
        """订单状态更新回调。

        注意这里不直接做网络发送，而是先写入线程安全队列，
        再由 WebSocket 端去消费，避免回调线程和异步发送逻辑直接耦合。
        """

        order_id = str(order.order_id)
        # 记录已推送的 order_id，用于重连后去重
        self._pushed_order_ids.add(order_id)

        event = {
            "type": "ORDER_UPDATE",
            "timestamp": time.time(),
            "data": {
                "order_id": order_id,
                "status": order.order_status,
                "stock_code": order.stock_code,
                "volume": order.order_volume,
                "strategy_name": getattr(order, "strategy_name", ""),
                "order_remark": getattr(order, "order_remark", "")
            }
        }
        self.queue.put(event)

    def on_stock_trade(self, trade):
        """成交回报回调。"""

        order_id = str(trade.order_id)
        traded_time = str(trade.traded_time)
        # 用 order_id + traded_time 组合作为成交的唯一键
        trade_key = f"{order_id}_{traded_time}"
        self._pushed_trade_keys.add(trade_key)

        event = {
            "type": "TRADE_REPORT",
            "timestamp": time.time(),
            "data": {
                "order_id": order_id,
                "stock_code": trade.stock_code,
                "traded_price": trade.traded_price,
                "traded_volume": trade.traded_volume,
                "traded_time": trade.traded_time
            }
        }
        self.queue.put(event)

    def on_stock_asset(self, asset):
        """资金变动回调。

        当账户资金发生变化（如下单冻结、成交扣款等）时触发。
        """

        logger.info(
            "Asset update: account=%s, cash=%s, total_asset=%s",
            _mask_account(getattr(asset, "account_id", "")),
            getattr(asset, "cash", ""),
            getattr(asset, "total_asset", ""),
        )
        event = {
            "type": "ASSET_UPDATE",
            "timestamp": time.time(),
            "data": {
                "account_id": str(getattr(asset, "account_id", "")),
                "cash": getattr(asset, "cash", 0.0),
                "market_value": getattr(asset, "market_value", 0.0),
                "total_asset": getattr(asset, "total_asset", 0.0)
            }
        }
        self.queue.put(event)

    def on_order_error(self, order_error):
        """下单失败回调。

        QMT 拒绝委托时触发，例如余额不足、代码无效、超出涨跌停等。
        """

        logger.warning("Order error: order_id=%s, error_id=%s, error_msg=%s",
                       getattr(order_error, "order_id", ""),
                       getattr(order_error, "error_id", ""),
                       getattr(order_error, "error_msg", ""))
        event = {
            "type": "ORDER_ERROR",
            "timestamp": time.time(),
            "data": {
                "order_id": str(getattr(order_error, "order_id", "")),
                "error_id": getattr(order_error, "error_id", 0),
                "error_msg": getattr(order_error, "error_msg", ""),
                "strategy_name": getattr(order_error, "strategy_name", ""),
                "order_remark": getattr(order_error, "order_remark", "")
            }
        }
        self.queue.put(event)

    def on_cancel_error(self, cancel_error):
        """撤单失败回调。

        QMT 拒绝撤单时触发，例如订单已成交、订单不存在等。
        """

        logger.warning("Cancel error: order_id=%s, error_id=%s, error_msg=%s",
                       getattr(cancel_error, "order_id", ""),
                       getattr(cancel_error, "error_id", ""),
                       getattr(cancel_error, "error_msg", ""))
        event = {
            "type": "CANCEL_ERROR",
            "timestamp": time.time(),
            "data": {
                "order_id": str(getattr(cancel_error, "order_id", "")),
                "order_sysid": getattr(cancel_error, "order_sysid", ""),
                "error_id": getattr(cancel_error, "error_id", 0),
                "error_msg": getattr(cancel_error, "error_msg", "")
            }
        }
        self.queue.put(event)

    def on_disconnected(self):
        """QMT 断连回调。

        标记断连状态并通知 WebSocket 客户端，
        同时启动后台重连线程自动恢复连接。
        """

        logger.warning("QMT Disconnected, starting auto-reconnect...")
        self.connected = False
        self.queue.put({"type": "ERROR", "data": {"message": "Disconnected, reconnecting..."}})
        self._start_reconnect()

    # --- 重连机制 ---
    def _start_reconnect(self):
        """启动后台重连线程（如果尚未启动）。"""

        if self._reconnect_thread is not None and self._reconnect_thread.is_alive():
            # 重连线程已经在跑了，不重复启动
            return
        self._reconnect_stop.clear()
        self._reconnect_thread = threading.Thread(
            target=self._reconnect_loop,
            name="qmt-reconnect",
            daemon=True
        )
        self._reconnect_thread.start()

    def _stop_reconnect(self):
        """停止重连线程。"""

        self._reconnect_stop.set()
        if self._reconnect_thread is not None:
            self._reconnect_thread.join(timeout=5)
            self._reconnect_thread = None

    def _reconnect_loop(self):
        """后台重连循环。

        每 5 秒尝试一次重连，直到成功或服务被停止。
        重连成功后自动补充查询断连期间的委托和成交。
        """

        attempt = 0
        reconnect_interval = 5  # 重试间隔（秒）

        while not self._reconnect_stop.is_set():
            attempt += 1
            logger.info("Reconnect attempt %d (waiting %ss)...", attempt, reconnect_interval)

            # 等待重试间隔（可被 stop 提前中断）
            if self._reconnect_stop.wait(reconnect_interval):
                break

            if self._reconnect_stop.is_set():
                break

            try:
                # 每次重连需要创建新的 trader 实例
                # 因为旧连接的 trader 对象可能已经处于无效状态
                self.session_id = int(time.time())
                new_trader = XtQuantTrader(self.mini_qmt_path, self.session_id)
                new_trader.register_callback(self)
                new_trader.start()
                res = new_trader.connect()

                if res == 0:
                    new_trader.subscribe(self.account)
                    # 替换旧 trader
                    try:
                        self.trader.stop()
                    except Exception:
                        pass
                    self.trader = new_trader
                    self.connected = True
                    logger.info("QMT reconnected successfully after %d attempts.", attempt)

                    # 通知 WebSocket 客户端已恢复
                    self.queue.put({
                        "type": "INFO",
                        "data": {"message": "Reconnected", "attempts": attempt}
                    })

                    # 补充查询断连期间的委托和成交
                    self._sync_missed_orders()
                    break
                else:
                    logger.warning("Reconnect attempt %d failed: connect returned %s", attempt, res)
                    try:
                        new_trader.stop()
                    except Exception:
                        pass
            except Exception as e:
                logger.warning("Reconnect attempt %d failed with exception: %s", attempt, e)

    def _sync_missed_orders(self):
        """重连后补充查询当日委托和成交。

        QMT 断连期间发生的委托状态变化和成交不会通过回调补发，
        但 query_stock_orders / query_stock_trades 返回的是当日全量数据，
        所以可以查出断连期间错过的记录，做去重后塞入 queue。
        """

        try:
            # 查询全量委托，筛选出之前没推送过的
            orders = self.trader.query_stock_orders(self.account, False)
            new_order_count = 0
            for o in (orders or []):
                order_id = str(o.order_id)
                if order_id not in self._pushed_order_ids:
                    new_order_count += 1
                    event = {
                        "type": "ORDER_UPDATE",
                        "timestamp": time.time(),
                        "data": {
                            "order_id": order_id,
                            "status": o.order_status,
                            "stock_code": o.stock_code,
                            "volume": o.order_volume,
                            "strategy_name": getattr(o, "strategy_name", ""),
                            "order_remark": getattr(o, "order_remark", "")
                        }
                    }
                    self.queue.put(event)

            # 查询全量成交，筛选出之前没推送过的
            trades = self.trader.query_stock_trades(self.account)
            new_trade_count = 0
            for t in (trades or []):
                order_id = str(t.order_id)
                traded_time = str(t.traded_time)
                trade_key = f"{order_id}_{traded_time}"
                if trade_key not in self._pushed_trade_keys:
                    new_trade_count += 1
                    event = {
                        "type": "TRADE_REPORT",
                        "timestamp": time.time(),
                        "data": {
                            "order_id": order_id,
                            "stock_code": t.stock_code,
                            "traded_price": t.traded_price,
                            "traded_volume": t.traded_volume,
                            "traded_time": t.traded_time
                        }
                    }
                    self.queue.put(event)

            logger.info("Synced missed data after reconnect: %d new orders, %d new trades",
                        new_order_count, new_trade_count)
        except Exception as e:
            logger.error("Failed to sync missed orders/trades after reconnect: %s", e)


# 全局单例实例，供整个 FastAPI 服务共享。
qmt_service = QMTService()
