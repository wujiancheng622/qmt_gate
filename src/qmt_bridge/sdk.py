"""QMT Bridge Python SDK。

这是给外部业务项目使用的客户端封装层，核心目标是让调用方不必自己处理：

- URL 拼接
- aiohttp 请求细节
- 超时控制
- 重试逻辑
- WebSocket 事件监听

换句话说，服务端负责“暴露能力”，SDK 负责“让能力好用”。
"""

import asyncio
import aiohttp
import json
import logging
from dataclasses import dataclass
from typing import Callable, Optional, List, Dict, Any, Union
from .app.schemas.models import OrderRequest, OrderResponse, Position, AssetResponse, CreditDetail, PurchaseLimit

logger = logging.getLogger(__name__)


class _ServerRetryableError(Exception):
    """内部异常：表示服务端返回了适合重试的 5xx 错误。"""

    def __init__(self, status: int, payload: Any):
        super().__init__(f"Server error: {status}")
        self.status = status
        self.payload = payload


@dataclass
class QMTClientConfig:
    """QMT 客户端配置。

    调用方通常只需要关心：

    - `host` / `port`: 服务地址
    - `timeout`: 单次 HTTP 请求总超时
    - `max_retries`: 出错后的最大重试次数
    - `retry_delay`: 每轮重试的基础等待时间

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
    """QMT Bridge 异步客户端。

    从职责上看，这个类做的是“把 HTTP / WebSocket API 再包装回 Python 方法”。
    它不是直接连 QMT，而是连已经部署好的 QMT Bridge 服务。
    """

    def __init__(self, config: QMTClientConfig):
        # base_url 统一指向 REST API 前缀，后续所有业务方法都在此基础上拼接路径。
        self.base_url = f"http://{config.host}:{config.port}/api/v1"
        # ws_url 对应订单/成交事件的实时推送通道。
        self.ws_url = f"ws://{config.host}:{config.port}/api/v1/ws/events"
        self.running = False
        self.on_order_update: Optional[Callable[[Dict], Any]] = None
        self.on_trade_report: Optional[Callable[[Dict], Any]] = None

        # 把配置对象转换为 aiohttp 可直接使用的超时与重试参数。
        self.timeout = aiohttp.ClientTimeout(total=config.timeout)
        self.max_retries = config.max_retries
        self.retry_delay = config.retry_delay

    def _to_url(self, path_or_url: str) -> str:
        """把相对路径转换成完整 URL。"""

        if path_or_url.startswith("http://") or path_or_url.startswith("https://"):
            return path_or_url
        if not path_or_url.startswith("/"):
            path_or_url = "/" + path_or_url
        return f"{self.base_url}{path_or_url}"

    async def _request_json_with_retry(self, method: str, path_or_url: str, **kwargs) -> tuple[int, Any]:
        """执行带重试的 HTTP 请求。

        设计要点：

        1. 每次请求结束后，直接把响应体解析成 Python 对象返回
        2. 不把 `aiohttp` 的 response 对象泄漏到外层，避免 session 关闭后无法使用
        3. 仅对 5xx / 网络错误 / 超时做重试
        """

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

                        # 只对服务端 5xx 进行自动重试。
                        # 4xx 通常意味着参数或业务错误，重试没有意义。
                        if resp.status >= 500:
                            raise _ServerRetryableError(resp.status, payload)

                        return resp.status, payload

            except (_ServerRetryableError, aiohttp.ClientError, asyncio.TimeoutError) as e:
                last_error = e
                if attempt < self.max_retries - 1:
                    # 简单线性退避：第 1 次失败等 retry_delay，
                    # 第 2 次失败等 2 * retry_delay，以此类推。
                    await asyncio.sleep(self.retry_delay * (attempt + 1))
                    continue
                raise

        raise last_error or RuntimeError("Request failed after retries")

    async def get_assets(self) -> AssetResponse:
        """获取账户资产。"""

        status, data = await self._request_json_with_retry("GET", "/assets")
        if status != 200:
            raise RuntimeError(f"get_assets failed: {data}")
        return AssetResponse(**data)

    async def get_positions(self) -> List[Position]:
        """获取持仓列表。"""

        status, data = await self._request_json_with_retry("GET", "/positions")
        if status != 200:
            raise RuntimeError(f"get_positions failed: {data}")
        return [Position(**p) for p in (data or {}).get("positions", [])]

    async def submit_order(self, order: OrderRequest) -> OrderResponse:
        """提交订单。"""

        status, data = await self._request_json_with_retry("POST", "/orders", json=order.model_dump())
        if status != 200:
            raise RuntimeError(f"Order submission failed: {data}")
        return OrderResponse(**data)

    async def cancel_order(self, order_id: str) -> Dict:
        """撤销指定订单。"""

        status, data = await self._request_json_with_retry("DELETE", f"/orders/{order_id}")
        if status != 200:
            raise RuntimeError(f"cancel_order failed: {data}")
        return data

    async def get_orders(self, cancelable_only: bool = False) -> Dict:
        """查询委托列表。"""

        params = {"cancelable_only": str(cancelable_only).lower()}
        status, data = await self._request_json_with_retry("GET", "/orders", params=params)
        if status != 200:
            raise RuntimeError(f"get_orders failed: {data}")
        return data

    async def get_trades(self) -> Dict:
        """查询成交列表。"""

        status, data = await self._request_json_with_retry("GET", "/trades")
        if status != 200:
            raise RuntimeError(f"get_trades failed: {data}")
        return data

    async def get_kline(
        self,
        code: str,
        period: str = "1d",
        count: int = 100,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        dividend_type: str = "front",
    ) -> Dict:
        """获取历史 K 线数据。"""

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
        """获取最新 Tick 数据。"""

        params = {"stock_code": code}
        status, data = await self._request_json_with_retry("GET", "/tick", params=params)
        if status != 200:
            raise RuntimeError(f"get_tick failed: {data}")
        return data

    async def get_market_data_batch(
        self,
        stock_list: list,
        field_list: list = None,
        period: str = "1d",
        start_time: str = "",
        end_time: str = "",
        count: int = -1,
        dividend_type: str = "front",
        fill_data: bool = True,
    ) -> Dict:
        """批量获取行情数据。"""

        payload = {
            "stock_list": stock_list,
            "field_list": field_list,
            "period": period,
            "start_time": start_time,
            "end_time": end_time,
            "count": count,
            "dividend_type": dividend_type,
            "fill_data": fill_data,
        }
        status, data = await self._request_json_with_retry("POST", "/market_data/batch", json=payload)
        if status != 200:
            raise RuntimeError(f"get_market_data_batch failed: {data}")
        return data

    async def get_sectors(self) -> Dict:
        """获取板块列表。"""

        status, data = await self._request_json_with_retry("GET", "/sectors")
        if status != 200:
            raise RuntimeError(f"get_sectors failed: {data}")
        return data

    async def get_sector_stocks(self, sector_name: str) -> Dict:
        """获取指定板块的成分股。"""

        params = {"sector_name": sector_name}
        status, data = await self._request_json_with_retry("GET", "/sector_stocks", params=params)
        if status != 200:
            raise RuntimeError(f"get_sector_stocks failed: {data}")
        return data

    async def get_instrument_info(self, stock_code: str) -> Dict:
        """获取证券合约详情。"""

        params = {"stock_code": stock_code}
        status, data = await self._request_json_with_retry("GET", "/instrument", params=params)
        if status != 200:
            raise RuntimeError(f"get_instrument_info failed: {data}")
        return data

    async def get_credit_detail(self) -> Dict:
        """获取融资融券账户详情。"""

        status, data = await self._request_json_with_retry("GET", "/credit_detail")
        if status != 200:
            raise RuntimeError(f"get_credit_detail failed: {data}")
        return data

    async def get_credit_liability(self) -> Dict:
        """获取融资负债信息。"""

        status, data = await self._request_json_with_retry("GET", "/credit/liability")
        if status != 200:
            raise RuntimeError(f"get_credit_liability failed: {data}")
        return data

    async def get_credit_compacts(self) -> Dict:
        """获取融资融券合约信息。"""

        status, data = await self._request_json_with_retry("GET", "/credit/compacts")
        if status != 200:
            raise RuntimeError(f"get_credit_compacts failed: {data}")
        return data

    async def get_new_purchase_limit(self) -> Dict:
        """获取新股申购额度。"""

        status, data = await self._request_json_with_retry("GET", "/purchase_limit")
        if status != 200:
            raise RuntimeError(f"get_new_purchase_limit failed: {data}")
        return data

    async def get_ipo_data(self) -> Dict:
        """获取 IPO 数据。"""

        status, data = await self._request_json_with_retry("GET", "/ipo_data")
        if status != 200:
            raise RuntimeError(f"get_ipo_data failed: {data}")
        return data

    async def get_financial_data(self, stock_code: str) -> Dict:
        """获取单只证券的财务数据。"""

        params = {"stock_code": stock_code}
        status, data = await self._request_json_with_retry("GET", "/financial", params=params)
        if status != 200:
            raise RuntimeError(f"get_financial_data failed: {data}")
        return data

    async def get_trading_calendar(self, market: str, start_time: str = "", end_time: str = "") -> Dict:
        """获取交易日历。"""

        params = {"market": market, "start_time": start_time, "end_time": end_time}
        status, data = await self._request_json_with_retry("GET", "/calendar", params=params)
        if status != 200:
            raise RuntimeError(f"get_trading_calendar failed: {data}")
        return data

    async def get_dividends(self, stock_code: str) -> Dict:
        """获取分红送转因子。"""

        params = {"stock_code": stock_code}
        status, data = await self._request_json_with_retry("GET", "/dividends", params=params)
        if status != 200:
            raise RuntimeError(f"get_dividends failed: {data}")
        return data

    async def subscribe_whole_quote(self, market_list: list) -> Dict:
        """订阅全市场行情。"""

        status, data = await self._request_json_with_retry(
            "POST",
            "/subscribe/whole_quote",
            json={"market_list": market_list},
        )
        if status != 200:
            raise RuntimeError(f"subscribe_whole_quote failed: {data}")
        return data

    async def get_l2_quote(self, stock_code: str) -> Dict:
        """获取 L2 行情。"""

        params = {"stock_code": stock_code}
        status, data = await self._request_json_with_retry("GET", "/l2/quote", params=params)
        if status != 200:
            raise RuntimeError(f"get_l2_quote failed: {data}")
        return data

    async def get_l2_order(self, stock_code: str) -> Dict:
        """获取 L2 委托队列。"""

        params = {"stock_code": stock_code}
        status, data = await self._request_json_with_retry("GET", "/l2/order", params=params)
        if status != 200:
            raise RuntimeError(f"get_l2_order failed: {data}")
        return data

    async def get_l2_transaction(self, stock_code: str) -> Dict:
        """获取 L2 逐笔成交。"""

        params = {"stock_code": stock_code}
        status, data = await self._request_json_with_retry("GET", "/l2/transaction", params=params)
        if status != 200:
            raise RuntimeError(f"get_l2_transaction failed: {data}")
        return data

    async def download_history_data(self, stock_code: str, period: str = "1d", start_time: str = "", end_time: str = "") -> Dict:
        """显式触发历史数据下载。"""

        params = {"stock_code": stock_code, "period": period, "start_time": start_time, "end_time": end_time}
        status, data = await self._request_json_with_retry("POST", "/data/download", params=params)
        if status != 200:
            raise RuntimeError(f"download_history_data failed: {data}")
        return data

    async def buy(self, code: str, volume: int, price: float = 0, strategy_id: str = "default") -> OrderResponse:
        """买入助手方法。

        这是对 `submit_order()` 的语法糖，适合业务侧快速调用。
        """

        payload = {
            "stock_code": code,
            "volume": volume,
            "price": price,
            "strategy_id": strategy_id,
            "direction": 23,
            "order_remark": f"buy-{code}",
        }
        status, data = await self._request_json_with_retry("POST", "/orders", json=payload)
        if status != 200:
            raise RuntimeError(f"Buy order failed: {data}")
        return OrderResponse(**data)

    async def sell(self, code: str, volume: int, price: float = 0, strategy_id: str = "default") -> OrderResponse:
        """卖出助手方法。"""

        payload = {
            "stock_code": code,
            "volume": volume,
            "price": price,
            "strategy_id": strategy_id,
            "direction": 24,
            "order_remark": f"sell-{code}",
        }
        status, data = await self._request_json_with_retry("POST", "/orders", json=payload)
        if status != 200:
            raise RuntimeError(f"Sell order failed: {data}")
        return OrderResponse(**data)

    async def listen_events(self):
        """监听 WebSocket 事件流。

        这是一个长连接方法，通常要放在单独任务中运行。
        一旦收到事件，会转交给用户注册的回调函数处理。
        """

        self.running = True
        logger.info("Connecting to WebSocket: %s", self.ws_url)

        # WebSocket 是长连接，不适合设置总超时，否则长时间无消息时会被误杀。
        ws_timeout = aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=None)

        while self.running:
            try:
                async with aiohttp.ClientSession(timeout=ws_timeout) as session:
                    async with session.ws_connect(self.ws_url, heartbeat=30) as ws:
                        logger.info("WebSocket Connected")
                        async for msg in ws:
                            if msg.type == aiohttp.WSMsgType.TEXT:
                                data = json.loads(msg.data)
                                await self._handle_event(data)
                            elif msg.type == aiohttp.WSMsgType.ERROR:
                                logger.warning("WebSocket error message received")
                                break
                    logger.info("WebSocket connection closed")
            except Exception as e:
                # 长连接失败后不要立即狂重连，给服务端和网络一个短暂恢复窗口。
                logger.warning("WebSocket connection failed: %s", e)
                await asyncio.sleep(max(1.0, self.retry_delay))

    async def _handle_event(self, event):
        """把事件按类型路由到用户注册的回调。"""

        event_type = event.get("type")
        data = event.get("data")

        if event_type == "ORDER_UPDATE" and self.on_order_update:
            result = self.on_order_update(data)
            if asyncio.iscoroutine(result):
                await result
        elif event_type == "TRADE_REPORT" and self.on_trade_report:
            result = self.on_trade_report(data)
            if asyncio.iscoroutine(result):
                await result
        else:
            # 其他事件类型暂时忽略，例如 ERROR 或未来扩展事件。
            pass

    def stop(self):
        """停止事件监听循环。"""

        self.running = False
