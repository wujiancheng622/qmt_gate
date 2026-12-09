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
from concurrent.futures import ThreadPoolExecutor
import functools
import hmac
import logging
import math
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Header, HTTPException, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

try:
    # The policy SDK test harness imports this route module without installing
    # the server-only Redis dependency.  The deployed qmt_gate always has it.
    from redis.exceptions import ConnectionError as RedisConnectionError
    from redis.exceptions import TimeoutError as RedisTimeoutError
except ModuleNotFoundError:
    RedisConnectionError = ConnectionError
    RedisTimeoutError = TimeoutError

from ..core.config import settings
from ...bar_queries import BarQueryError
from ...financial_dat import FinancialQueryError, FinancialStore, FinancialUnavailable, encode_result
from ..schemas.models import OrderRequest, OrderResponse
from ..services import ops_activity
from ..services.shared_account import (AdmissionRejected, AccountBlocked, SharedAccountLedger,
                                       SIM_CORRECTION_PREFIX, SIM_REPLACEMENT_PREFIX)
from ..services.shared_execution import SharedOrderCoordinator, StrategyOrder
from ..services.qmt_handler import (
    CANCELLED_ORDER_STATUS,
    CANCELLING_ORDER_STATUS,
    TERMINAL_ORDER_STATUS,
    WORKING_ORDER_STATUS,
    qmt_service,
)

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


# Order submits run on their own small pool: a burst of submits waiting for the submit gate must not occupy the
# shared default pool that every read, refresh and health call uses (40 queued submits held a read for 12.8 s).
_SUBMIT_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="order-submit")


async def _call_qmt(fn, *args, _executor=None, **kwargs):
    """统一包装单次 QMT 调用。

    关键点：

    - 用 semaphore 控制并发
    - 用 `asyncio.to_thread()` 把同步阻塞式 QMT 调用放到线程池执行
    - 用 `QMT_OPERATION_TIMEOUT` 保护单次底层操作
    """

    async with _limit_concurrency():
        try:
            return await asyncio.wait_for(
                (asyncio.to_thread(fn, *args, **kwargs) if _executor is None else
                 asyncio.get_running_loop().run_in_executor(_executor, functools.partial(fn, *args, **kwargs))),
                timeout=settings.QMT_OPERATION_TIMEOUT,
            )
        except asyncio.TimeoutError:
            raise HTTPException(status_code=504, detail="QMT operation timeout")


async def _call_api(fn, *args, _executor=None, **kwargs):
    """统一包装整个 API 请求。

    `_call_qmt()` 只保证单次底层调用超时；
    `_call_api()` 再在更外层补一层 API 总超时和异常映射，
    让所有路由共用一致的错误处理策略。
    """

    try:
        return await asyncio.wait_for(
            _call_qmt(fn, *args, _executor=_executor, **kwargs),
            timeout=settings.API_REQUEST_TIMEOUT,
        )
    except HTTPException:
        raise
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail="API request timeout")
    except (RedisConnectionError, RedisTimeoutError, ConnectionError, TimeoutError) as e:
        logger.warning("QMT transport unavailable: %s", e)
        if qmt_service.connected:
            qmt_service.on_disconnected()
        raise HTTPException(status_code=503, detail="QMT transport unavailable") from e
    except AdmissionRejected as e:
        raise HTTPException(status_code=409, detail={
            "submission_outcome": "NOT_SUBMITTED", "request_id": e.request_id,
            "intent_id": e.intent_id, "reason": str(e),
        }) from e
    except AccountBlocked as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except BarQueryError as e:
        # This compatibility error also derives from RuntimeError. Classify
        # caller input before the generic transport/server-failure handler.
        raise HTTPException(status_code=422, detail=str(e)) from e
    except NotImplementedError as e:
        # Also a RuntimeError subclass: a capability the selected backend does
        # not provide, not a server fault. Tell the caller so explicitly.
        raise HTTPException(status_code=501, detail=str(e)) from e
    except RuntimeError as e:
        msg = str(e)
        if "redis rpc timeout" in msg.lower():
            logger.warning("QMT RPC unavailable: %s", e)
            if qmt_service.connected:
                qmt_service.on_disconnected()
            raise HTTPException(status_code=503, detail="QMT transport unavailable") from e
        if "write path is not ready" in msg.lower():
            # This is an intentional fail-closed gate, not an unexpected
            # server fault. Keep the 5xx signal for the cancel route's
            # authoritative state probe, but avoid an ERROR traceback.
            logger.warning("QMT write operation blocked by readiness gate: %s", msg)
            raise HTTPException(status_code=500, detail=msg) from e
        if "not connected" in msg.lower() or "unavailable" in msg.lower():
            raise HTTPException(status_code=503, detail=msg)
        logger.exception("RuntimeError in QMT call")
        raise HTTPException(status_code=500, detail="Internal server error")
    except ValueError as e:
        # 服务层用 ValueError 表示「请求参数本身不合法」（如 order_id 不是数字）。
        # 这类是调用方的问题，报 422 而不是 500 —— 否则调用方会以为是服务挂了
        # 而去重试，重试同样的坏参数还是失败。
        raise HTTPException(status_code=422, detail=str(e)) from e
    except Exception:
        logger.exception("Unhandled exception in QMT call")
        raise HTTPException(status_code=500, detail="Internal server error")

router = APIRouter()


# Keep the terminal's explicit market identity; never pad digits or translate
# HK into a trading-channel suffix. HK was verified through get_instrument and
# both southbound sector lists on this terminal.
_CODE_RE = re.compile(r"(?:[0-9]{6}\.(?:SH|SZ|BJ)|[0-9]{5}\.HK)")


def _check_market_args(codes, start_time=None):
    """Research service: fail fast and clearly instead of waiting out a 60s QMT timeout."""
    if settings.QMT_ROLE != "market":
        return
    for code in codes:
        if not _CODE_RE.fullmatch(str(code or "")):
            raise HTTPException(status_code=422, detail=f"invalid stock code (expected 600036.SH or 03968.HK style): {code!r}")
    if start_time and str(start_time)[:8] > datetime.now().strftime("%Y%m%d"):
        raise HTTPException(status_code=422, detail="start_time is in the future")


def _check_hk_unadjusted(codes, dividend_type):
    """HK bars are served unadjusted only, on every role.

    The terminal's HK adjusted bars are wrong on confirmed events (01093 2020-10-15,
    01211 2025-06-10, 02378 2019-10-17); see docs/analysis/hk_adjustment_cross_review_20261110.md.
    """
    if dividend_type != "none" and any(str(code or "").upper().endswith(".HK") for code in codes):
        raise HTTPException(status_code=422, detail="HK bars are unadjusted only: pass dividend_type=none "
                            "(the terminal's HK adjusted prices are unreliable)")


