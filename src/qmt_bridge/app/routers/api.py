"""QMT Bridge 的 HTTP / WebSocket 路由层。

这一层的职责非常明确：

1. 定义外部可访问的接口协议
2. 对所有 QMT 调用施加并发限制和超时保护
3. 把底层异常映射成合适的 HTTP 状态码
4. 把请求参数转发给 `qmt_service`

注意：
这里尽量不直接写复杂的业务逻辑，真正和 QMT/xtquant 打交道的代码
应放在 `services/qmt_handler.py` 中。
"""

import asyncio
import contextlib
import logging
from queue import Empty

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from ..core.config import settings
from ..schemas.models import OrderRequest, OrderResponse
from ..services.qmt_handler import qmt_service

logger = logging.getLogger(__name__)

# 全局并发限制器。
# 目的不是提升吞吐，而是保护 Windows VM 与 QMT 终端，避免被高并发请求压垮。
_request_semaphore = asyncio.Semaphore(settings.MAX_CONCURRENT_REQUESTS)


@contextlib.asynccontextmanager
async def _limit_concurrency():
    """以“快速失败”的方式限制并发。

    这里没有选择无限排队，而是只给一个非常短的等待窗口。
    如果拿不到 semaphore，直接返回 429，提醒调用方做退避或重试。
    """

    try:
        # 给一个很小的排队窗口，避免请求在服务端无限堆积。
        await asyncio.wait_for(_request_semaphore.acquire(), timeout=0.01)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=429, detail="Too many concurrent requests")
    try:
        yield
    finally:
        _request_semaphore.release()


async def _call_qmt(fn, *args, **kwargs):
    """统一包装单次 QMT 调用。

    关键点：

    - 用 semaphore 控制并发
    - 用 `asyncio.to_thread()` 把同步阻塞式 QMT 调用放到线程池执行
    - 用 `QMT_OPERATION_TIMEOUT` 保护单次底层操作
    """

    async with _limit_concurrency():
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(fn, *args, **kwargs),
                timeout=settings.QMT_OPERATION_TIMEOUT,
            )
        except asyncio.TimeoutError:
            raise HTTPException(status_code=504, detail="QMT operation timeout")


async def _call_api(fn, *args, **kwargs):
    """统一包装整个 API 请求。

    `_call_qmt()` 只保证单次底层调用超时；
    `_call_api()` 再在更外层补一层 API 总超时和异常映射，
    让所有路由共用一致的错误处理策略。
    """

    try:
        return await asyncio.wait_for(
            _call_qmt(fn, *args, **kwargs),
            timeout=settings.API_REQUEST_TIMEOUT,
        )
    except HTTPException:
        raise
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail="API request timeout")
    except RuntimeError as e:
        msg = str(e)
        if "not connected" in msg.lower():
            raise HTTPException(status_code=503, detail="QMT not connected")
        logger.exception("RuntimeError in QMT call")
        raise HTTPException(status_code=500, detail="Internal server error")
    except Exception:
        logger.exception("Unhandled exception in QMT call")
        raise HTTPException(status_code=500, detail="Internal server error")

router = APIRouter()


@router.post("/orders", response_model=OrderResponse)
async def create_order(order: OrderRequest):
    """提交订单。

    这里先做总交易开关判断，再调用底层 `qmt_service.submit_order()`。
    这样可以把“是否允许真实下单”这个安全控制收敛在 API 层边界。
    """

    if not settings.TRADING_ENABLED:
        raise HTTPException(status_code=403, detail="Trading is disabled via TRADING_ENABLED=False")
    order_id = await _call_api(qmt_service.submit_order, order)
    if order_id == -1 or order_id is None:
        raise HTTPException(status_code=400, detail="Order submission failed")
    return OrderResponse(order_id=str(order_id))

