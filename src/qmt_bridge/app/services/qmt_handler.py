"""QMT / xtquant 适配层。

这是整个 QMT-bridge 项目最核心的服务模块，负责把底层的 QMT/xtquant 能力
包装成统一、稳定、可被路由层调用的方法。

本模块主要承担 5 类职责：

1. 管理与 QMT 的连接生命周期
2. 封装交易接口，例如下单、撤单、查委托、查成交
3. 封装行情接口，例如 K 线、Tick、板块、合约详情
4. 提供 Mock 模式，便于无 QMT 环境下调试
5. 接收 QMT 回调，并将事件放入队列供 WebSocket 推送使用
"""

import time
import queue
from typing import List, Dict
from ..core.config import settings
from ..schemas.models import OrderRequest, Position

# 只有在真实模式下才尝试导入 xtquant。
# 这样做的好处是：
# - 非 Windows 环境也能 import 本模块
# - 本地联调或 CI 时可以走 Mock 分支
try:
    if not settings.MOCK_MODE:
        from xtquant.xttrader import XtQuantTrader, XtQuantTraderCallback
        from xtquant.xttype import StockAccount, XtOrder
        import xtquant.xtconstant as xtconstant
    else:
        raise ImportError("Mock Mode")
except ImportError:
    # ------------------------------
    # Mock 替身类
    # ------------------------------
    # 这些类只提供最小接口面，使外层代码在无 xtquant 环境中仍可运行。
    class XtQuantTrader:
        def __init__(self, path, session): pass
        def start(self): pass
        def connect(self): return 0
        def subscribe(self, acc): pass
        def register_callback(self, cb): pass
        def order_stock(self, acc, code, dir, vol, type, price, strategy, remark): return 1001
        def query_stock_asset(self, acc): return None
        def query_stock_position(self, acc, code): return []
        def stop(self): pass

    class StockAccount:
        def __init__(self, acc_id): self.account_id = acc_id

    class XtQuantTraderCallback:
        pass
    
    class XtOrder:
        pass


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

        self.trader = XtQuantTrader(self.mini_qmt_path, self.session_id)
        self.account = StockAccount(self.account_id)

        self.initialized = True

    def start(self):
        """启动 QMT 服务并尝试建立连接。"""

        print(f"Starting QMT Service (Mock={settings.MOCK_MODE})...")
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

    def stop(self):
        """停止底层 trader 并标记连接断开。"""

        self.trader.stop()
        self.connected = False

    def submit_order(self, order: OrderRequest) -> int:
        """提交订单到 QMT。

        这里不直接关心 HTTP 或 JSON，只接受已经过 Pydantic 校验的 `OrderRequest`。
        """

        if not self.connected and not settings.MOCK_MODE:
            raise RuntimeError("QMT not connected")

        # Price Type 5 通常表示对手方最优价，比较适合 A 股常见交易场景。
        # 如果以后要细化委托类型，这里会是重点改造点之一。
        return self.trader.order_stock(
            self.account,
            order.stock_code,
            order.direction.value,
            int(order.volume),
            5,
            order.price,
            order.strategy_id,
            order.order_remark
        )

    def get_assets(self):
        """获取账户资产。

        返回值在真实模式和 Mock 模式下可能来源不同：

        - 真实模式：xtquant 返回的资产对象
        - Mock 模式：本地构造的 dict
        """

        if not self.connected and not settings.MOCK_MODE:
            return None
        if settings.MOCK_MODE:
            return {
                "account_id": self.account_id,
                "cash": 1000000.0,
                "frozen_cash": 0.0,
                "market_value": 500000.0,
                "total_asset": 1500000.0
            }
        return self.trader.query_stock_asset(self.account)

    def get_positions(self) -> List[Position]:
        """获取持仓列表，并统一整理成字典列表。"""

        if not self.connected and not settings.MOCK_MODE:
            return []
        if settings.MOCK_MODE:
            return [
                {
                    "account_id": self.account_id,
                    "stock_code": "600000.SH",
                    "volume": 1000,
                    "can_use_volume": 1000,
                    "open_price": 10.0,
                    "market_value": 10500.0
                }
            ]

        positions = self.trader.query_stock_position(self.account, "")
        if not positions:
            return []

        # 某些 QMT 版本在只返回一条持仓时可能直接给单对象而不是列表，
        # 这里统一包成列表，方便后续处理逻辑保持稳定。
        if not isinstance(positions, list):
            positions = [positions]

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

        if settings.MOCK_MODE:
            # Mock 模式直接返回构造的 K 线，便于前后端或外部系统联调。
            import random

            mock_bars = []
            base_price = 10.0
            for i in range(count if count > 0 else 10):
                base_price += random.uniform(-0.5, 0.5)
                mock_bars.append({
                    "time": 20230101000000 + i * 10000,  # Mock 时间戳
                    "open": base_price,
                    "high": base_price + 0.2,
                    "low": base_price - 0.2,
                    "close": base_price + 0.1,
                    "volume": 1000 + i,
                    "amount": 10000.0 + i * 10,
                    "settle": base_price,
                    "open_interest": 0
                })
            return {"stock_code": stock_code, "bars": mock_bars, "period": period, "note": "mock_data"}
            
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
            field_list=["time", "open", "high", "low", "close", "volume", "amount", "settle", "open_interest"],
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
        time_df = data.get("time")
        open_df = data.get("open")
        high_df = data.get("high")
        low_df = data.get("low")
        close_df = data.get("close")
        volume_df = data.get("volume")
        amount_df = data.get("amount")
        settle_df = data.get("settle")
        oi_df = data.get("open_interest")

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
        """获取最新 Tick，并统一字段名。"""

        if settings.MOCK_MODE:
            return {
                "time": 20230101100000,
                "price": 10.5,
                "open": 10.0,
                "high": 11.0,
                "low": 9.5,
                "last_close": 10.0,
                "amount": 100000.0,
                "volume": 10000,
                "pvolume": 10000,
                "stock_status": 0,
                "open_int": 0,
                "last_settle_price": 10.0,
                "settle_price": 10.5,
                "ask_price": [10.6, 10.7, 10.8, 10.9, 11.0],
                "ask_vol": [100, 200, 300, 400, 500],
                "bid_price": [10.4, 10.3, 10.2, 10.1, 10.0],
                "bid_vol": [100, 200, 300, 400, 500]
            }
        from xtquant import xtdata
        tick = xtdata.get_full_tick([stock_code])
        if not tick:
            return {}
        data = tick.get(stock_code)
        if not data:
            return {}
        return {
            "time": data.get("time"),
            "price": data.get("lastPrice"),
            "open": data.get("open"),
            "high": data.get("high"),
            "low": data.get("low"),
            "last_close": data.get("lastClose"),
            "amount": data.get("amount"),
            "volume": data.get("volume"),
            "pvolume": data.get("pvolume"),
            "stock_status": data.get("stockStatus"),
            "open_int": data.get("openInt"),
            "last_settle_price": data.get("lastSettlePrice"),
            "settle_price": data.get("settlePrice"),
            "ask_price": data.get("askPrice"),
            "ask_vol": data.get("askVol"),
            "bid_price": data.get("bidPrice"),
            "bid_vol": data.get("bidVol")
        }

    def get_sector_list(self):
        """获取板块列表。"""

        if settings.MOCK_MODE:
            return []
        from xtquant import xtdata
        return xtdata.get_sector_list()

    def get_stock_list_in_sector(self, sector_name: str):
        """获取指定板块下的证券列表。"""

        if settings.MOCK_MODE:
            return []
        from xtquant import xtdata
        return xtdata.get_stock_list_in_sector(sector_name)

    def get_instrument_detail(self, stock_code: str):
        """获取证券基础信息。"""

        if settings.MOCK_MODE:
            return {}
        from xtquant import xtdata
        data = xtdata.get_instrument_detail(stock_code)
        return data if data else {}

    def cancel_order(self, order_id: str):
        """撤单。"""

        if not self.connected and not settings.MOCK_MODE:
            raise RuntimeError("QMT not connected")
        return self.trader.cancel_order_stock(self.account, int(order_id))

    def query_orders(self, cancelable_only: bool = False):
        """查询委托列表，并整理成可 JSON 序列化的结构。"""

        if not self.connected and not settings.MOCK_MODE:
            return []
        orders = self.trader.query_stock_orders(self.account, cancelable_only)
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

        if not self.connected and not settings.MOCK_MODE:
            return []
        trades = self.trader.query_stock_trades(self.account)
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
    # 这一组接口主要覆盖融资融券、新股申购、财务、日历、L2 等非核心最小集合。
    def get_credit_detail(self):
        """查询融资融券账户详情。"""

        if not self.connected and not settings.MOCK_MODE:
            return None
        if settings.MOCK_MODE:
            return {
                "account_id": self.account_id,
                "status": 1,
                "order_limit": 1000000.0,
                "credit_ratio": 1.5,
                "available_margin": 500000.0,
                "maintenance_ratio": 1.3,
                "total_liability": 200000.0,
                "cash_asset": 300000.0,
                "market_value": 400000.0
            }
        return self.trader.query_credit_detail(self.account)

    def get_credit_liability(self):
        """查询融资负债。

        这里做了版本兼容处理，因为不同 xtquant / QMT 版本的函数名不完全一致。
        """

        if not self.connected and not settings.MOCK_MODE:
            return None
        if settings.MOCK_MODE:
            return []
        # QMT SDK 兼容性处理：不同版本 API 名称可能不同
        # 常见名称：query_credit_liability, query_stk_liability等
        if hasattr(self.trader, "query_credit_liability"):
            return self.trader.query_credit_liability(self.account)
        return []

    def get_stk_compacts(self):
        """查询融资融券合约。"""

        if not self.connected and not settings.MOCK_MODE:
            return None
        if settings.MOCK_MODE:
            return []
        if hasattr(self.trader, "query_stk_compacts"):
            return self.trader.query_stk_compacts(self.account)
        return []

    def get_new_purchase_limit(self):
        """查询新股申购额度。"""

        if not self.connected and not settings.MOCK_MODE:
            return None
        if settings.MOCK_MODE:
            return {
                "max_buy_amount": 5000,
                "market_value": 100000.0
            }
        return self.trader.query_new_purchase_limit(self.account)

    def get_ipo_data(self):
        """查询 IPO 数据。"""

        if not self.connected and not settings.MOCK_MODE:
            return None
        if settings.MOCK_MODE:
            return [
                {
                    "stock_code": "603999.SH",
                    "stock_name": "Test IPO",
                    "price": 10.0,
                    "limit_amount": 1000
                }
            ]
        return self.trader.query_ipo_data()

    def get_financial_data(self, stock_code: str):
        """获取财务数据。"""

        if settings.MOCK_MODE:
            return {
                stock_code: [
                    {
                        "report_date": "20231231",
                        "eps": 0.5,
                        "roe": 12.5
                    }
                ]
            }
        from xtquant import xtdata
        return xtdata.get_financial_data([stock_code])

    def get_trading_calendar(self, market: str, start_time: str = "", end_time: str = ""):
        """获取交易日历。

        不同 xtquant 版本对这个接口的支持不完全一致，所以这里做了兜底处理。
        """

        if settings.MOCK_MODE:
            return ["20240101", "20240102", "20240103"]
        from xtquant import xtdata
        try:
            # 如果调用方没传时间范围，则给一个较稳妥的默认区间。
            if not start_time:
                start_time = "20200101"
            if not end_time:
                import datetime
                end_time = datetime.datetime.now().strftime("%Y%m%d")
                
            return xtdata.get_trading_calendar(market, start_time, end_time)
        except Exception as e:
            msg = str(e)
            print(f"Warning: get_trading_calendar failed: {msg}")
            return []

    def get_divid_factors(self, stock_code: str):
        """获取分红送转因子。"""

        if settings.MOCK_MODE:
            return {
                "20230601": {"dr": 0.5, "cash": 0.2}
            }
        from xtquant import xtdata
        return xtdata.get_divid_factors(stock_code)

    def subscribe_whole_quote(self, market_list: List[str]):
        """订阅全市场行情。"""

        if settings.MOCK_MODE:
            return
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

        if settings.MOCK_MODE:
            return {}
        from xtquant import xtdata

        if not field_list:
            field_list = ["time", "open", "high", "low", "close", "volume", "amount"]

        if not stock_list:
            return {}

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

    def get_l2_quote(self, stock_code: str):
        """获取 L2 行情。

        L2 数据通常需要额外权限或订阅，因此这里对常见权限错误做了友好提示。
        """

        if settings.MOCK_MODE:
            return {}
        from xtquant import xtdata
        try:
            result = xtdata.get_l2_quote([stock_code])
            return result.get(stock_code, {}) if result else {}
        except Exception as e:
            error_msg = str(e)
            if "invalid" in error_msg.lower() or "not found" in error_msg.lower():
                return {"error": "Stock code invalid or L2 data not available. Requires Level 2 market data subscription."}
            raise

    def get_l2_order(self, stock_code: str):
        """获取 L2 委托队列。"""

        if settings.MOCK_MODE:
            return {}
        from xtquant import xtdata
        try:
            result = xtdata.get_l2_order([stock_code])
            return result.get(stock_code, {}) if result else {}
        except Exception as e:
            error_msg = str(e)
            if "invalid" in error_msg.lower() or "not found" in error_msg.lower():
                return {"error": "Stock code invalid or L2 data not available. Requires Level 2 market data subscription."}
            raise

    def get_l2_transaction(self, stock_code: str):
        """获取 L2 逐笔成交。"""

        if settings.MOCK_MODE:
            return {}
        from xtquant import xtdata
        try:
            result = xtdata.get_l2_transaction([stock_code])
            return result.get(stock_code, {}) if result else {}
        except Exception as e:
            error_msg = str(e)
            if "invalid" in error_msg.lower() or "not found" in error_msg.lower():
                return {"error": "Stock code invalid or L2 data not available. Requires Level 2 market data subscription."}
            raise

    # --- Callbacks ---
    def on_stock_order(self, order):
        """订单状态更新回调。

        注意这里不直接做网络发送，而是先写入线程安全队列，
        再由 WebSocket 端去消费，避免回调线程和异步发送逻辑直接耦合。
        """

        event = {
            "type": "ORDER_UPDATE",
            "timestamp": time.time(),
            "data": {
                "order_id": order.order_id,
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

        event = {
            "type": "TRADE_REPORT",
            "timestamp": time.time(),
            "data": {
                "order_id": trade.order_id,
                "stock_code": trade.stock_code,
                "traded_price": trade.traded_price,
                "traded_volume": trade.traded_volume,
                "traded_time": trade.traded_time
            }
        }
        self.queue.put(event)

    def on_disconnected(self):
        """QMT 断连回调。"""

        print("QMT Disconnected")
        self.connected = False
        self.queue.put({"type": "ERROR", "data": {"message": "Disconnected"}})


# 全局单例实例，供整个 FastAPI 服务共享。
qmt_service = QMTService()