@router.post("/orders", response_model=OrderResponse)
async def create_order(order: OrderRequest):
    """提交订单。

    这里先做总交易开关判断，再调用底层 `qmt_service.submit_order()`。
    这样可以把“是否允许真实下单”这个安全控制收敛在 API 层边界。
    """

    if settings.SHARED_ACCOUNT_MODE == "enforced":
        raise HTTPException(status_code=409, detail="Legacy broker write is disabled by shared-account ownership")
    if not settings.TRADING_ENABLED:
        raise HTTPException(status_code=403, detail="Trading is disabled via TRADING_ENABLED=False")
    order_id = await _call_api(qmt_service.submit_order, order)
    # 失败判据是「非正数」而不是「等于 -1」。桥返回的 OrderId 是 int 子类且
    # 恒为正（非数字合同编号也会折成一个正的代理值），提交失败才回裸 -1；
    # 只判 -1 会让将来任何其它负值/0 被当成合法 order_id 交给调用方，而它拿着
    # 那个数去查委托、去撤单只会查无此单，且分不清单到底下出去没有。
    if order_id is None or order_id <= 0:
        raise HTTPException(status_code=400, detail="Order submission failed")
    return OrderResponse(order_id=str(order_id))


class StrategyOrderPayload(BaseModel):
    request_id: str = Field(..., min_length=1, max_length=120)
    stock_code: str = Field(..., min_length=9, max_length=20)
    volume: int = Field(..., gt=0, strict=True)
    direction: int = Field(..., strict=True)
    limit_price: str
    fee_ceiling: str
    order_remark: str = Field("", max_length=128)
    send_price: str | None = None
    reference_price: str | None = Field(None, max_length=32)


class SimulationReplacementPayload(BaseModel):
    volume: int = Field(..., gt=0, strict=True)
    limit_price: str
    fee_ceiling: str
    reference_price: str = Field(..., max_length=32)


class HoldingAdoptionPayload(BaseModel):
    stock_code: str = Field(..., min_length=9, max_length=20)
    quantity: int = Field(..., gt=0, strict=True)


class BuildSeedPayload(BaseModel):
    stock_code: str = Field(..., min_length=9, max_length=9)
    quantity: int = Field(..., gt=0, strict=True)
    source: Literal["today", "statement"]
    trade_day: str = Field(..., pattern=r"^[0-9]{8}$")
    cost_cents: int | None = Field(None, gt=0, strict=True)
    statement_ref: str = Field("", max_length=160)


class ConfirmBuildSeedPayload(BuildSeedPayload):
    receipt_id: str = Field(..., pattern=r"^[a-f0-9]{64}$")
    expected_cost_cents: int = Field(..., gt=0, strict=True)


def _authorized_ledger(strategy_id: str, token: str | None) -> SharedAccountLedger:
    if settings.SHARED_ACCOUNT_MODE == "off":
        raise HTTPException(status_code=404, detail="Shared account is disabled")
    expected = settings.SHARED_ACCOUNT_TOKENS.get(strategy_id)
    if not expected or not token or not token.isascii() or not hmac.compare_digest(expected, token):
        raise HTTPException(status_code=403, detail="Unrecognized strategy identity")
    if not Path(settings.SHARED_ACCOUNT_DB).is_file():
        raise HTTPException(status_code=503, detail="Shared account ledger not initialized")
    return SharedAccountLedger(settings.SHARED_ACCOUNT_DB, settings.ACCOUNT_ID)


def _operator_ledger() -> SharedAccountLedger:
    if settings.SHARED_ACCOUNT_MODE == "off":
        raise HTTPException(status_code=404, detail="Shared account is disabled")
    if not Path(settings.SHARED_ACCOUNT_DB).is_file():
        raise HTTPException(status_code=503, detail="Shared account ledger not initialized")
    return SharedAccountLedger(settings.SHARED_ACCOUNT_DB, settings.ACCOUNT_ID)


@router.get("/corporate-actions")
async def get_corporate_actions(since: str = ""):
    """Recorded dividends/bonus shares (recent or unsettled); for the operator's notices, no strategy token."""
    return {"cash_mode": settings.SHARED_ACCOUNT_CA_CASH,
            "events": await _call_api(_operator_ledger().corporate_action_list, since=since)}


@router.post("/corporate-actions/scan")
async def scan_corporate_actions():
    """Look up QMT ex-rights factors for held securities now (idempotent; changes nothing at the broker)."""
    coordinator = SharedOrderCoordinator(_operator_ledger(), broker=qmt_service)
    return {"recorded": await _call_api(coordinator.scan_corporate_actions, force=True)}


@router.get("/strategy-accounts/{strategy_id}")
async def get_strategy_account(strategy_id: str, x_strategy_token: str | None = Header(None)):
    ledger = _authorized_ledger(strategy_id, x_strategy_token)
    coordinator = SharedOrderCoordinator(ledger, broker=qmt_service)
    return await _call_api(coordinator.account_snapshot, strategy_id)


@router.get("/strategy-accounts/{strategy_id}/orders")
async def get_strategy_orders(strategy_id: str, x_strategy_token: str | None = Header(None)):
    ledger = _authorized_ledger(strategy_id, x_strategy_token)
    scoped = await _call_api(SharedOrderCoordinator(ledger, broker=qmt_service).scoped_events, strategy_id)
    return {"orders": scoped["orders"]}


@router.get("/strategy-accounts/{strategy_id}/events")
async def get_strategy_events(strategy_id: str, x_strategy_token: str | None = Header(None),
                              day: str | None = None):
    """Read committed scoped facts; POST refresh explicitly admits observations."""
    ledger = _authorized_ledger(strategy_id, x_strategy_token)
    coordinator = SharedOrderCoordinator(ledger, broker=qmt_service)
    if day is None:
        return await _call_api(coordinator.scoped_events, strategy_id)
    result = await _call_api(coordinator.scoped_events, strategy_id, day=day)
    # A dated client must detect an older server silently ignoring its query.
    return {**result, "event_day": day}


@router.get("/strategy-accounts/{strategy_id}/intents")
async def get_strategy_pending_intents(strategy_id: str, x_strategy_token: str | None = Header(None)):
    ledger = _authorized_ledger(strategy_id, x_strategy_token)
    return {"intents": await _call_api(ledger.pending_intents, strategy_id)}


@router.get("/strategy-accounts/{strategy_id}/trades")
async def get_strategy_trades(strategy_id: str, x_strategy_token: str | None = Header(None)):
    ledger = _authorized_ledger(strategy_id, x_strategy_token)
    scoped = await _call_api(SharedOrderCoordinator(ledger, broker=qmt_service).scoped_events, strategy_id)
    return {"trades": scoped["trades"]}


@router.get("/strategy-accounts/{strategy_id}/simulation-replacement-review")
async def review_simulation_replacements(strategy_id: str, day: str,
                                         x_strategy_token: str | None = Header(None)):
    ledger = _authorized_ledger(strategy_id, x_strategy_token)
    if settings.PORT != 8001 and not settings.order_replacement_enabled_for(strategy_id):
        raise HTTPException(status_code=403, detail="Order replacement review is not enabled for this strategy")
    if not re.fullmatch(r"[0-9]{8}", day):
        raise HTTPException(status_code=422, detail="Use YYYYMMDD for the original session")
    return {"event_day": day, "orders": await _call_api(ledger.simulation_replacement_review, strategy_id, day)}


@router.post("/strategy-accounts/{strategy_id}/simulation-replacement-rollover")
async def reconcile_simulation_replacements(strategy_id: str, day: str,
                                             x_strategy_token: str | None = Header(None)):
    ledger = _authorized_ledger(strategy_id, x_strategy_token)
    if not settings.order_replacement_enabled_for(strategy_id):
        raise HTTPException(status_code=403, detail="Order replacement is not enabled for this strategy")
    if not re.fullmatch(r"[0-9]{8}", day):
        raise HTTPException(status_code=422, detail="Use YYYYMMDD for the original session")
    coordinator = SharedOrderCoordinator(ledger, broker=qmt_service)
    orders = await _call_api(coordinator.reconcile_simulation_replacement_rollover, strategy_id, day)
    return {"event_day": day, "orders": orders}