@router.get("/assets")
async def get_assets():
    """获取账户资产。

    真实 QMT 模式下，底层可能返回的是券商对象；
    Mock 模式下，可能直接返回 dict。
    这里做了一层轻量统一，让外部接口尽量稳定。
    """

    assets = await _call_api(qmt_service.get_assets)
    if not assets:
        return {"message": "No assets found or not connected"}

    # Mock 模式下，服务层已经直接返回 dict，路由层可直接透传。
    if isinstance(assets, dict):
        return assets

    # 真实模式下，将底层对象做轻量映射，避免直接暴露 xtquant 内部对象。
    cash = float(getattr(assets, "cash", 0.0) or 0.0)
    market_value = float(getattr(assets, "market_value", 0.0) or 0.0)
    total_asset = float(getattr(assets, "total_asset", cash + market_value) or (cash + market_value))
    return {"cash": cash, "market_value": market_value, "total_asset": total_asset}

@router.get("/positions")
async def get_positions():
    """获取账户持仓。"""

    positions = await _call_api(qmt_service.get_positions)
    return {"positions": positions}


@router.get("/market_data")
async def get_market_data(
    stock_code: str,
    count: int = -1,
    start_time: str = None,
    end_time: str = None,
    download: bool = False,
    period: str = "1d",
    dividend_type: str = "front",
):
    """获取单只证券行情。

    这是最常用的行情接口之一，会直接落到 `qmt_service.get_market_data()`。
    """

    return await _call_api(qmt_service.get_market_data, stock_code, count, start_time, end_time, download, period, dividend_type)


@router.get("/tick")
async def get_tick_data(stock_code: str):
    """获取单只证券最新 Tick。"""

    return await _call_api(qmt_service.get_tick_data, stock_code)


@router.get("/sectors")
async def get_sectors():
    """获取板块列表。"""

    data = await _call_api(qmt_service.get_sector_list)
    return {"sectors": data}


@router.get("/sector_stocks")
async def get_sector_stocks(sector_name: str):
    """获取指定板块下的成分股列表。"""

    data = await _call_api(qmt_service.get_stock_list_in_sector, sector_name)
    return {"sector": sector_name, "stocks": data}


@router.get("/instrument")
async def get_instrument_info(stock_code: str):
    """获取证券基础资料/合约详情。"""

    return await _call_api(qmt_service.get_instrument_detail, stock_code)


@router.delete("/orders/{order_id}")
async def cancel_order(order_id: str):
    """按订单号撤单。"""

    res = await _call_api(qmt_service.cancel_order, order_id)
    if res is None or res < 0:
        raise HTTPException(status_code=404, detail=f"Order {order_id} not found or cannot be cancelled")
    return {"status": "cancelled", "order_id": order_id, "result_code": res}


@router.get("/orders")
async def get_orders(cancelable_only: bool = False):
    """查询委托列表。"""

    orders = await _call_api(qmt_service.query_orders, cancelable_only)
    return {"orders": orders}


@router.get("/trades")
async def get_trades():
    """查询成交列表。"""

    trades = await _call_api(qmt_service.query_trades)
    return {"trades": trades}


# --- 扩展信息类接口 ---
# 下面这些接口不属于最基础的行情/交易功能，
# 但对于融资融券、申购、财务、日历等场景仍然有价值。

@router.get("/credit_detail")
async def get_credit_detail():
    """获取融资融券账户详情。"""

    detail = await _call_api(qmt_service.get_credit_detail)
    return detail if detail else {"message": "No credit detail available"}


@router.get("/purchase_limit")
async def get_purchase_limit():
    """获取新股申购额度。"""

    limit = await _call_api(qmt_service.get_new_purchase_limit)
    return limit if limit else {"message": "No purchase limit data available"}


@router.get("/ipo_data")
async def get_ipo_data():
    """获取 IPO 数据。"""

    ipo = await _call_api(qmt_service.get_ipo_data)
    return ipo if ipo else {"message": "No IPO data available"}


@router.get("/financial")
async def get_financial_data(stock_code: str):
    """获取财务报表数据。"""

    return await _call_api(qmt_service.get_financial_data, stock_code)


