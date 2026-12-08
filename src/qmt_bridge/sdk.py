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
import re
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

import aiohttp

from .app.schemas.models import AssetResponse, OrderRequest, OrderResponse, Position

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
        host: QMT Service host address (default: "127.0.0.1")
        port: QMT Service port (default: 8001)
        timeout: Request timeout in seconds (default: 60)
        max_retries: Maximum number of retries for failed requests (default: 3)
        retry_delay: Delay between retries in seconds (default: 1.0)
    """
    host: str = "127.0.0.1"
    port: int = 8001
    timeout: int = 60  # 请求超时（秒）
    max_retries: int = 3  # 最大重试次数
    retry_delay: float = 1.0  # 重试延迟（秒）
    # Shared-account strategies: with both set, the event stream is this strategy's own (/strategy-accounts/{id}/ws).
    strategy_id: str = ""
    strategy_token: str = ""


class OrderNotSubmittedError(RuntimeError):
    """A durable coordinator refusal; never constructed from a generic 4xx."""

    def __init__(self, request_id: str, intent_id: str, reason: str):
        super().__init__(reason)
        self.request_id, self.intent_id = request_id, intent_id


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
        self._ws_headers = None
        if config.strategy_id and config.strategy_token:
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", config.strategy_id):
                raise ValueError("invalid strategy id")
            self.ws_url = f"ws://{config.host}:{config.port}/api/v1/strategy-accounts/{config.strategy_id}/ws"
            self._ws_headers = {"x-strategy-token": config.strategy_token}
        self.running = False

        # 事件回调。同步函数和 async 函数都支持，不设置就是不关心该类事件。
        #
        # 每个回调收到的是事件的 `data` 部分；只有 `on_event` 收到完整事件
        # （含 `type` 和 `timestamp`），因为它是兜底通道，需要知道类型。
        self.on_order_update: Optional[Callable[[Dict], Any]] = None   # 委托状态变化
        self.on_trade_report: Optional[Callable[[Dict], Any]] = None   # 成交回报
        self.on_order_error: Optional[Callable[[Dict], Any]] = None    # 柜台拒单
        self.on_cancel_error: Optional[Callable[[Dict], Any]] = None   # 撤单被拒
        self.on_error: Optional[Callable[[Dict], Any]] = None          # 服务级异常
        # 兜底：接收所有没被上面任何一个回调消费掉的事件。设了它，服务端将来新增
        # 事件类型也不会在客户端无声消失。
        self.on_event: Optional[Callable[[Dict], Any]] = None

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

    async def _request_json_with_retry(self, method: str, path_or_url: str, *, request_allowed: Optional[Callable[[], bool]] = None, **kwargs) -> tuple[int, Any]:
        """执行带重试的 HTTP 请求。

        设计要点：

        1. 每次请求结束后，直接把响应体解析成 Python 对象返回
        2. 不把 `aiohttp` 的 response 对象泄漏到外层，避免 session 关闭后无法使用
        3. 仅对 5xx / 网络错误 / 超时做重试
        """

        url = self._to_url(path_or_url)
        last_error: Optional[BaseException] = None

        is_order_post = (
            method.upper() == "POST"
            and path_or_url.split("?", 1)[0].rstrip("/").endswith(("/orders", "/cancel"))
        )
        attempts = 1 if is_order_post else self.max_retries

        for attempt in range(attempts):
            if request_allowed is not None and not request_allowed():
                raise RuntimeError("Request deferred during maintenance")
            try:
                async with aiohttp.ClientSession(timeout=self.timeout) as session:
                    async with session.request(method, url, **kwargs) as resp:
                        text = await resp.text()
                        try:
                            payload: Any = json.loads(text) if text else None
                        except json.JSONDecodeError:
                            payload = text

                        # 只对服务端 5xx 进行自动重试。
                        # 4xx 通常意味着参数或业务错误，重试没有意义；
                        # 501 是后端不具备该能力，同样不重试。
                        if resp.status >= 500 and resp.status != 501:
                            raise _ServerRetryableError(resp.status, payload)

                        return resp.status, payload

            except (_ServerRetryableError, aiohttp.ClientError, asyncio.TimeoutError) as e:
                last_error = e
                if attempt < attempts - 1:
                    # 简单线性退避：第 1 次失败等 retry_delay，
                    # 第 2 次失败等 2 * retry_delay，以此类推。
                    await asyncio.sleep(self.retry_delay * (attempt + 1))
                    continue
                raise

        raise last_error or RuntimeError("Request failed after retries")

    async def get_health(self, *, request_allowed: Optional[Callable[[], bool]] = None) -> Dict:
        """获取 QMT Bridge 健康状态。

        `/health` 位于根路径而不是 `/api/v1` 前缀下，
        因此需要构造独立于 base_url 的完整 URL。

        request_allowed is optional and checked before each retry attempt.
        """

        # base_url = "http://host:port/api/v1"，去掉 "/api/v1" 得到根地址
        root = self.base_url.rsplit("/api/v1", 1)[0]
        status, data = await self._request_json_with_retry("GET", f"{root}/health", request_allowed=request_allowed)
        if status != 200:
            raise RuntimeError(f"get_health failed: {data}")
        return data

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
        if not isinstance(data, dict) or not isinstance(data.get("positions"), list):
            raise RuntimeError("get_positions failed: malformed positions response")
        return [Position(**p) for p in data["positions"]]

    async def submit_order(self, order: OrderRequest) -> OrderResponse:
        """提交订单。"""

        status, data = await self._request_json_with_retry("POST", "/orders", json=order.model_dump(mode="json"))
        if status != 200:
            raise RuntimeError(f"Order submission failed: {data}")
        return OrderResponse(**data)

    async def cancel_order(self, order_id: str) -> Dict:
        """撤销指定订单，返回**回查确认过**的结果。

        `order_id` 原样传，不要转 int —— 港股通的合同编号形如 'xt1090521403'。

        返回里的 `status` 是根据委托真实状态判定的，不是撤单指令的受理结果：

            cancelled       已撤/部撤，撤掉了（绝大多数情况）
            pending_cancel  柜台还在处理，稍后再查
            not_cancelled   委托已成交或废单，**没撤掉**
            unknown         回查失败，只能看 result_code

        撤不掉时服务端分两种回，这里都抛 RuntimeError，但 detail 不一样：
        404 是真查无此单；**409 是委托还在**，其中 `detail.still_working` 为真
        表示它仍挂在盘上（收盘集合竞价 14:57-15:00 内撤单一律被拒就是这种），
        这时**绝不能**当成"单没了"去重发。
        另外注意：撤一个不存在的编号，底层要 3 秒多才返回。
        """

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

    @staticmethod
    def _strategy_path(strategy_id: str, token: str) -> tuple[str, dict]:
        """A private strategy token cannot be inferred from a broker account ID."""
        if not isinstance(strategy_id, str) or strategy_id in (".", "..") or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", strategy_id):
            raise ValueError("invalid strategy identity")
        if not isinstance(token, str) or len(token) < 24:
            raise ValueError("explicit strategy credential required")
        return f"/strategy-accounts/{strategy_id}", {"X-Strategy-Token": token}

    async def get_strategy_account(self, strategy_id: str, token: str) -> Dict:
        path, headers = self._strategy_path(strategy_id, token)
        status, data = await self._request_json_with_retry("GET", path, headers=headers)
        if status != 200:
            raise RuntimeError(f"strategy account unavailable: {status} {data}")
        return data

    async def get_strategy_orders(self, strategy_id: str, token: str) -> Dict:
        path, headers = self._strategy_path(strategy_id, token)
        status, data = await self._request_json_with_retry("GET", path + "/orders", headers=headers)
        if status != 200 or not isinstance(data, dict) or not isinstance(data.get("orders"), list):
            raise RuntimeError("strategy order query unavailable")
        return data

    async def get_strategy_order(self, strategy_id: str, token: str, intent_id: str) -> Dict:
        """Read an existing intent, including its final state, without refresh."""
        path, headers = self._strategy_path(strategy_id, token)
        if not isinstance(intent_id, str) or intent_id in (".", "..") or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", intent_id):
            raise ValueError("invalid intent identity")
        status, data = await self._request_json_with_retry(
            "GET", path + f"/orders/{intent_id}", headers=headers,
        )
        if (status != 200 or not isinstance(data, dict) or data.get("intent_id") != intent_id
                or data.get("strategy_id") != strategy_id or not data.get("state")):
            raise RuntimeError("strategy intent query unavailable")
        return data

    async def get_strategy_events(self, strategy_id: str, token: str, *, day: Optional[str] = None) -> Dict:
        """Return only centrally attributed broker observations, never WS hints."""
        path, headers = self._strategy_path(strategy_id, token)
        kwargs = {"headers": headers}
        if day is not None:
            if not isinstance(day, str) or not re.fullmatch(r"[0-9]{8}", day):
                raise ValueError("event day must be YYYYMMDD")
            datetime.strptime(day, "%Y%m%d")
            kwargs["params"] = {"day": day}
        status, data = await self._request_json_with_retry("GET", path + "/events", **kwargs)
        if (status != 200 or not isinstance(data, dict)
                or not isinstance(data.get("orders"), list)
                or not isinstance(data.get("trades"), list)):
            raise RuntimeError("strategy event reconciliation unavailable")
        if day is not None and data.get("event_day") != day:
            raise RuntimeError("server did not confirm the requested event day")
        return data

    async def get_strategy_pending_intents(self, strategy_id: str, token: str) -> Dict:
        path, headers = self._strategy_path(strategy_id, token)
        status, data = await self._request_json_with_retry("GET", path + "/intents", headers=headers)
        if status != 200 or not isinstance(data, dict) or not isinstance(data.get("intents"), list):
            raise RuntimeError("strategy recovery cursor unavailable")
        return data

    async def get_strategy_trades(self, strategy_id: str, token: str) -> Dict:
        path, headers = self._strategy_path(strategy_id, token)
        status, data = await self._request_json_with_retry("GET", path + "/trades", headers=headers)
        if status != 200 or not isinstance(data, dict) or not isinstance(data.get("trades"), list):
            raise RuntimeError("strategy trade query unavailable")
        return data

    async def submit_strategy_order(self, strategy_id: str, token: str, order: Dict) -> Dict:
        """Exactly one HTTP POST; same request_id must be reused after timeout."""
        path, headers = self._strategy_path(strategy_id, token)
        if not isinstance(order, dict) or not order.get("request_id"):
            raise ValueError("persistent request_id required before sending")
        endpoint, payload = path + "/orders", order
        parent = order.get("simulation_replaces")
        if parent is not None:
            if (self.base_url != "http://127.0.0.1:8001/api/v1"
                    or not isinstance(parent, str) or not re.fullmatch(r"[0-9a-f]{32}", parent)
                    or order["request_id"] != f"sim-replace:{parent}"):
                raise ValueError("order replacement requires an eligible gateway and original intent ID")
            endpoint += f"/{parent}/simulation-replacement"
            payload = {k: order[k] for k in ("volume", "limit_price", "reference_price", "fee_ceiling")}
        status, data = await self._request_json_with_retry(
            "POST", endpoint, headers=headers, json=payload,
        )
        evidence = data.get("detail") if isinstance(data, dict) and status == 409 else data
        if (isinstance(evidence, dict)
                and evidence.get("submission_outcome") == "NOT_SUBMITTED"
                and evidence.get("intent_id")
                and evidence.get("request_id") == order["request_id"]
                and (status == 409 or status == 202 and evidence.get("status") == "REJECTED")):
            raise OrderNotSubmittedError(order["request_id"], evidence["intent_id"],
                                          str(evidence.get("reason", "shared admission rejected")))
        if status != 202 or not isinstance(data, dict) or not data.get("intent_id"):
            raise RuntimeError("strategy order result unavailable; reconcile existing request_id")
        return data

    async def refresh_strategy_order(self, strategy_id: str, token: str, intent_id: str) -> Dict:
        path, headers = self._strategy_path(strategy_id, token)
        if not isinstance(intent_id, str) or intent_id in (".", "..") or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", intent_id):
            raise ValueError("invalid intent identity")
        status, data = await self._request_json_with_retry(
            "POST", path + f"/orders/{intent_id}/refresh", headers=headers,
        )
        if status != 200:
            raise RuntimeError("strategy reconciliation failed; do not retry trade")
        return data

    async def cancel_strategy_order(self, strategy_id: str, token: str, intent_id: str,
                                    *, allow_timeout_replacement: bool = False) -> Dict:
        path, headers = self._strategy_path(strategy_id, token)
        if not isinstance(intent_id, str) or intent_id in (".", "..") or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", intent_id):
            raise ValueError("invalid intent identity")
        endpoint = path + f"/orders/{intent_id}/cancel"
        if allow_timeout_replacement:
            if self.base_url != "http://127.0.0.1:8003/api/v1" or strategy_id != "policy":
                raise ValueError("timeout replacement eligibility is only available for real Policy")
            endpoint += "?allow_timeout_replacement=true"
        status, data = await self._request_json_with_retry("POST", endpoint, headers=headers)
        if status != 200:
            raise RuntimeError("cancel request uncertain; query broker state")
        return data

    async def replace_policy_timeout(self, strategy_id: str, token: str, intent_id: str) -> Dict:
        if (self.base_url != "http://127.0.0.1:8003/api/v1" or strategy_id != "policy"
                or not isinstance(intent_id, str) or not re.fullmatch(r"[0-9a-f]{32}", intent_id)):
            raise ValueError("timeout replacement requires the real Policy gateway and original intent ID")
        path, headers = self._strategy_path(strategy_id, token)
        status, data = await self._request_json_with_retry(
            "POST", f"{path}/orders/{intent_id}/simulation-replacement", headers=headers,
        )
        if status != 202 or not isinstance(data, dict) or not data.get("intent_id"):
            raise RuntimeError("Policy replacement not confirmed; reconcile the original and its paired order")
        return data

    async def get_kline(
        self,
        code: str,
        period: str = "1d",
        count: int = 100,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        dividend_type: str = "front",
        fill_data: bool = True,
        download: bool = False,
        subscribe: Optional[bool] = None,
    ) -> Dict:
        """获取历史K线；subscribe=None保留后端默认，显式布尔值原样传递。"""

        params = {
            "stock_code": code,
            "period": period,
            "count": count,
            "dividend_type": dividend_type,
            "fill_data": str(fill_data).lower(),
            "download": str(download).lower(),
        }
        if start_time:
            params["start_time"] = start_time
        if end_time:
            params["end_time"] = end_time
        if subscribe is not None:
            params["subscribe"] = str(subscribe).lower()
        status, data = await self._request_json_with_retry("GET", "/market_data", params=params)
        if status != 200:
            raise RuntimeError(f"get_kline failed: {data}")
        if not isinstance(data, dict) or not isinstance(data.get("bars"), list):
            raise RuntimeError("QMT market data unavailable: missing bars list")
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
        download: bool = False,
        subscribe: Optional[bool] = None,
    ) -> Dict:
        """批量获取行情数据。

        **分钟线要先预热。** 日线随查随有；分钟线只有终端下载过的标的才查得到，
        没下载过的返回空列表（重试也没用）。首次对一批新标的取分钟线时传
        `download=True` 预热一次（每只 5~13 秒），之后常规轮询不必再带。

        **`period` 只认八个**：1m/5m/15m/30m/60m/1d/2d/1w，其余 422。1mon 会卡住终端取数，已禁用，用日线自己聚合。
        别的写法在桥上会静默退化成日线。

        **`count` 在日线和分钟线上语义不同**：日线 `count=-1` 回全量；分钟线光给
        count 原本只取得到今天，服务端会替它折算起点让 count 生效，但
        `count<=0` 的分钟线仍只回今天。要精确区间请给 `start_time`。

        **回测取历史区间请传 `fill_data=False`**：默认的 True 会在标的还不存在的
        日子上编出 K 线（跨上市日时是 O=H=L=C=0、量 0），算收益率会除零。
        """

        payload = {
            "stock_list": stock_list,
            "field_list": field_list,
            "period": period,
            "start_time": start_time,
            "end_time": end_time,
            "count": count,
            "dividend_type": dividend_type,
            "fill_data": fill_data,
            "download": download,
        }
        if subscribe is not None:
            payload["subscribe"] = subscribe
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

    async def get_trading_calendar(
        self,
        market: str = "SH",
        start_time: str = "",
        end_time: str = "",
    ) -> List[str]:
        """获取交易日历（xtdata 官方，精准跳过节假日 + 周末）。

        Args:
            market: SH / SZ
            start_time: '20200101' 8 位字符串；为空表示历史起点
            end_time: '20261231' 8 位字符串；为空表示当前时间
        Returns:
            8 位日期字符串 list，如 ['20200102', '20200103', ...]
        """

        market = market.upper().strip()
        if market not in {"SH", "SZ"}:
            raise ValueError("market must be SH or SZ")
        parsed_dates: dict[str, datetime] = {}
        for name, value in (("start_time", start_time), ("end_time", end_time)):
            if not value:
                continue
            try:
                parsed_dates[name] = datetime.strptime(value, "%Y%m%d")
            except ValueError as exc:
                raise ValueError(
                    f"{name} must be an 8-digit YYYYMMDD date"
                ) from exc
        if (
            "start_time" in parsed_dates
            and "end_time" in parsed_dates
            and parsed_dates["start_time"] > parsed_dates["end_time"]
        ):
            raise ValueError("start_time must not be later than end_time")

        params = {"market": market, "start_time": start_time, "end_time": end_time}
        status, data = await self._request_json_with_retry(
            "GET", "/trading_calendar", params=params,
        )
        if status != 200:
            raise RuntimeError(f"get_trading_calendar failed: {data}")
        if not isinstance(data, dict) or not isinstance(data.get("calendar"), list):
            raise RuntimeError("QMT calendar query unavailable: missing calendar list")
        return data["calendar"]

    async def get_trading_dates(
        self, market: str, start_time: str, end_time: str,
    ) -> List[str]:
        """Historical sessions from xtdata.get_trading_dates; never predicts future days."""
        params = {"market": market, "start_time": start_time, "end_time": end_time}
        status, data = await self._request_json_with_retry("GET", "/trading_dates", params=params)
        if status != 200 or not isinstance(data, dict) or not isinstance(data.get("calendar"), list):
            raise RuntimeError("QMT historical calendar unavailable")
        return data["calendar"]

    async def get_dividends(self, stock_code: str) -> Dict:
        """获取分红送转因子。"""

        params = {"stock_code": stock_code}
        status, data = await self._request_json_with_retry("GET", "/dividends", params=params)
        if status != 200:
            raise RuntimeError(f"get_dividends failed: {data}")
        return data

    async def get_financial(
        self,
        codes,
        tables,
        fields: Optional[List[str]] = None,
        start_period: str = "",
        end_period: str = "",
        as_of: str = "",
        versions: str = "latest",
        timeout: float = 300,
    ) -> Dict:
        """财务报表（QMT 本地文件，只读）。as_of 只看当日及之前已公告的版本；versions="all" 返回全部版本。

        codes/tables 可以是列表、单个字符串或 "all"。服务端忙(429)或文件正在被 QMT 写入(503)时退避重试；
        超时和 504 不重试：那个查询仍在服务端执行，重发只会再排一个。
        """

        body = {"codes": codes, "tables": tables, "fields": fields, "start_period": start_period,
                "end_period": end_period, "as_of": as_of, "versions": versions}
        url = self._to_url("/financial/query")
        for attempt in range(4):
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:
                async with session.post(url, json=body) as resp:
                    text = await resp.text()
                    status = resp.status
            if status == 200:
                return json.loads(text)
            if status in (429, 503) and attempt < 3:
                await asyncio.sleep(2 ** (attempt + 1))
                continue
            raise RuntimeError(f"get_financial failed: HTTP {status} {text[:300]}")
        raise RuntimeError("get_financial failed after retries")

    async def download_history_data(self, stock_code: str, period: str = "1d", start_time: str = "", end_time: str = "") -> Dict:
        """显式触发历史数据下载。"""

        params = {"stock_code": stock_code, "period": period, "start_time": start_time, "end_time": end_time}
        status, data = await self._request_json_with_retry("POST", "/data/download", params=params)
        if status != 200:
            raise RuntimeError(f"download_history_data failed: {data}")
        return data

    async def buy(
        self,
        code: str,
        volume: int,
        price: float = 0,
        strategy_id: str = "default",
        order_remark: str = "",
    ) -> OrderResponse:
        """买入助手方法。

        这是对 `submit_order()` 的语法糖，适合业务侧快速调用。
        """

        payload = {
            "stock_code": code,
            "volume": volume,
            "price": price,
            "strategy_id": strategy_id,
            "direction": 23,
            "order_remark": order_remark or f"buy-{code}",
        }
        status, data = await self._request_json_with_retry("POST", "/orders", json=payload)
        if status != 200:
            raise RuntimeError(f"Buy order failed: {data}")
        return OrderResponse(**data)

    async def sell(
        self,
        code: str,
        volume: int,
        price: float = 0,
        strategy_id: str = "default",
        order_remark: str = "",
    ) -> OrderResponse:
        """卖出助手方法。"""

        payload = {
            "stock_code": code,
            "volume": volume,
            "price": price,
            "strategy_id": strategy_id,
            "direction": 24,
            "order_remark": order_remark or f"sell-{code}",
        }
        status, data = await self._request_json_with_retry("POST", "/orders", json=payload)
        if status != 200:
            raise RuntimeError(f"Sell order failed: {data}")
        return OrderResponse(**data)

    async def listen_events(self, *, reconnect_allowed: Optional[Callable[[], bool]] = None):
        """监听 WebSocket 事件流。

        这是一个长连接方法，通常要放在单独任务中运行。
        一旦收到事件，会转交给用户注册的回调函数处理。

        reconnect_allowed can defer new connections while keeping an existing stream alive.
        """

        self.running = True
        logger.info("Connecting to WebSocket: %s", self.ws_url)

        # WebSocket 是长连接，不适合设置总超时，否则长时间无消息时会被误杀。
        ws_timeout = aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=None)

        while self.running:
            if reconnect_allowed is not None and not reconnect_allowed():
                await asyncio.sleep(1.0)
                continue
            try:
                async with aiohttp.ClientSession(timeout=ws_timeout) as session:
                    async with session.ws_connect(self.ws_url, heartbeat=30, headers=self._ws_headers) as ws:
                        logger.info("WebSocket Connected")
                        # Bound idle reads so stop() is observed even when no
                        # events arrive. An unbounded async-for waited forever
                        # inside receive(), leaving the listener alive after
                        # its owner had requested shutdown.
                        while self.running:
                            try:
                                msg = await ws.receive(timeout=1.0)
                            # Python 3.10's asyncio.TimeoutError is not the
                            # built-in TimeoutError. aiohttp raises the former
                            # for receive(timeout=...), so catch both to keep
                            # older Policy runtimes from reconnecting on every
                            # idle read.
                            except (asyncio.TimeoutError, TimeoutError):
                                continue
                            if msg.type == aiohttp.WSMsgType.TEXT:
                                data = json.loads(msg.data)
                                await self._handle_event(data)
                            elif msg.type == aiohttp.WSMsgType.ERROR:
                                logger.warning("WebSocket error message received")
                                break
                            elif msg.type in (
                                aiohttp.WSMsgType.CLOSE,
                                aiohttp.WSMsgType.CLOSED,
                                aiohttp.WSMsgType.CLOSING,
                            ):
                                break
                    logger.info("WebSocket connection closed")
                # 正常关闭也要退避。原来只有 except 分支 sleep，而「连上了、服务端
                # 立刻把连接关掉」这条路径不抛异常 —— 服务正在优雅关闭、或 WS
                # 端点自己出错时就是这样，while 会紧密空转重连，把 CPU 和服务端
                # 一起打满。
                if self.running:
                    await asyncio.sleep(max(1.0, self.retry_delay))
            except Exception as e:
                # 长连接失败后不要立即狂重连，给服务端和网络一个短暂恢复窗口。
                logger.warning("WebSocket connection failed: %s", e)
                await asyncio.sleep(max(1.0, self.retry_delay))

    # 事件类型 -> 回调属性名。新增服务端事件类型时在这里登记即可。
    _EVENT_ROUTES = {
        "ORDER_UPDATE": "on_order_update",
        "TRADE_REPORT": "on_trade_report",
        "ORDER_ERROR": "on_order_error",
        "CANCEL_ERROR": "on_cancel_error",
        "ERROR": "on_error",
    }

    # 这几类事件代表「出事了」。没人处理的话要在日志里出声，而不是消失 ——
    # 一笔被柜台拒掉的委托如果谁都没看见，调用方会一直以为单还挂着。
    _LOUD_IF_UNHANDLED = {"ORDER_ERROR", "CANCEL_ERROR", "ERROR"}

    @staticmethod
    async def _invoke(callback, payload):
        """调用回调，同步/异步都支持；回调自己抛异常不应该拖垮事件循环。"""

        try:
            result = callback(payload)
            if asyncio.iscoroutine(result):
                await result
        except Exception:
            logger.exception("event callback raised")

    async def _handle_event(self, event):
        """把事件按类型路由到用户注册的回调。

        没有对应回调的事件会交给 `on_event` 兜底；连 `on_event` 都没设时，错误类
        事件记 warning。原来这里是 `else: pass` —— 服务端推的 ORDER_ERROR 等在
        客户端被无声丢弃，看起来和「柜台从没拒过单」完全一样。
        """

        event_type = event.get("type")
        data = event.get("data")

        attr = self._EVENT_ROUTES.get(event_type)
        callback = getattr(self, attr, None) if attr else None
        if callback is not None:
            await self._invoke(callback, data)
            return

        if self.on_event is not None:
            await self._invoke(self.on_event, event)
            return

        if event_type in self._LOUD_IF_UNHANDLED:
            logger.warning("unhandled %s event dropped: %s", event_type, data)
        else:
            logger.debug("no handler for %s event", event_type)

    def stop(self):
        """停止事件监听循环。"""

        self.running = False