@router.get("/strategy-accounts/{strategy_id}/orders/{intent_id}")
async def get_strategy_order(strategy_id: str, intent_id: str,
                             x_strategy_token: str | None = Header(None)):
    ledger = _authorized_ledger(strategy_id, x_strategy_token)
    order = await _call_api(ledger.intent_view, intent_id)
    if order["strategy_id"] != strategy_id:
        raise HTTPException(status_code=404, detail="No order under this strategy")
    return order


@router.post("/strategy-accounts/{strategy_id}/holdings")
async def adopt_strategy_holding(strategy_id: str, payload: HoldingAdoptionPayload,
                                 x_strategy_token: str | None = Header(None)):
    """Take over shares bought by hand; the quantity must equal the broker's holding."""
    ledger = _authorized_ledger(strategy_id, x_strategy_token)
    coordinator = SharedOrderCoordinator(ledger, broker=qmt_service)
    return {"adopted": await _call_api(coordinator.adopt_holding, strategy_id, payload.stock_code, payload.quantity)}


def _build_seed_inputs(payload: BuildSeedPayload) -> dict:
    operation = {"quantity": payload.quantity, "source": payload.source, "trade_day": payload.trade_day,
                 "cost_cents": payload.cost_cents, "statement_ref": payload.statement_ref.strip()}
    if payload.source == "today" and (operation["cost_cents"] is not None or operation["statement_ref"]):
        raise HTTPException(status_code=400, detail="same-day cost must come from broker fills")
    return operation


@router.get("/strategy-accounts/{strategy_id}/build-state")
async def get_shared_build_state(strategy_id: str, stock_code: str,
                                 x_strategy_token: str | None = Header(None)):
    ledger = _authorized_ledger(strategy_id, x_strategy_token)
    coordinator = SharedOrderCoordinator(ledger, broker=qmt_service)
    return await _call_api(coordinator.shared_build_state, strategy_id, stock_code)


@router.post("/strategy-accounts/{strategy_id}/build-seed/preview")
async def preview_build_seed(strategy_id: str, payload: BuildSeedPayload,
                             x_strategy_token: str | None = Header(None)):
    ledger = _authorized_ledger(strategy_id, x_strategy_token)
    coordinator = SharedOrderCoordinator(ledger, broker=qmt_service)
    return await _call_api(coordinator.build_seed, strategy_id, payload.stock_code, _build_seed_inputs(payload))


@router.post("/strategy-accounts/{strategy_id}/build-seed")
async def adopt_build_seed(strategy_id: str, payload: ConfirmBuildSeedPayload,
                           x_strategy_token: str | None = Header(None)):
    ledger = _authorized_ledger(strategy_id, x_strategy_token)
    coordinator = SharedOrderCoordinator(ledger, broker=qmt_service)
    return await _call_api(coordinator.build_seed, strategy_id, payload.stock_code, _build_seed_inputs(payload),
                           receipt_id=payload.receipt_id, expected_cost_cents=payload.expected_cost_cents)


@router.post("/strategy-accounts/{strategy_id}/orders", status_code=202)
async def create_strategy_order(strategy_id: str, payload: StrategyOrderPayload,
                                x_strategy_token: str | None = Header(None)):
    arrived_at = time.monotonic()
    ledger = _authorized_ledger(strategy_id, x_strategy_token)
    if payload.request_id.startswith((SIM_REPLACEMENT_PREFIX, SIM_CORRECTION_PREFIX)):
        raise HTTPException(status_code=422, detail="Reserved simulation internal request prefix")
    request = StrategyOrder(
        request_id=payload.request_id, stock_code=payload.stock_code,
        volume=payload.volume, direction=payload.direction,
        limit_price=payload.limit_price, fee_ceiling=payload.fee_ceiling,
        order_remark=payload.order_remark, send_price=payload.send_price,
        reference_price=payload.reference_price,
    )
    coordinator = SharedOrderCoordinator(ledger, broker=qmt_service)
    existing = await _call_api(coordinator.lookup_request, strategy_id, request)
    if existing is not None:
        return existing
    if (settings.SHARED_ACCOUNT_MODE != "enforced"
            or not settings.SHARED_ACCOUNT_ORDER_WRITES_ENABLED
            or not settings.TRADING_ENABLED):
        raise HTTPException(status_code=403, detail="Shared-account order writes not enabled")
    # "Not ready" is refused inside submit() as a durable NOT_SUBMITTED (409), not a bare 503: a caller that
    # sees a 503 cannot tell whether the order was sent and must treat it as unknown.
    return await _call_api(coordinator.submit, strategy_id, request, arrived_at=arrived_at,
                           _executor=_SUBMIT_EXECUTOR)


@router.post("/strategy-accounts/{strategy_id}/orders/{intent_id}/simulation-replacement", status_code=202)
async def replace_pending_simulation_order(strategy_id: str, intent_id: str,
                                           payload: SimulationReplacementPayload | None = None,
                                           x_strategy_token: str | None = Header(None)):
    arrived_at = time.monotonic()
    ledger = _authorized_ledger(strategy_id, x_strategy_token)
    if not settings.order_replacement_enabled_for(strategy_id):
        raise HTTPException(status_code=403, detail="Order replacement is not enabled for this strategy")
    if settings.PORT == 8003:
        prior = await _call_api(ledger.intent_view, intent_id)
        requested_at = prior.get("cancel_requested_at")
        if (prior["strategy_id"] != strategy_id or not prior["allow_timeout_replacement"]
                or type(requested_at) not in (int, float)
                or time.time() - requested_at < 60):
            raise HTTPException(status_code=409, detail="An eligible Policy timeout cancellation must remain pending for at least 60 seconds")
        if payload is not None:
            raise HTTPException(status_code=422, detail="Real Policy replacement parameters are derived by the gateway")
        coordinator = SharedOrderCoordinator(ledger, broker=qmt_service)
        return await _call_api(coordinator.replace_policy_timeout, intent_id, arrived_at=arrived_at,
                               _executor=_SUBMIT_EXECUTOR)
    if payload is None:
        raise HTTPException(status_code=422, detail="A simulation replacement requires order parameters")
    original = await _call_api(ledger.intent_view, intent_id)
    if original["strategy_id"] != strategy_id:
        raise HTTPException(status_code=404, detail="No order under this strategy")
    request = StrategyOrder(
        request_id=SIM_REPLACEMENT_PREFIX + intent_id,
        stock_code=original["security"], direction=23 if original["side"] == "BUY" else 24,
        volume=payload.volume, limit_price=payload.limit_price, fee_ceiling=payload.fee_ceiling,
        reference_price=payload.reference_price, simulation_replaces=intent_id,
    )
    coordinator = SharedOrderCoordinator(ledger, broker=qmt_service)
    return await _call_api(coordinator.submit, strategy_id, request, arrived_at=arrived_at,
                           _executor=_SUBMIT_EXECUTOR)


