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

# Global concurrency limiter (protects QMT/VM from overload)
_request_semaphore = asyncio.Semaphore(settings.MAX_CONCURRENT_REQUESTS)


@contextlib.asynccontextmanager
async def _limit_concurrency():
    try:
        # Small window to avoid queueing unbounded requests; fail fast with 429.
        await asyncio.wait_for(_request_semaphore.acquire(), timeout=0.01)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=429, detail="Too many concurrent requests")
    try:
        yield
    finally:
        _request_semaphore.release()


async def _call_qmt(fn, *args, **kwargs):
    async with _limit_concurrency():
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(fn, *args, **kwargs),
                timeout=settings.QMT_OPERATION_TIMEOUT,
            )
        except asyncio.TimeoutError:
            raise HTTPException(status_code=504, detail="QMT operation timeout")


async def _call_api(fn, *args, **kwargs):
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
    if not settings.TRADING_ENABLED:
        raise HTTPException(status_code=403, detail="Trading is disabled via TRADING_ENABLED=False")
    order_id = await _call_api(qmt_service.submit_order, order)
    if order_id == -1 or order_id is None:
        raise HTTPException(status_code=400, detail="Order submission failed")
    return OrderResponse(order_id=str(order_id))

@router.get("/assets")
async def get_assets():
    assets = await _call_api(qmt_service.get_assets)
    if not assets:
        return {"message": "No assets found or not connected"}
    
    # If assets is a dict (Mock mode), return directly
    if isinstance(assets, dict):
        return assets
        
    # Simplified return for demo; in real app, map XtAsset object to Pydantic model
    cash = float(getattr(assets, "cash", 0.0) or 0.0)
    market_value = float(getattr(assets, "market_value", 0.0) or 0.0)
    total_asset = float(getattr(assets, "total_asset", cash + market_value) or (cash + market_value))
    return {"cash": cash, "market_value": market_value, "total_asset": total_asset}

@router.get("/positions")
async def get_positions():
    """Get Account Positions"""
    positions = await _call_api(qmt_service.get_positions)
    return {"positions": positions}



@router.get("/market_data")
async def get_market_data(stock_code: str, count: int = -1, start_time: str = None, end_time: str = None, download: bool = False, period: str = "1d", dividend_type: str = "front"):
    return await _call_api(qmt_service.get_market_data, stock_code, count, start_time, end_time, download, period, dividend_type)

@router.get("/tick")
async def get_tick_data(stock_code: str):
    return await _call_api(qmt_service.get_tick_data, stock_code)

@router.get("/sectors")
async def get_sectors():
    data = await _call_api(qmt_service.get_sector_list)
    return {"sectors": data}

@router.get("/sector_stocks")
async def get_sector_stocks(sector_name: str):
    data = await _call_api(qmt_service.get_stock_list_in_sector, sector_name)
    return {"sector": sector_name, "stocks": data}

@router.get("/instrument")
async def get_instrument_info(stock_code: str):
    return await _call_api(qmt_service.get_instrument_detail, stock_code)

@router.delete("/orders/{order_id}")
async def cancel_order(order_id: str):
    """Cancel an order by order_id (Path Parameter)"""
    res = await _call_api(qmt_service.cancel_order, order_id)
    if res is None or res < 0:
        raise HTTPException(status_code=404, detail=f"Order {order_id} not found or cannot be cancelled")
    return {"status": "cancelled", "order_id": order_id, "result_code": res}

@router.get("/orders")
async def get_orders(cancelable_only: bool = False):
    orders = await _call_api(qmt_service.query_orders, cancelable_only)
    return {"orders": orders}

@router.get("/trades")
async def get_trades():
    trades = await _call_api(qmt_service.query_trades)
    return {"trades": trades}


# --- New Extended Endpoints ---

@router.get("/credit_detail")
async def get_credit_detail():
    """Get Margin/Credit Account Detail"""
    detail = await _call_api(qmt_service.get_credit_detail)
    return detail if detail else {"message": "No credit detail available"}

@router.get("/purchase_limit")
async def get_purchase_limit():
    """Get New Stock Purchase Limit"""
    limit = await _call_api(qmt_service.get_new_purchase_limit)
    return limit if limit else {"message": "No purchase limit data available"}

@router.get("/ipo_data")
async def get_ipo_data():
    """Get IPO Data"""
    ipo = await _call_api(qmt_service.get_ipo_data)
    return ipo if ipo else {"message": "No IPO data available"}

@router.get("/financial")
async def get_financial_data(stock_code: str):
    """Get Financial Reports"""
    return await _call_api(qmt_service.get_financial_data, stock_code)

@router.get("/calendar")
async def get_trading_calendar(market: str, start_time: str = "", end_time: str = ""):
    """Get Trading Calendar"""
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
    """Get Dividend Factors"""
    return await _call_api(qmt_service.get_divid_factors, stock_code)

class WholeQuoteRequest(BaseModel):
    market_list: list[str]

@router.post("/subscribe/whole_quote")
async def subscribe_whole_quote(request: WholeQuoteRequest):
    """Subscribe to Full Market Tick (Whole Quote)"""
    await _call_api(qmt_service.subscribe_whole_quote, request.market_list)
    return {"status": "subscribed", "markets": request.market_list}

class BatchMarketDataRequest(BaseModel):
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
    """Get Batch Market Data (Flexible Fields)"""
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
    """Get Credit Liabilities"""
    data = await _call_api(qmt_service.get_credit_liability)
    return {"liabilities": data}

@router.get("/credit/compacts")
async def get_credit_compacts():
    """Get Credit Compacts"""
    data = await _call_api(qmt_service.get_stk_compacts)
    return {"compacts": data}

@router.get("/l2/quote")
async def get_l2_quote(stock_code: str):
    """Get Level 2 Quote"""
    data = await _call_api(qmt_service.get_l2_quote, stock_code)
    return data if data else {}

@router.get("/l2/order")
async def get_l2_order(stock_code: str):
    """Get Level 2 Order Queue"""
    data = await _call_api(qmt_service.get_l2_order, stock_code)
    return data if data else {}

@router.get("/l2/transaction")
async def get_l2_transaction(stock_code: str):
    """Get Level 2 Transaction (Tick-by-tick)"""
    data = await _call_api(qmt_service.get_l2_transaction, stock_code)
    return data if data else {}

@router.post("/data/download")
async def download_history_data(stock_code: str, period: str = "1d", start_time: str = "", end_time: str = ""):
    """Explicitly Download History Data"""
    # Re-using get_market_data logic but only for download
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
    await websocket.accept()
    try:
        while True:
            # Poll QMT queue for new events
            # Note: In production, use a more efficient signaling mechanism (e.g., asyncio.Queue)
            try:
                event = qmt_service.queue.get_nowait()
                await websocket.send_json(event)
            except Empty:
                await asyncio.sleep(0.01)
    except WebSocketDisconnect:
        logger.info("WebSocket client disconnected")
