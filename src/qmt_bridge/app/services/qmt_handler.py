import time
import queue
import threading
import asyncio
from typing import Optional, List, Dict
from ..core.config import settings
from ..schemas.models import OrderRequest, Position

# Import QMT SDK only if not in mock mode and on Windows
try:
    if not settings.MOCK_MODE:
        from xtquant.xttrader import XtQuantTrader, XtQuantTraderCallback
        from xtquant.xttype import StockAccount, XtOrder
        import xtquant.xtconstant as xtconstant
    else:
        raise ImportError("Mock Mode")
except ImportError:
    # MOCK Classes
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
    _instance = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(QMTService, cls).__new__(cls)
            cls._instance.initialized = False
        return cls._instance

    def __init__(self):
        if self.initialized:
            return
        
        self.account_id = settings.ACCOUNT_ID
        self.mini_qmt_path = settings.MINI_QMT_PATH
        self.session_id = int(time.time())
        self.queue = queue.Queue()
        self.connected = False
        
        self.trader = XtQuantTrader(self.mini_qmt_path, self.session_id)
        self.account = StockAccount(self.account_id)
        
        self.initialized = True
        
    def start(self):
        print(f"Starting QMT Service (Mock={settings.MOCK_MODE})...")
        self.trader.register_callback(self)
        self.trader.start()
        res = self.trader.connect()
        
        if res == 0:
            self.connected = True
            self.trader.subscribe(self.account)
            print("QMT Connected successfully")
        else:
            print(f"QMT Connection failed: {res}")
            
    def stop(self):
        self.trader.stop()
        self.connected = False

    def submit_order(self, order: OrderRequest) -> int:
        if not self.connected and not settings.MOCK_MODE:
            raise RuntimeError("QMT not connected")
            
        # Price Type 5: MARKET_PEER_PRICE_FIRST (Optimized for A-share)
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
            
        # Ensure positions is a list
        if not isinstance(positions, list):
             # If it's not a list, it might be a single object, wrap it in a list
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
        if settings.MOCK_MODE:
            # Return mock K-line data
            import random
            mock_bars = []
            base_price = 10.0
            for i in range(count if count > 0 else 10):
                base_price += random.uniform(-0.5, 0.5)
                mock_bars.append({
                    "time": 20230101000000 + i * 10000, # Mock timestamp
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
            download_start = start_time if start_time else "20200101"  # 缩短默认下载范围以加快速度
            download_end = end_time if end_time else ""  # 空字符串表示当前日期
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
        if not tick: return {}
        data = tick.get(stock_code)
        if not data: return {}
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
        if settings.MOCK_MODE: return []
        from xtquant import xtdata
        return xtdata.get_sector_list()
    
    def get_stock_list_in_sector(self, sector_name: str):
        if settings.MOCK_MODE: return []
        from xtquant import xtdata
        return xtdata.get_stock_list_in_sector(sector_name)

    def get_instrument_detail(self, stock_code: str):
        if settings.MOCK_MODE: return {}
        from xtquant import xtdata
        data = xtdata.get_instrument_detail(stock_code)
        return data if data else {}

    def cancel_order(self, order_id: str):
        if not self.connected and not settings.MOCK_MODE:
            raise RuntimeError("QMT not connected")
        return self.trader.cancel_order_stock(self.account, int(order_id))
    
    def query_orders(self, cancelable_only: bool = False):
        if not self.connected and not settings.MOCK_MODE: return []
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
        if not self.connected and not settings.MOCK_MODE: return []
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

    # --- Extended Features ---
    def get_credit_detail(self):
        """Query Credit (Margin) Account Detail"""
        if not self.connected and not settings.MOCK_MODE: return None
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
        """Query Credit Liabilities"""
        if not self.connected and not settings.MOCK_MODE: return None
        if settings.MOCK_MODE:
             return [] # Mock empty
        # QMT SDK 兼容性处理：不同版本 API 名称可能不同
        # 常见名称：query_credit_liability, query_stk_liability等
        if hasattr(self.trader, "query_credit_liability"):
            return self.trader.query_credit_liability(self.account)
        # 降级或返回空
        return []

    def get_stk_compacts(self):
        """Query Credit Compacts (Contracts)"""
        if not self.connected and not settings.MOCK_MODE: return None
        if settings.MOCK_MODE:
             return [] # Mock empty
        if hasattr(self.trader, "query_stk_compacts"):
             return self.trader.query_stk_compacts(self.account)
        return []

    def get_new_purchase_limit(self):
        """Query New Stock Purchase Limit"""
        if not self.connected and not settings.MOCK_MODE: return None
        if settings.MOCK_MODE:
            return {
                "max_buy_amount": 5000,
                "market_value": 100000.0
            }
        return self.trader.query_new_purchase_limit(self.account)
    
    def get_ipo_data(self):
        """Query IPO Data"""
        if not self.connected and not settings.MOCK_MODE: return None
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
        """Get Financial Data (Reports)"""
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
        """Get Trading Calendar"""
        if settings.MOCK_MODE:
            return ["20240101", "20240102", "20240103"]
        from xtquant import xtdata
        try:
            # 兼容处理：如果 start_time 和 end_time 为空，设置默认值
            if not start_time:
                start_time = "20200101"
            if not end_time:
                import datetime
                end_time = datetime.datetime.now().strftime("%Y%m%d")
                
            return xtdata.get_trading_calendar(market, start_time, end_time)
        except Exception as e:
            msg = str(e)
            # 某些旧版本 SDK 可能抛出 NotImplementedError 或类似错误
            # 这种情况下返回 Mock 数据或空列表，避免 500
            print(f"Warning: get_trading_calendar failed: {msg}")
            return []

    def get_divid_factors(self, stock_code: str):
        """Get Dividend/Split Factors"""
        if settings.MOCK_MODE:
             return {
                "20230601": {"dr": 0.5, "cash": 0.2}
            }
        from xtquant import xtdata
        return xtdata.get_divid_factors(stock_code)

    def subscribe_whole_quote(self, market_list: List[str]):
        """Subscribe to Full Market Tick (Whole Quote)"""
        if settings.MOCK_MODE: return
        from xtquant import xtdata
        xtdata.subscribe_whole_quote(market_list)

    def get_market_data_ex(self, field_list: List[str] = None, stock_list: List[str] = None, period: str = "1d", start_time: str = "", end_time: str = "", count: int = -1, dividend_type: str = "front", fill_data: bool = True):
         """Get Market Data Extended (Flexible Fields)"""
         if settings.MOCK_MODE: return {}
         from xtquant import xtdata
         
         # Default fields if not provided
         if not field_list:
             field_list = ["time", "open", "high", "low", "close", "volume", "amount"]
         
         # Ensure stock_list is provided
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
         
         # Transform data into a more JSON-friendly structure: {stock_code: [{field: value, ...}]}
         result = {}
         
         for stock in stock_list:
             stock_data = []
             # Check if we have time data and the stock exists in the index
             if "time" not in data or data["time"] is None:
                 result[stock] = []
                 continue
                 
             time_df = data["time"]
             # Check if stock is in the DataFrame index
             if stock not in time_df.index:
                 result[stock] = []
                 continue
             
             # Get columns (time points)
             columns = list(time_df.columns)
             
             # Construct list of dicts for each time point
             for col in columns:
                 bar = {}
                 for field in field_list:
                     if field in data and data[field] is not None:
                         field_df = data[field]
                         if stock in field_df.index:
                             val = field_df.loc[stock, col]
                             # Convert numpy/pandas types to native python types
                             if hasattr(val, 'item'):
                                 val = val.item()
                             bar[field] = val
                 if bar:  # Only add if we have data
                     stock_data.append(bar)
             
             result[stock] = stock_data
             
         return result

    def get_l2_quote(self, stock_code: str):
        """Get L2 Quote (if available) - Requires Level 2 data subscription"""
        if settings.MOCK_MODE: return {}
        from xtquant import xtdata
        try:
            # L2数据接口接受列表参数
            result = xtdata.get_l2_quote([stock_code])
            # 返回该股票的数据，如果有的话
            return result.get(stock_code, {}) if result else {}
        except Exception as e:
            error_msg = str(e)
            # L2数据需要特殊权限或订阅
            if "invalid" in error_msg.lower() or "not found" in error_msg.lower():
                return {"error": "Stock code invalid or L2 data not available. Requires Level 2 market data subscription."}
            raise
        
    def get_l2_order(self, stock_code: str):
        """Get L2 Order (if available) - Requires Level 2 data subscription"""
        if settings.MOCK_MODE: return {}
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
        """Get L2 Transaction (if available) - Requires Level 2 data subscription"""
        if settings.MOCK_MODE: return {}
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
        """Callback for order status updates"""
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
        """Callback for trade execution reports"""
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
        print("QMT Disconnected")
        self.connected = False
        self.queue.put({"type": "ERROR", "data": {"message": "Disconnected"}})

qmt_service = QMTService()