@router.post("/strategy-accounts/{strategy_id}/orders/{intent_id}/simulation-excess-correction", status_code=202)
async def correct_simulation_excess(strategy_id: str, intent_id: str,
                                    x_strategy_token: str | None = Header(None)):
    ledger = _authorized_ledger(strategy_id, x_strategy_token)
    if not settings.order_replacement_enabled_for(strategy_id):
        raise HTTPException(status_code=403, detail="Order correction is not enabled for this strategy")
    coordinator = SharedOrderCoordinator(ledger, broker=qmt_service)
    return await _call_api(coordinator.correct_simulation_excess, strategy_id, intent_id,
                           _executor=_SUBMIT_EXECUTOR)


@router.post("/strategy-accounts/{strategy_id}/orders/{intent_id}/refresh")
async def refresh_strategy_order(strategy_id: str, intent_id: str,
                                 x_strategy_token: str | None = Header(None)):
    ledger = _authorized_ledger(strategy_id, x_strategy_token)
    if settings.SHARED_ACCOUNT_MODE != "enforced":
        raise HTTPException(status_code=403, detail="Execution reconciliation requires the enforced boundary")
    return await _call_api(SharedOrderCoordinator(ledger, broker=qmt_service).refresh,
                           strategy_id, intent_id)


@router.post("/strategy-accounts/{strategy_id}/orders/{intent_id}/cancel")
async def cancel_strategy_order(strategy_id: str, intent_id: str,
                                allow_timeout_replacement: bool = False,
                                x_strategy_token: str | None = Header(None)):
    ledger = _authorized_ledger(strategy_id, x_strategy_token)
    if (settings.SHARED_ACCOUNT_MODE != "enforced"
            or not settings.SHARED_ACCOUNT_ORDER_WRITES_ENABLED
            or not settings.TRADING_ENABLED):
        raise HTTPException(status_code=403, detail="Shared-account order writes not enabled")
    if not qmt_service.connected or not qmt_service.write_ready:
        raise HTTPException(status_code=503, detail="Broker cancel path not ready")
    if allow_timeout_replacement and not (strategy_id == "policy" and settings.real_policy_order_replacement_enabled):
        raise HTTPException(status_code=403, detail="Real Policy timeout replacement is not enabled")
    return await _call_api(SharedOrderCoordinator(ledger, broker=qmt_service).cancel,
                           strategy_id, intent_id, allow_timeout_replacement=allow_timeout_replacement)

@router.get("/assets")
async def get_assets():
    """获取账户资产。

    将底层 xtquant 返回的资产对象做轻量映射，避免直接暴露内部对象。
    """

    assets = await _call_api(qmt_service.get_assets)
    if assets is None:
        raise HTTPException(status_code=503, detail="QMT asset query unavailable")

    try:
        cash = float(assets.cash)
        market_value = float(assets.market_value)
        total_asset = float(assets.total_asset)
        if not all(math.isfinite(value) for value in (cash, market_value, total_asset)):
            raise ValueError("non-finite account asset")
    except (AttributeError, TypeError, ValueError, OverflowError) as exc:
        raise HTTPException(status_code=503, detail="QMT asset data unavailable") from exc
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
    fill_data: bool = True,
    subscribe: Optional[bool] = None,
):
    """获取单只证券行情。

    这是最常用的行情接口之一，会直接落到 `qmt_service.get_market_data()`。
    """
    _check_market_args([stock_code], start_time)
    _check_hk_unadjusted([stock_code], dividend_type)

    options = {} if subscribe is None else {"subscribe": subscribe}
    return await _call_api(qmt_service.get_market_data, stock_code, count, start_time, end_time, download, period, dividend_type, fill_data, **options)


@router.get("/tick")
async def get_tick_data(stock_code: str):
    """获取单只证券最新 Tick。"""
    _check_market_args([stock_code])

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
    """获取证券基础资料/合约详情。查无此证券返回 404。"""
    _check_market_args([stock_code])

    data = await _call_api(qmt_service.get_instrument_detail, stock_code)
    if not data:
        # 404 而不是 503：代码不存在是请求的问题，不是服务故障。报 5xx 会让
        # 带重试的客户端把同一个坏代码重试好几遍，每遍都白占桥的主线程。
        raise HTTPException(status_code=404, detail=f"Instrument not found: {stock_code}")
    return data


@router.get("/trading_calendar")
async def get_trading_calendar(
    market: str = "SH",
    start_time: str = "",
    end_time: str = "",
):
    """获取交易日历（xtdata 官方源，精准跳过节假日 + 周末）。

    Query params:
      market      默认 SH（只支持 SH/SZ）。HK 不开放：终端的港股日历漏了 2022-05-03/04，
                  也不是港股通日历；港股交易日用流动性好的港股日线（成交量>0）推出
      start_time  '20200101' 8 位字符串；为空 = 历史起点
      end_time    '20261231' 8 位字符串；为空 = 当前
    Returns:
      {"calendar": ["20200102", "20200103", ...]}
    """

    market = market.upper().strip()
    if market not in {"SH", "SZ"}:
        raise HTTPException(status_code=422, detail="market must be SH or SZ")

    parsed_dates: dict[str, datetime] = {}
    for name, value in (("start_time", start_time), ("end_time", end_time)):
        if not value:
            continue
        try:
            parsed_dates[name] = datetime.strptime(value, "%Y%m%d")
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"{name} must be an 8-digit YYYYMMDD date",
            ) from exc
    if (
        "start_time" in parsed_dates
        and "end_time" in parsed_dates
        and parsed_dates["start_time"] > parsed_dates["end_time"]
    ):
        raise HTTPException(
            status_code=422,
            detail="start_time must not be later than end_time",
        )

    dates = await _call_api(
        qmt_service.get_trading_calendar,
        market,
        start_time,
        end_time,
    )
    if dates is None:
        raise HTTPException(status_code=503, detail="QMT calendar query unavailable")
    return {"calendar": dates}


@router.get("/trading_dates")
async def get_trading_dates(market: str, start_time: str, end_time: str):
    """Historical sessions only; separate from the holiday-dependent future calendar."""
    market = market.upper().strip()
    try:
        if market not in {"SH", "SZ"}:
            raise ValueError("market must be SH or SZ")
        for value in (start_time, end_time):
            if len(value) != 8 or not value.isdigit():
                raise ValueError("dates must use YYYYMMDD")
            datetime.strptime(value, "%Y%m%d")
        if start_time > end_time:
            raise ValueError("start_time must not be later than end_time")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    dates = await _call_api(qmt_service.get_trading_dates, market, start_time, end_time)
    return {"calendar": dates, "source": "xtdata.get_trading_dates", "historical_only": True}