@router.get("/calendar")
async def get_trading_calendar(market: str, start_time: str = "", end_time: str = ""):
    """获取交易日历。

    这个接口在不同 xtquant 版本上的可用性不完全一致，
    所以这里专门做了兼容判断，把“不支持”映射为 501。
    """

    try:
        data = await _call_api(qmt_service.get_trading_calendar, market, start_time, end_time)
        if data is None:
            raise HTTPException(status_code=501, detail="Trading calendar not supported by current QMT client")
        return {"market": market, "dates": data}
    except HTTPException:
        raise
    except Exception as e:
        msg = str(e)
        if "未支持" in msg or "not support" in msg or "function not realize" in msg:
            raise HTTPException(status_code=501, detail="Trading calendar not supported by current QMT client")
        logger.exception("Failed to get trading calendar")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/dividends")
async def get_dividends(stock_code: str):
    """获取分红送转因子。"""

    return await _call_api(qmt_service.get_divid_factors, stock_code)


class WholeQuoteRequest(BaseModel):
    """全市场行情订阅请求体。"""

    market_list: list[str]


@router.post("/subscribe/whole_quote")
async def subscribe_whole_quote(request: WholeQuoteRequest):
    """订阅全市场行情。"""

    await _call_api(qmt_service.subscribe_whole_quote, request.market_list)
    return {"status": "subscribed", "markets": request.market_list}


class BatchMarketDataRequest(BaseModel):
    """批量行情请求体。

    支持一次查询多只证券、多字段、多时间点，是服务端对
    `xtdata.get_market_data()` 的批量包装。
    """

    stock_list: list[str]
    field_list: list[str] = None
    period: str = "1d"
    start_time: str = ""
    end_time: str = ""
    count: int = -1
    dividend_type: str = "front"
    fill_data: bool = True


@router.post("/market_data/batch")
async def get_market_data_batch(request: BatchMarketDataRequest):
    """批量获取行情，返回更适合 JSON 消费的结构。"""

    return await _call_api(
        qmt_service.get_market_data_ex,
        request.field_list,
        request.stock_list,
        request.period,
        request.start_time,
        request.end_time,
        request.count,
        request.dividend_type,
        request.fill_data,
    )


@router.get("/credit/liability")
async def get_credit_liability():
    """获取融资负债信息。"""

    data = await _call_api(qmt_service.get_credit_liability)
    return {"liabilities": data}


@router.get("/credit/compacts")
async def get_credit_compacts():
    """获取融资融券合约信息。"""

    data = await _call_api(qmt_service.get_stk_compacts)
    return {"compacts": data}


@router.get("/l2/quote")
async def get_l2_quote(stock_code: str):
    """获取 Level-2 行情。"""

    data = await _call_api(qmt_service.get_l2_quote, stock_code)
    return data if data else {}


@router.get("/l2/order")
async def get_l2_order(stock_code: str):
    """获取 Level-2 委托队列。"""

    data = await _call_api(qmt_service.get_l2_order, stock_code)
    return data if data else {}


@router.get("/l2/transaction")
async def get_l2_transaction(stock_code: str):
    """获取 Level-2 逐笔成交。"""

    data = await _call_api(qmt_service.get_l2_transaction, stock_code)
    return data if data else {}


@router.post("/data/download")
async def download_history_data(stock_code: str, period: str = "1d", start_time: str = "", end_time: str = ""):
    """显式触发历史数据下载。

    这里复用了 `get_market_data()` 的内部下载逻辑，
    只是把 `download=True` 固定打开，用于先下载再让其他流程消费。
    """

    await _call_api(
        qmt_service.get_market_data,
        stock_code,
        0,
        start_time,
        end_time,
        True,
        period,
    )
    return {"status": "download_initiated", "stock_code": stock_code}


@router.websocket("/ws/events")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket 事件流接口。

    当前实现方式比较直接：

    - QMT 回调先把事件塞到 `qmt_service.queue`
    - WebSocket 协程不断轮询队列并推送给客户端

    这种实现易于理解，但在高吞吐场景下可以进一步演进为 `asyncio.Queue`
    或更事件驱动的机制。
    """

    await websocket.accept()
    try:
        while True:
            # 从线程安全队列中轮询事件。
            # 当前策略偏向简单可靠，而不是最优性能。
            try:
                event = qmt_service.queue.get_nowait()
                await websocket.send_json(event)
            except Empty:
                await asyncio.sleep(0.01)
    except WebSocketDisconnect:
        logger.info("WebSocket client disconnected")
