import asyncio
import aiohttp
import json
import logging
from dataclasses import dataclass
from typing import Callable, Optional, List, Dict, Any, Union
from .app.schemas.models import OrderRequest, OrderResponse, Position, AssetResponse, CreditDetail, PurchaseLimit

logger = logging.getLogger(__name__)


class _ServerRetryableError(Exception):
    def __init__(self, status: int, payload: Any):
        super().__init__(f"Server error: {status}")
        self.status = status
        self.payload = payload

@dataclass
class QMTClientConfig:
    """
    QMT Client Configuration
    
    Args:
        host: QMT Service host address (default: "192.168.122.132")
        port: QMT Service port (default: 8001)
        timeout: Request timeout in seconds (default: 60)
        max_retries: Maximum number of retries for failed requests (default: 3)
        retry_delay: Delay between retries in seconds (default: 1.0)
    """
    host: str = "192.168.122.132"
    port: int = 8001
    timeout: int = 60  # 请求超时（秒）
    max_retries: int = 3  # 最大重试次数
    retry_delay: float = 1.0  # 重试延迟（秒）

class QMTClient:
    """
    QMT Bridge Client SDK
    
    Provides async methods to interact with QMT Bridge Service for trading and market data.
    Includes automatic retry logic and timeout handling for robust production use.
    """
    def __init__(self, config: QMTClientConfig):
        self.base_url = f"http://{config.host}:{config.port}/api/v1"
        self.ws_url = f"ws://{config.host}:{config.port}/api/v1/ws/events"
        self.running = False
        self.on_order_update: Optional[Callable[[Dict], Any]] = None
        self.on_trade_report: Optional[Callable[[Dict], Any]] = None
        
        # 超时和重试配置
        self.timeout = aiohttp.ClientTimeout(total=config.timeout)
        self.max_retries = config.max_retries
        self.retry_delay = config.retry_delay

    def _to_url(self, path_or_url: str) -> str:
        if path_or_url.startswith("http://") or path_or_url.startswith("https://"):
            return path_or_url
        if not path_or_url.startswith("/"):
            path_or_url = "/" + path_or_url
        return f"{self.base_url}{path_or_url}"

    async def _request_json_with_retry(self, method: str, path_or_url: str, **kwargs) -> tuple[int, Any]:
        """带重试的HTTP请求，返回已解析的payload，避免返回已关闭的response对象。"""
        url = self._to_url(path_or_url)
        last_error: Optional[BaseException] = None

        for attempt in range(self.max_retries):
            try:
                async with aiohttp.ClientSession(timeout=self.timeout) as session:
                    async with session.request(method, url, **kwargs) as resp:
                        text = await resp.text()
                        try:
                            payload: Any = json.loads(text) if text else None
                        except json.JSONDecodeError:
                            payload = text

                        # Retry only on 5xx
                        if resp.status >= 500:
                            raise _ServerRetryableError(resp.status, payload)

                        return resp.status, payload

            except (_ServerRetryableError, aiohttp.ClientError, asyncio.TimeoutError) as e:
                last_error = e
                if attempt < self.max_retries - 1:
                    await asyncio.sleep(self.retry_delay * (attempt + 1))
                    continue
                raise

        raise last_error or RuntimeError("Request failed after retries")

    async def get_assets(self) -> AssetResponse:
        """
        Get current account assets (cash, market value, etc.)
        
        Returns:
            AssetResponse: Asset information
        """
        status, data = await self._request_json_with_retry("GET", "/assets")
        if status != 200:
            raise RuntimeError(f"get_assets failed: {data}")
        return AssetResponse(**data)

    async def get_positions(self) -> List[Position]:
        """
        Get current account positions
        
        Returns:
            List[Position]: List of current positions
        """
        status, data = await self._request_json_with_retry("GET", "/positions")
        if status != 200:
            raise RuntimeError(f"get_positions failed: {data}")
        return [Position(**p) for p in (data or {}).get("positions", [])]
    
    async def submit_order(self, order: OrderRequest) -> OrderResponse:
        """
        Submit a trading order
        
        Args:
            order (OrderRequest): Order details
            
        Returns:
            OrderResponse: Order submission result (includes order_id)
            
        Raises:
            RuntimeError: If order submission fails
        """
        status, data = await self._request_json_with_retry("POST", "/orders", json=order.model_dump())
        if status != 200:
            raise RuntimeError(f"Order submission failed: {data}")
        return OrderResponse(**data)

    async def cancel_order(self, order_id: str) -> Dict:
        """
        Cancel a specific order
        
        Args:
            order_id: ID of the order to cancel
            
        Returns:
            Dict: Cancellation result
            
        Note:
            Updated to use DELETE method per RESTful standards (v2.0.1)
        """
        status, data = await self._request_json_with_retry("DELETE", f"/orders/{order_id}")
        if status != 200:
            raise RuntimeError(f"cancel_order failed: {data}")
        return data

    async def get_orders(self, cancelable_only: bool = False) -> Dict:
        """
        Query orders
        
        Args:
            cancelable_only: If True, only return active/cancelable orders
            
        Returns:
            Dict: List of orders
        """
        params = {"cancelable_only": str(cancelable_only).lower()}
        status, data = await self._request_json_with_retry("GET", "/orders", params=params)
        if status != 200:
            raise RuntimeError(f"get_orders failed: {data}")
        return data

    async def get_trades(self) -> Dict:
        """
        Query trade execution reports
        
        Returns:
            Dict: List of trades
        """
        status, data = await self._request_json_with_retry("GET", "/trades")
        if status != 200:
            raise RuntimeError(f"get_trades failed: {data}")
        return data

    async def get_kline(self, code: str, period: str = "1d", count: int = 100, 
                       start_time: Optional[str] = None, end_time: Optional[str] = None, 
                       dividend_type: str = "front") -> Dict:
        """
        Get historical K-line data
        
        Args:
            code: Stock code (e.g., "600000.SH")
            period: Bar period ("1d", "1m", "5m", etc.)
            count: Number of bars to retrieve
            start_time: Start time (YYYYMMDD or YYYYMMDDHHMMSS)
            end_time: End time
            dividend_type: Dividend adjustment ("front", "back", "none")
            
        Returns:
            Dict: K-line data
        """
        params = {
            "stock_code": code,
            "period": period,
            "count": count,
            "dividend_type": dividend_type,
        }
        if start_time:
            params["start_time"] = start_time
        if end_time:
            params["end_time"] = end_time
        status, data = await self._request_json_with_retry("GET", "/market_data", params=params)
        if status != 200:
            raise RuntimeError(f"get_kline failed: {data}")
        return data

    async def get_tick(self, code: str) -> Dict:
        """
        Get latest tick data
        
        Args:
            code: Stock code
            
        Returns:
            Dict: Tick data
        """
        params = {"stock_code": code}
        status, data = await self._request_json_with_retry("GET", "/tick", params=params)
        if status != 200:
            raise RuntimeError(f"get_tick failed: {data}")
        return data

    async def get_market_data_batch(self, stock_list: list, field_list: list = None, 
                                  period: str = "1d", start_time: str = "", end_time: str = "", 
                                  count: int = -1, dividend_type: str = "front", 
                                  fill_data: bool = True) -> Dict:
        """
        Get batch market data for multiple stocks
        
        Args:
            stock_list: List of stock codes
            field_list: List of fields to retrieve (e.g., ["open", "close"])
            period: Bar period
            start_time: Start time
            end_time: End time
            count: Number of records
            dividend_type: Dividend adjustment
            fill_data: Whether to fill missing data
            
        Returns:
            Dict: Batch market data
        """
        payload = {
            "stock_list": stock_list,
            "field_list": field_list,
            "period": period,
            "start_time": start_time,
            "end_time": end_time,
            "count": count,
            "dividend_type": dividend_type,
            "fill_data": fill_data
        }
        status, data = await self._request_json_with_retry("POST", "/market_data/batch", json=payload)
        if status != 200:
            raise RuntimeError(f"get_market_data_batch failed: {data}")
        return data

    async def get_sectors(self) -> Dict:
        """
        Get list of all sectors
        
        Returns:
            Dict: List of sectors
        """
        status, data = await self._request_json_with_retry("GET", "/sectors")
        if status != 200:
            raise RuntimeError(f"get_sectors failed: {data}")
        return data

    async def get_sector_stocks(self, sector_name: str) -> Dict:
        """
        Get list of stocks in a specific sector
        
        Args:
            sector_name: Name of the sector
            
        Returns:
            Dict: List of stock codes in the sector
        """
        params = {"sector_name": sector_name}
        status, data = await self._request_json_with_retry("GET", "/sector_stocks", params=params)
        if status != 200:
            raise RuntimeError(f"get_sector_stocks failed: {data}")
        return data

    async def get_instrument_info(self, stock_code: str) -> Dict:
        """
        Get instrument detail information
        
        Args:
            stock_code: Stock code
            
        Returns:
            Dict: Instrument details
        """
        params = {"stock_code": stock_code}
        status, data = await self._request_json_with_retry("GET", "/instrument", params=params)
        if status != 200:
            raise RuntimeError(f"get_instrument_info failed: {data}")
        return data

    async def get_credit_detail(self) -> Dict:
        """
        Get margin/credit account detail
        
        Returns:
            Dict: Credit account details
        """
        status, data = await self._request_json_with_retry("GET", "/credit_detail")
        if status != 200:
            raise RuntimeError(f"get_credit_detail failed: {data}")
        return data

    async def get_credit_liability(self) -> Dict:
        """
        Get credit liabilities
        
        Returns:
            Dict: List of liabilities
        """
        status, data = await self._request_json_with_retry("GET", "/credit/liability")
        if status != 200:
            raise RuntimeError(f"get_credit_liability failed: {data}")
        return data

    async def get_credit_compacts(self) -> Dict:
        """
        Get credit compacts
        
        Returns:
            Dict: List of compacts
        """
        status, data = await self._request_json_with_retry("GET", "/credit/compacts")
        if status != 200:
            raise RuntimeError(f"get_credit_compacts failed: {data}")
        return data
    
    async def get_new_purchase_limit(self) -> Dict:
        """
        Get new stock purchase limits
        
        Returns:
            Dict: Purchase limits
        """
        status, data = await self._request_json_with_retry("GET", "/purchase_limit")
        if status != 200:
            raise RuntimeError(f"get_new_purchase_limit failed: {data}")
        return data
    
    async def get_ipo_data(self) -> Dict:
        """
        Get IPO data
        
        Returns:
            Dict: IPO data
        """
        status, data = await self._request_json_with_retry("GET", "/ipo_data")
        if status != 200:
            raise RuntimeError(f"get_ipo_data failed: {data}")
        return data

    async def get_financial_data(self, stock_code: str) -> Dict:
        """
        Get financial reports for a stock
        
        Args:
            stock_code: Stock code
            
        Returns:
            Dict: Financial data
        """
        params = {"stock_code": stock_code}
        status, data = await self._request_json_with_retry("GET", "/financial", params=params)
        if status != 200:
            raise RuntimeError(f"get_financial_data failed: {data}")
        return data
    
    async def get_trading_calendar(self, market: str, start_time: str = "", end_time: str = "") -> Dict:
        """
        Get trading calendar
        
        Args:
            market: Market code (e.g., "SH", "SZ")
            start_time: Start date
            end_time: End date
            
        Returns:
            Dict: Trading calendar dates
        """
        params = {"market": market, "start_time": start_time, "end_time": end_time}
        status, data = await self._request_json_with_retry("GET", "/calendar", params=params)
        if status != 200:
            raise RuntimeError(f"get_trading_calendar failed: {data}")
        return data
    
    async def get_dividends(self, stock_code: str) -> Dict:
        """
        Get dividend factors
        
        Args:
            stock_code: Stock code
            
        Returns:
            Dict: Dividend data
        """
        params = {"stock_code": stock_code}
        status, data = await self._request_json_with_retry("GET", "/dividends", params=params)
        if status != 200:
            raise RuntimeError(f"get_dividends failed: {data}")
        return data

    async def subscribe_whole_quote(self, market_list: list) -> Dict:
        """
        Subscribe to full market tick (whole quote)
        
        Args:
            market_list: List of markets to subscribe
            
        Returns:
            Dict: Subscription status
        """
        status, data = await self._request_json_with_retry(
            "POST",
            "/subscribe/whole_quote",
            json={"market_list": market_list},
        )
        if status != 200:
            raise RuntimeError(f"subscribe_whole_quote failed: {data}")
        return data

    async def get_l2_quote(self, stock_code: str) -> Dict:
        """
        Get Level 2 Quote
        
        Args:
            stock_code: Stock code
            
        Returns:
            Dict: L2 Quote data
        """
        params = {"stock_code": stock_code}
        status, data = await self._request_json_with_retry("GET", "/l2/quote", params=params)
        if status != 200:
            raise RuntimeError(f"get_l2_quote failed: {data}")
        return data

    async def get_l2_order(self, stock_code: str) -> Dict:
        """
        Get Level 2 Order Queue
        
        Args:
            stock_code: Stock code
            
        Returns:
            Dict: L2 Order data
        """
        params = {"stock_code": stock_code}
        status, data = await self._request_json_with_retry("GET", "/l2/order", params=params)
        if status != 200:
            raise RuntimeError(f"get_l2_order failed: {data}")
        return data

    async def get_l2_transaction(self, stock_code: str) -> Dict:
        """
        Get Level 2 Transaction (Tick-by-tick)
        
        Args:
            stock_code: Stock code
            
        Returns:
            Dict: L2 Transaction data
        """
        params = {"stock_code": stock_code}
        status, data = await self._request_json_with_retry("GET", "/l2/transaction", params=params)
        if status != 200:
            raise RuntimeError(f"get_l2_transaction failed: {data}")
        return data

    async def download_history_data(self, stock_code: str, period: str = "1d", start_time: str = "", end_time: str = "") -> Dict:
        """
        Trigger download of historical data
        
        Args:
            stock_code: Stock code
            period: Bar period
            start_time: Start time
            end_time: End time
            
        Returns:
            Dict: Download status
        """
        params = {"stock_code": stock_code, "period": period, "start_time": start_time, "end_time": end_time}
        status, data = await self._request_json_with_retry("POST", "/data/download", params=params)
        if status != 200:
            raise RuntimeError(f"download_history_data failed: {data}")
        return data

    async def buy(self, code: str, volume: int, price: float = 0, strategy_id: str = "default") -> OrderResponse:
        """
        Place a buy order (helper method)
        
        Args:
            code: Stock code
            volume: Quantity to buy
            price: Limit price (0 for market price usually, depending on implementation)
            strategy_id: Strategy identifier
            
        Returns:
            OrderResponse: Order result
        """
        payload = {
            "stock_code": code,
            "volume": volume,
            "price": price,
            "strategy_id": strategy_id,
            "direction": 23, # Buy
            "order_remark": f"buy-{code}"
        }
        status, data = await self._request_json_with_retry("POST", "/orders", json=payload)
        if status != 200:
            raise RuntimeError(f"Buy order failed: {data}")
        return OrderResponse(**data)

    async def sell(self, code: str, volume: int, price: float = 0, strategy_id: str = "default") -> OrderResponse:
        """
        Place a sell order (helper method)
        
        Args:
            code: Stock code
            volume: Quantity to sell
            price: Limit price
            strategy_id: Strategy identifier
            
        Returns:
            OrderResponse: Order result
        """
        payload = {
            "stock_code": code,
            "volume": volume,
            "price": price,
            "strategy_id": strategy_id,
            "direction": 24, # Sell
            "order_remark": f"sell-{code}"
        }
        status, data = await self._request_json_with_retry("POST", "/orders", json=payload)
        if status != 200:
            raise RuntimeError(f"Sell order failed: {data}")
        return OrderResponse(**data)

    async def listen_events(self):
        """
        Start listening to WebSocket events (Orders, Trades)
        
        This method is blocking and should be run in a separate task.
        Assign callbacks to `on_order_update` and `on_trade_report` to handle events.
        """
        self.running = True
        logger.info("Connecting to WebSocket: %s", self.ws_url)

        # WebSocket is long-lived: don't set total timeout.
        ws_timeout = aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=None)
        
        while self.running:
            try:
                async with aiohttp.ClientSession(timeout=ws_timeout) as session:
                    async with session.ws_connect(self.ws_url) as ws:
                        logger.info("WebSocket Connected")
                        async for msg in ws:
                            if msg.type == aiohttp.WSMsgType.TEXT:
                                data = json.loads(msg.data)
                                await self._handle_event(data)
                            elif msg.type == aiohttp.WSMsgType.ERROR:
                                break
            except Exception as e:
                logger.warning("WebSocket connection failed: %s", e)
                await asyncio.sleep(max(1.0, self.retry_delay))

    async def _handle_event(self, event):
        event_type = event.get("type")
        data = event.get("data")
        
        if event_type == "ORDER_UPDATE" and self.on_order_update:
            await self.on_order_update(data)
        elif event_type == "TRADE_REPORT" and self.on_trade_report:
            await self.on_trade_report(data)
        else:
            # print(f"Received Event: {event}")
            pass

    def stop(self):
        """Stop the event listener"""
        self.running = False