@router.delete("/orders/{order_id}")
async def cancel_order(order_id: str):
    if settings.SHARED_ACCOUNT_MODE == "enforced":
        raise HTTPException(status_code=409, detail="Legacy cancel disabled: strategy ownership required")
    """按订单号撤单，并回查确认委托真的到了终态。

    为什么要多查一次（约 +120ms）：`result_code=0` 只说明撤单指令被 QMT 受理，
    并不等于柜台撤掉了。实测对一笔**已经撤掉**的委托再撤一次，同样回 0，而且
    不会推 CANCEL_ERROR —— 光看返回值分不出「我撤掉的」和「本来就撤了」。
    更要紧的是竞态：委托在撤单发出的同一瞬间成交，返回值也可能是 0。

    好在撤单是同步的：实测撤完立刻回查就已经是终态 54，不用等。所以这里直接
    查一次，用**委托的真实状态**来回答，而不是拿指令受理结果去推断。

    撤不掉时的区分（这条比 `status` 更要紧）：
      - 404  委托不存在，或连它的状态都读不到
      - 409  委托存在但没撤掉。`detail.still_working` 为真表示**它还挂在盘上**，
             千万不要当成"单没了"去重发 —— 收盘集合竞价那三分钟就是这样。

    `status` 的取值：
      - `cancelled`      已撤 / 部撤，撤单成功（绝大多数情况）
      - `pending_cancel` 已报待撤 / 部成待撤，柜台还在处理
      - `not_cancelled`  委托已成交或废单，**没有撤掉**
      - `unknown`        回查失败或状态无法归类，只能以 result_code 为准

    注意 `pending_cancel` 也包含委托仍然在挂的情形（未报/待报/已报/**部成**）：
    撤单指令收下了、委托还活着，结果就还没定，必须再查一次。
    """

    try:
        res = await _call_api(qmt_service.cancel_order, order_id)
    except HTTPException as cancel_error:
        # A timed-out or failed cancel RPC may still have reached the counter.
        # Resolve the order from its authoritative current state before telling
        # callers that the operation failed; this also makes repeating DELETE
        # against an already-cancelled order idempotent when the counter raises.
        if cancel_error.status_code < 500:
            raise
        try:
            probe = await _call_api(qmt_service.query_order, order_id)
        except HTTPException:
            # Keep the original cancel failure; the nested exception is only
            # from our attempt to determine the order's final state.
            raise cancel_error  # noqa: TRY201
        if probe is None:
            raise HTTPException(
                status_code=404,
                detail=f"Order {order_id} not found",
            ) from cancel_error

        probe_status = probe["order_status"]
        if probe_status in CANCELLED_ORDER_STATUS:
            return {
                "status": "cancelled",
                "order_id": str(order_id),
                "result_code": None,
                "order_status": probe_status,
                "confirmed": True,
                "order": probe,
            }

        if probe_status in TERMINAL_ORDER_STATUS:
            still_working = False
            message = f"Order {order_id} is already terminal and was not cancelled"
        elif probe_status in WORKING_ORDER_STATUS or probe_status in CANCELLING_ORDER_STATUS:
            still_working = True
            message = (
                f"Cancel of order {order_id} could not be confirmed while it is still working; "
                "do not re-place it"
            )
        else:
            raise cancel_error  # noqa: TRY201

        raise HTTPException(
            status_code=409,
            detail={
                "message": message,
                "order_id": str(order_id),
                "order_status": probe_status,
                "still_working": still_working,
                "order": probe,
                "cancel_error": cancel_error.detail,
            },
        )
    if res is None or res < 0:
        # 底层回 -1 有三种完全不同的原因，原来一律报成
        # "not found or cannot be cancelled"，把最危险的那种混了进去：
        # **委托还活着，只是柜台此刻不受理撤单**。
        #
        # 实测 2026-09-07：收盘集合竞价 14:57-15:00 期间，所有撤单一律回 -1，
        # 而委托全都还是 50(已报)；更糟的是那三分钟里下的单**收盘后依然撤不掉**，
        # 同时 `cancelable_only=true` 还一直把它们列为可撤（QMT 自己两个接口
        # 互相矛盾，桥这层改不了）。
        #
        # 把「还挂着」报成「查无此单」，调用方会当委托已经没了而重发一笔，
        # 于是两笔单同时在盘上 —— 和 order_remark 撞键是同一种事故。
        # 所以这里多查一次（约 +120ms，只在失败路径上花），如实说明。
        probe = None
        probe_failed = False
        try:
            probe = await _call_api(qmt_service.query_order, order_id)
        except HTTPException:
            probe_failed = True
            logger.warning("cancel failure probe query failed for order %s", order_id)

        if probe_failed:
            raise HTTPException(
                status_code=404,
                detail=f"Order {order_id} could not be cancelled and its state could not be read",
            )
        if probe is None:
            raise HTTPException(status_code=404, detail=f"Order {order_id} not found")

        probe_status = probe["order_status"]
        still_working = probe_status not in TERMINAL_ORDER_STATUS
        raise HTTPException(
            status_code=409,
            detail={
                "message": (
                    f"Cancel of order {order_id} was refused while the order is still "
                    f"working -- it is NOT gone, do not re-place it"
                    if still_working else
                    f"Order {order_id} is already in a terminal state, nothing to cancel"
                ),
                "order_id": str(order_id),
                "order_status": probe_status,
                "still_working": still_working,
                "order": probe,
            },
        )

    order = None
    try:
        order = await _call_api(qmt_service.query_order, order_id)
    except HTTPException:
        # 回查失败不该把一次已经成功的撤单变成错误 —— 如实说不确定即可。
        logger.warning("cancel confirmation query failed for order %s", order_id)

    if order is None:
        return {"status": "unknown", "order_id": order_id, "result_code": res,
                "order_status": None, "confirmed": False}

    order_status = order["order_status"]
    if order_status in CANCELLED_ORDER_STATUS:
        status = "cancelled"
    elif order_status in TERMINAL_ORDER_STATUS:
        # 56/57：到终态了而且不是被撤掉的，那就是真没撤掉。
        status = "not_cancelled"
    elif order_status in CANCELLING_ORDER_STATUS or order_status in WORKING_ORDER_STATUS:
        # 委托还活着，撤单结果就还没定。
        #
        # 这里原先是个 else，于是 55(部成) 会被报成 not_cancelled 且
        # confirmed=true —— 而 55 的意思是「成交了一部分，剩下的还挂在盘上继续
        # 成交」。告诉调用方「确定没撤掉、事情已了结」，它照着重发一笔，就成了
        # 重复下单，而原来那笔还在继续吃单。48/49/50 同理：单还在，结论就还早。
        # 模拟账号做不出 55（成交是全成/零成交二值的），所以这条只能靠单测守。
        status = "pending_cancel"
    else:
        # 255(未知) 之类：归不了类就说不知道，别假装确定。
        status = "unknown"
    return {"status": status, "order_id": order_id, "result_code": res,
            "order_status": order_status,
            "confirmed": status in ("cancelled", "not_cancelled"),
            "order": order}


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

@router.get("/dividends")
async def get_dividends(stock_code: str):
    """获取分红送转因子。"""
    _check_market_args([stock_code])

    return await _call_api(qmt_service.get_divid_factors, stock_code)


# --- 扩展只读研究接口（大 QMT innerApi 实测可用能力） ---

from datetime import timedelta, timezone
import threading
from typing import Annotated

from pydantic import BeforeValidator

from ...pipe_control import ExtendedReadTimeout, ExtendedReadUnavailable, PipeControlError
from ...readonly_bsm import QmtReadInputError, QmtReadUnsupported, validate_bsm

_EXTENDED_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="extended-read")
_EXTENDED_SLOTS = threading.BoundedSemaphore(2)


def _extended_deadline():
    return time.monotonic() + min(settings.API_REQUEST_TIMEOUT, settings.QMT_OPERATION_TIMEOUT)


async def _call_extended(deadline, fn, *args, **kwargs):
    slots = _EXTENDED_SLOTS

    def work():
        if time.monotonic() >= deadline:
            raise ExtendedReadTimeout()
        result = fn(*args, deadline_mono=deadline, **kwargs)
        if type(result) is not dict:
            raise PipeControlError("invalid QMT extended response")
        return result

    def consume(future):
        if not future.cancelled():
            future.exception()

    if not slots.acquire(blocking=False):
        raise HTTPException(429, "QMT extended read capacity exhausted")
    try:
        worker = _EXTENDED_EXECUTOR.submit(work)
    except Exception:
        slots.release()
        raise HTTPException(500, "QMT extended worker submission failed") from None
    worker.add_done_callback(lambda _: slots.release())
    future = asyncio.wrap_future(worker)
    future.add_done_callback(consume)
    try:
        return await asyncio.wait_for(asyncio.shield(future), max(0, deadline - time.monotonic()))
    except (asyncio.TimeoutError, ExtendedReadTimeout):
        raise HTTPException(504, "QMT extended read deadline exceeded") from None
    except ExtendedReadUnavailable:
        raise HTTPException(503, "QMT extended read unavailable") from None
    except QmtReadInputError as exc:
        raise HTTPException(422, str(exc)) from None
    except QmtReadUnsupported:
        raise HTTPException(501, "QMT read capability is not supported") from None
    except PipeControlError as exc:
        raise HTTPException(500, str(exc)) from None
    except Exception:
        raise HTTPException(500, "QMT extended read failed") from None


def _parse_code_csv(codes: str, max_count: int) -> list[str]:
    items = [c.strip() for c in codes.split(",")]
    if not all(items) or len(items) > max_count:
        raise HTTPException(status_code=422, detail=f"codes requires 1..{max_count} items")
    return items


def _check_yyyymmdd(name: str, value: str):
    if not re.fullmatch(r"[0-9]{8}", value):
        raise HTTPException(status_code=422, detail=f"{name} must be an 8-digit YYYYMMDD date")
    try:
        return datetime.strptime(value, "%Y%m%d").date()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"{name} is not a valid calendar date") from exc


def _check_not_future(name: str, value: str):
    if value > datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d"):
        raise HTTPException(status_code=422, detail=f"{name} must not be later than today")


def _check_extension_name(name: str, value: str):
    if any(ord(char) < 32 or char == "\x7f" for char in value):
        raise HTTPException(status_code=422, detail=f"{name} must not contain ASCII control characters")


def _check_history_budget(codes: list[str], start_time: str, end_time: str, *, turnover: bool = False):
    _check_market_args(codes)
    start = _check_yyyymmdd("start_time", start_time)
    end = _check_yyyymmdd("end_time", end_time)
    _check_not_future("end_time", end_time)
    if start > end:
        raise HTTPException(status_code=422, detail="start_time must not be later than end_time")
    if turnover and len(codes) == 1:
        from calendar import monthrange

        year = start.year + 40
        if end.year >= year and end > start.replace(year=year, day=min(start.day, monthrange(year, start.month)[1])):
            raise HTTPException(status_code=422, detail="single-code turnover window must be at most 40 years")
    elif len(codes) * ((end - start).days + 1) > 36500:
        raise HTTPException(status_code=422, detail="query budget exceeds 36500 code-days")


@router.get("/etf/info")
async def get_etf_info_ext(code: str):
    """获取 ETF 申赎清单与实时 IOPV。"""
    deadline = _extended_deadline()
    _check_market_args([code])
    data = await _call_extended(deadline, qmt_service.get_etf_info_ext, code)
    if not data or not data.get("found"):
        raise HTTPException(status_code=404, detail=f"ETF not found: {code}")
    return data


@router.get("/industry/stock")
async def get_industry_of_stock(code: str, standard: str = "SW"):
    """按行业分类标准（默认 SW 申万）查询个股所属行业。"""
    deadline = _extended_deadline()
    _check_market_args([code])
    standard = standard.strip().upper()
    if standard not in ("SW", "CSRC"):
        raise HTTPException(status_code=422, detail="standard must be SW or CSRC")
    data = await _call_extended(deadline, qmt_service.get_industry_of_stock, code, standard)
    if data.get("found") is False:
        raise HTTPException(404, "Instrument not found")
    return data


@router.get("/industry/members")
async def get_industry_members(industry: str):
    """查询指定行业（如 SW1银行）成分股列表。"""
    deadline = _extended_deadline()
    _check_extension_name("industry", industry)
    if not industry.strip():
        raise HTTPException(status_code=422, detail="industry is required")
    return await _call_extended(deadline, qmt_service.get_industry_members, industry.strip())


@router.get("/sectors/tree")
async def get_sectors_tree(sector: str = ""):
    """查询大 QMT 完整板块目录树（空串返回 13 个一级分类）。"""
    deadline = _extended_deadline()
    _check_extension_name("sector", sector)
    return await _call_extended(deadline, qmt_service.get_sector_tree, sector.strip())


@router.get("/index/weight")
async def get_index_weight(index_code: str, stock_code: str):
    """查询个股在指数中的当前权重。"""
    deadline = _extended_deadline()
    _check_market_args([index_code, stock_code])
    data = await _call_extended(deadline, qmt_service.get_index_weight, index_code, stock_code)
    if data.get("found") is False:
        raise HTTPException(404, "Instrument not found")
    return data


@router.get("/turnover_rate")
async def get_turnover_rate(codes: str, start_time: str, end_time: str):
    """查询历史日换手率序列（codes 逗号分隔，最多 50 只）。"""
    deadline = _extended_deadline()
    code_list = _parse_code_csv(codes, 50)
    _check_history_budget(code_list, start_time, end_time, turnover=True)
    return await _call_extended(deadline, qmt_service.get_turnover_rate, code_list, start_time, end_time)


@router.get("/holders/count")
async def get_holders_count(codes: str, start_time: str, end_time: str):
    """查询股东户数历史序列（codes 逗号分隔，最多 20 只）。"""
    deadline = _extended_deadline()
    code_list = _parse_code_csv(codes, 20)
    _check_history_budget(code_list, start_time, end_time)
    return await _call_extended(deadline, qmt_service.get_holders, "count", code_list, start_time, end_time)


@router.get("/holders/top10")
async def get_holders_top10(
    codes: str,
    start_time: str,
    end_time: str,
    holder_type: Literal["holder", "flow_holder"] = "holder",
):
    """查询十大股东 / 十大流通股东（holder_type 仅支持 holder 或 flow_holder）。"""
    deadline = _extended_deadline()
    code_list = _parse_code_csv(codes, 20)
    _check_history_budget(code_list, start_time, end_time)
    return await _call_extended(deadline, qmt_service.get_holders, "top10", code_list, start_time, end_time, holder_type)


@router.get("/options/chain")
async def get_options_chain(undl_code: str, month: str = "", opt_type: str = "", is_his: bool = False):
    """查询期权合约链（传 month=YYYYMM 按到期月查，留空查全部挂牌期权）。"""
    deadline = _extended_deadline()
    _check_market_args([undl_code])
    if month and not re.fullmatch(r"[0-9]{4}(?:0[1-9]|1[0-2])", month):
        raise HTTPException(status_code=422, detail="month must be YYYYMM with a month from 01 to 12")
    opt_type_norm = opt_type.strip().upper()
    if opt_type_norm not in ("", "CALL", "PUT"):
        raise HTTPException(status_code=422, detail="opt_type must be '', CALL or PUT")
    if is_his:
        raise HTTPException(422, "is_his is unsupported for expiry-month queries")
    if not month and opt_type_norm:
        raise HTTPException(422, "month is required to filter by opt_type")
    return await _call_extended(
        deadline,
        qmt_service.get_option_info,
        "chain",
        undl_code=undl_code,
        month=month,
        opt_type=opt_type_norm,
        is_his=is_his,
    )


@router.get("/options/detail")
async def get_options_detail(code: str):
    """查询单个期权合约的 27 项详情、标的代码与隐含波动率。"""
    deadline = _extended_deadline()
    if not re.fullmatch(r"[0-9]{8}\.(SHO|SZO)", code):
        raise HTTPException(status_code=422, detail="code must be an 8-digit SHO or SZO option code")
    data = await _call_extended(deadline, qmt_service.get_option_info, "detail", code=code)
    if not data or not data.get("detail"):
        raise HTTPException(status_code=404, detail=f"Option not found: {code}")
    return data


def _parse_bsm_days(value):
    if type(value) is int:
        return value
    if type(value) is str and re.fullmatch(r"[0-9]{1,5}", value):
        return int(value)
    raise ValueError("days must be a whole number")


@router.get("/options/bsm")
async def get_options_bsm(
    mode: Literal["price", "iv"] = "price",
    opt_type: Literal["C", "P"] = "C",
    target_price: float = 0.0,
    strike_price: float = 0.0,
    risk_free: float = 0.02,
    days: Annotated[int, BeforeValidator(_parse_bsm_days)] = 20,
    sigma: Optional[float] = None,
    opt_price: Optional[float] = None,
    dividend: float = 0.0,
):
    """BSM 期权理论价 / 隐含波动率计算。"""
    deadline = _extended_deadline()
    native_mode = {"price": "bsm_price", "iv": "bsm_iv"}.get(mode)
    params = dict(opt_type=opt_type, target_price=target_price, strike_price=strike_price,
                  risk_free=risk_free, days=days, sigma=sigma, opt_price=opt_price, dividend=dividend)
    try:
        validate_bsm(native_mode, **params)
    except QmtReadInputError as exc:
        raise HTTPException(422, str(exc)) from None
    return await _call_extended(deadline, qmt_service.get_option_info, native_mode, **params)


@router.get("/futures/main")
async def get_futures_main(code: str):
    """查询期货主力合约代码、合约乘数与到期日（如 IF00.IF）。"""
    deadline = _extended_deadline()
    if not re.fullmatch(r"[A-Za-z]{1,4}00\.(IF|SF|DF|ZF|INE|GF)", code):
        raise HTTPException(status_code=422, detail="code must be a continuous main futures code, e.g. IF00.IF")
    data = await _call_extended(deadline, qmt_service.get_future_info, code)
    if not data or not data.get("found"):
        raise HTTPException(status_code=404, detail=f"Futures main contract not available: {code}")
    return data


@router.get("/quote/extended")
async def get_quote_extended(code: str):
    """查询扩展行情与基础信息字段（内外盘、停牌、流通/总股本、昨收、上市日、市场时间、无风险利率）。"""
    deadline = _extended_deadline()
    _check_market_args([code])
    data = await _call_extended(deadline, qmt_service.get_quote_extended, code)
    if not data or not data.get("found"):
        raise HTTPException(status_code=404, detail=f"Instrument not found: {code}")
    return data


@router.get("/history/sector_stocks")
async def get_history_sector_stocks(sector_name: str, date: str):
    """获取指定历史日期的板块成分股。"""
    deadline = _extended_deadline()
    _check_extension_name("sector_name", sector_name)
    sector_name = sector_name.strip()
    if not sector_name:
        raise HTTPException(status_code=422, detail="sector_name is required")
    _check_yyyymmdd("date", date)
    _check_not_future("date", date)
    data = await _call_extended(deadline, qmt_service.get_history_meta, "sector", sector=sector_name, date=date)
    return {"sector": sector_name, "date": date, "stocks": data["stocks"]}


@router.get("/history/st")
async def get_history_st(code: str):
    """预留通道：查询历史 ST 状态（需终端已下载过期合约/ST 数据）。"""
    deadline = _extended_deadline()
    _check_market_args([code])
    return await _call_extended(deadline, qmt_service.get_history_meta, "st", code=code)


@router.get("/history/index_weight")
async def get_history_index_weight(index_code: str):
    """预留通道：查询历史指数权重（需终端已下载历史权重数据）。"""
    deadline = _extended_deadline()
    _check_market_args([index_code])
    return await _call_extended(deadline, qmt_service.get_history_meta, "index_weight", index_code=index_code)


@router.get("/history/contracts")
async def get_history_contracts(market: str = "SHO"):
    """预留通道：查询过期合约列表（需终端已下载过期合约数据）。"""
    deadline = _extended_deadline()
    market = market.strip().upper()
    if market not in ("SHO", "SZO", "IF", "SF", "DF", "ZF", "INE", "GF", "SH", "SZ"):
        raise HTTPException(status_code=422, detail="market must be SHO, SZO, IF, SF, DF, ZF, INE, GF, SH or SZ")
    return await _call_extended(deadline, qmt_service.get_history_meta, "contracts", market=market)


@router.get("/ipo")
async def get_ipo_info_ext(ipo_type: str = ""):
    """预留通道：查询当日新股/新债申购信息（空串/STOCK/BOND）。"""
    deadline = _extended_deadline()
    norm = ipo_type.strip().upper()
    if norm not in ("", "STOCK", "BOND"):
        raise HTTPException(status_code=422, detail="ipo_type must be '', STOCK or BOND")
    return await _call_extended(deadline, qmt_service.get_ipo_info_ext, norm)


# --- 财务报表（QMT 本地 DAT 文件，只读） ---

_financial_store: Optional[FinancialStore] = None
# Two queries run at a time on their own threads (a full-market query peaks near 1 GB) and four more may wait. A place
# is freed when its thread finishes, not when the caller times out or disconnects, so abandoned queries cannot pile up.
_FINANCIAL_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="financial")
_FINANCIAL_PLACES = 6
_FINANCIAL_ADMISSION = asyncio.Semaphore(_FINANCIAL_PLACES)
_FINANCIAL_TIMEOUT = 300


def _financial() -> FinancialStore:
    global _financial_store
    if _financial_store is None:
        _financial_store = FinancialStore(settings.QMT_FINANCIAL_ROOT, settings.QMT_FINANCIAL_CACHE_MB)
    return _financial_store


async def _financial_call(fn, *args, heavy: bool = True):
    """Local file reads with their own pool; light calls (status) use the default pool and skip the queue."""
    async with _limit_concurrency():
        loop = asyncio.get_running_loop()
        if heavy:
            if _FINANCIAL_ADMISSION.locked():
                logger.warning("financial query refused: %d already running or queued", _FINANCIAL_PLACES)
                raise HTTPException(status_code=429, detail="financial queries busy; retry shortly")
            await _FINANCIAL_ADMISSION.acquire()
            future = loop.run_in_executor(_FINANCIAL_EXECUTOR, functools.partial(fn, *args))
            future.add_done_callback(lambda _: _FINANCIAL_ADMISSION.release())
        else:
            future = loop.run_in_executor(None, functools.partial(fn, *args))
        try:
            # shield: a timeout or disconnect must not cancel the future, or its place would be freed too early
            return await asyncio.wait_for(asyncio.shield(future), timeout=_FINANCIAL_TIMEOUT)
        except FinancialQueryError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except FinancialUnavailable as exc:
            logger.warning("financial data unavailable: %s", exc)
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except asyncio.TimeoutError:
            logger.warning("financial query exceeded %ss", _FINANCIAL_TIMEOUT)
            raise HTTPException(status_code=504, detail="financial query timeout")
        except OSError as exc:
            logger.exception("financial file read failed")
            raise HTTPException(status_code=503, detail=f"financial files unreadable: {exc}") from exc


@router.get("/financial/tables")
async def get_financial_tables():
    """Every financial table and field the gateway can serve, with how each field's position was verified."""
    return _financial().describe()


@router.get("/financial/status")
async def get_financial_status():
    """File counts and newest/oldest file times per table (how fresh QMT's last download is)."""
    return await _financial_call(_financial().status, heavy=False)


class FinancialQueryRequest(BaseModel):
    """tables/codes accept a list or the string "all". fields: names (optionally TABLE.field); omitted => every field."""

    codes: list[str] | str
    tables: list[str] | str
    fields: Optional[list[str]] = None
    start_period: str = ""
    end_period: str = ""
    # Only versions announced on or before this day are visible (point-in-time view). Empty => everything stored.
    as_of: str = ""
    # "latest": one row per report period (the newest visible version). "all": every announced version.
    versions: str = "latest"


@router.post("/financial/query")
async def query_financial(request: FinancialQueryRequest):
    def run() -> bytes:
        started = time.time()
        result = _financial().query(
            request.codes, request.tables, request.fields,
            request.start_period, request.end_period, request.as_of, request.versions,
        )
        body = encode_result(result)
        logger.info("financial query tables=%s codes=%s fields=%s versions=%s as_of=%s rows=%d bytes=%d secs=%.1f warnings=%d",
                    ",".join(result["tables"]), request.codes if isinstance(request.codes, str) else len(request.codes),
                    len(request.fields or []), request.versions, request.as_of or "-",
                    sum(len(t["rows"]) for t in result["tables"].values()), len(body), time.time() - started,
                    len(result["warnings"]))
        return body

    return Response(await _financial_call(run), media_type="application/json")


class BatchMarketDataRequest(BaseModel):
    """批量行情请求体。

    支持一次查询多只证券、多字段、多时间点，是服务端对
    `xtdata.get_market_data()` 的批量包装。
    """

    stock_list: list[str]
    field_list: Optional[list[str]] = None  # None 表示由服务端选择默认字段集
    period: str = "1d"
    start_time: str = ""
    end_time: str = ""
    count: int = -1
    dividend_type: str = "front"
    fill_data: bool = True
    # 分钟线只有终端下载过的标的才查得到。首次对一批新标的取分钟线时打开它
    # 预热一次（每只 5~13 秒，别在常规轮询里开）。
    download: bool = False
    # None retains the backend default; explicit True/False must not be lost.
    subscribe: Optional[bool] = None


@router.post("/market_data/batch")
async def get_market_data_batch(request: BatchMarketDataRequest):
    """批量获取行情，返回更适合 JSON 消费的结构。"""
    _check_market_args(request.stock_list, request.start_time)
    _check_hk_unadjusted(request.stock_list, request.dividend_type)

    options = {} if request.subscribe is None else {"subscribe": request.subscribe}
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
        request.download,
        **options,
    )


@router.post("/data/download")
async def download_history_data(stock_code: str, period: str = "1d", start_time: str = "", end_time: str = ""):
    """显式触发历史数据下载。

    这里复用了 `get_market_data()` 的内部下载逻辑，
    只是把 `download=True` 固定打开，用于先下载再让其他流程消费。
    """

    _check_market_args([stock_code], start_time)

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


_SCOPED_ORDER_EVENTS = ("ORDER_UPDATE", "TRADE_REPORT", "CORE_EXEC_HINT", "ORDER_ERROR", "CANCEL_ERROR")


def event_for_strategy(ledger: SharedAccountLedger, strategy_id: str, event: dict) -> bool:
    """A strategy's own stream: its orders' events (matched by the remark it created) and service-level errors.

    Account-wide facts (ASSET_UPDATE: the whole account's cash) and other strategies' orders are never forwarded."""
    kind = event.get("type")
    if kind == "ERROR":
        return True
    if kind not in _SCOPED_ORDER_EVENTS:
        return False
    data = event.get("data")
    return isinstance(data, dict) and ledger.owns_order_remark(strategy_id, str(data.get("order_remark") or ""))


@router.websocket("/strategy-accounts/{strategy_id}/ws")
async def strategy_websocket(websocket: WebSocket, strategy_id: str):
    """Per-strategy event stream: only this strategy's order/trade events. Token in the x-strategy-token header."""
    try:
        ledger = _authorized_ledger(strategy_id, websocket.headers.get("x-strategy-token"))
    except HTTPException:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    hub = qmt_service.events
    subscriber = hub.subscribe()
    ops_activity.ws_opened(strategy_id)

    async def forward_events():
        while True:
            event = await subscriber.get()
            if await asyncio.to_thread(event_for_strategy, ledger, strategy_id, event):
                await websocket.send_json(event)

    async def wait_for_disconnect():
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return

    tasks = [asyncio.create_task(wait_for_disconnect()), asyncio.create_task(forward_events())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except Exception:
        logger.info("strategy WebSocket closed", exc_info=logger.isEnabledFor(logging.DEBUG))
    finally:
        for task in tasks:
            task.cancel()
        hub.unsubscribe(subscriber)
        ops_activity.ws_closed(strategy_id)


@router.websocket("/ws/events")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket 事件流接口。

    每个连接向 `qmt_service.events` 登记一个独立订阅者，各自拿到**全量**事件。

    之前是所有连接共用一条 `queue.Queue`、各自 `get_nowait()`：一个事件被谁取到
    就归谁，第二个客户端连上来就开始随机丢回报，而且毫无征兆。同时那条队列无界，
    没有客户端时事件会一直堆积。

    这里 `await sub.get()` 是真正的挂起等待，不再每 10ms 空转一次。
    """

    if settings.SHARED_ACCOUNT_MODE == "enforced" and not settings.WS_GLOBAL_EVENTS_ENABLED:
        await websocket.close(code=1008)      # account-wide stream refused; use /strategy-accounts/{id}/ws
        return
    await websocket.accept()
    hub = qmt_service.events
    subscriber = hub.subscribe()

    async def forward_events():
        while True:
            event = await subscriber.get()
            await websocket.send_json(event)

    async def wait_for_disconnect():
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return

    # Receiving must stay active even when there are no events, or when sending
    # is blocked by a slow peer. Neither branch needs a polling timer.
    tasks = [asyncio.create_task(wait_for_disconnect()), asyncio.create_task(forward_events())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except WebSocketDisconnect:
        logger.info("WebSocket client disconnected")
    except Exception:
        # 客户端半途消失时，send_json 抛的不一定是 WebSocketDisconnect。
        # 无论哪种都必须走到 finally 把订阅者摘掉，否则每断一次就泄漏一条队列，
        # 而回调线程还会一直往里投递。
        logger.info("WebSocket connection closed", exc_info=logger.isEnabledFor(logging.DEBUG))
    finally:
        hub.unsubscribe(subscriber)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
