"""QMT Bridge 服务启动入口。

这个文件负责把整个桥接系统“组装起来”：

1. 创建 FastAPI 应用对象
2. 在应用启动时初始化并连接 `qmt_service`
3. 注册 API 路由前缀
4. 为每个 HTTP 请求附加 trace id 与耗时统计
5. 提供最基础的健康检查接口

可以把它理解为服务端的“应用外壳”。
真正的业务能力在 `app/routers/api.py` 和 `app/services/qmt_handler.py`。
"""

import asyncio
import contextlib
import logging
import time
import uuid

from fastapi import APIRouter, FastAPI, Request

from .app.core.config import settings
from .app.routers import api, ops
from .app.services import ops_activity
from .app.services.qmt_handler import qmt_service

logger = logging.getLogger(__name__)


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    """FastAPI 生命周期管理器。

    启动阶段：
    - 在后台线程中启动 `qmt_service`
    - 用连接超时保护启动过程，防止 QMT 长时间无响应导致整个 API 卡死

    关闭阶段：
    - 尝试优雅停止 `qmt_service`

    这里不直接依赖请求流量，而是负责整个应用级别的资源生命周期。
    """

    # Startup: 服务刚启动时先尝试连接底层 QMT。
    try:
        await asyncio.wait_for(
            asyncio.to_thread(qmt_service.start),
            timeout=settings.QMT_CONNECT_TIMEOUT,
        )
    except asyncio.TimeoutError:
        logger.error("QMT service start timed out (connect_timeout=%ss)", settings.QMT_CONNECT_TIMEOUT)
    except Exception as e:
        logger.exception("Failed to start QMT Service")
    yield
    # Shutdown: FastAPI 准备退出时，顺手关闭底层连接。
    try:
        await asyncio.to_thread(qmt_service.stop)
    except Exception:
        logger.exception("Failed to stop QMT Service")


# 这里创建全局唯一的 FastAPI 应用对象。
# 所有路由、中间件、健康检查都挂在这个 app 上。
app = FastAPI(title="QMT HTTP Bridge", lifespan=lifespan)

# 统一给所有业务接口加上 `/api/v1` 前缀，方便后续版本化管理。
# market 角色（研发/回测，端口 8002）只开放通用行情查询，不含账户、委托、下单。
_MARKET_PATHS = frozenset((
    "/market_data", "/market_data/batch", "/tick", "/sectors", "/sector_stocks",
    "/instrument", "/trading_calendar", "/trading_dates", "/dividends", "/data/download",
    "/financial/tables", "/financial/status", "/financial/query",
))
_EXTENDED_MARKET_PATHS = frozenset((
    "/etf/info", "/industry/stock", "/industry/members", "/sectors/tree",
    "/index/weight", "/turnover_rate", "/holders/count", "/holders/top10",
    "/options/chain", "/options/detail", "/options/bsm", "/futures/main",
    "/quote/extended", "/history/st", "/history/index_weight",
    "/history/contracts", "/history/sector_stocks", "/ipo",
))
if settings.QMT_ROLE == "market":
    market_router = APIRouter()
    market_router.routes.extend(r for r in api.router.routes if getattr(r, "path", None) in (_MARKET_PATHS | _EXTENDED_MARKET_PATHS))
    app.include_router(market_router, prefix="/api/v1")
else:
    full_router = APIRouter()
    full_router.routes.extend(r for r in api.router.routes if getattr(r, "path", None) not in _EXTENDED_MARKET_PATHS)
    app.include_router(full_router, prefix="/api/v1")
    if settings.SHARED_ACCOUNT_MODE != "off":
        # Read-only operator page (/ops/): GET only, local only, ledger opened mode=ro.
        app.include_router(ops.router, prefix="/api/v1/ops")
        app.include_router(ops.page_router)


@app.middleware("http")
async def add_trace_id_and_timing(request: Request, call_next):
    """为每个 HTTP 请求补充追踪信息。

    做两件事：

    1. 生成唯一 trace id，便于把请求日志串起来
    2. 统计整个请求耗时，并写入响应头，方便排查慢请求
    """

    trace_id = str(uuid.uuid4())
    start = time.time()
    response = await call_next(request)
    duration_ms = int((time.time() - start) * 1000)
    response.headers["X-Trace-Id"] = trace_id
    response.headers["X-Response-Time-ms"] = str(duration_ms)
    try:
        ops_activity.record_http(request.url.path, request.method, response.status_code,
                                 settings.SHARED_ACCOUNT_TOKENS)
    except Exception:
        logger.debug("ops activity not recorded", exc_info=True)
    return response


@app.get("/health")
async def health():
    """最小健康检查接口。

    字段说明：

    - `connected`: 后端 QMT 桥当前是否可达
    - `last_ping_at`: 最近一次 ping 成功的 Unix 秒（从未成功过则为 `None`）
    - `stale_seconds`: 距上次 ping 成功过了多久

    `connected` 由后台心跳维护（间隔 `HEALTH_CHECK_INTERVAL`，默认 30 秒），
    所以它最长会落后一个心跳周期。看门狗这类调用方如果需要更严的判据，应该结合
    `stale_seconds` 一起判断，而不是只看 `connected`。

    这里刻意**不**每次请求都去 ping：一次 ping 要经 RPC 走到大 QMT 的策略主线程，
    实测约 90ms，健康检查通常调用频繁，不该为此持续占用那条线程。
    """

    from .bridge_identity import deployment_version_fields
    last_ping = qmt_service.last_ping_at or 0.0
    return {
        "status": "ok",
        "backend": settings.QMT_BACKEND,
        "role": settings.QMT_ROLE,
        "connected": qmt_service.connected,
        "last_ping_at": last_ping or None,
        "stale_seconds": round(time.time() - last_ping, 3) if last_ping else None,
        "client_bridge_version": getattr(qmt_service, "client_bridge_version", None),
        "client_bridge_source_commit": getattr(qmt_service, "client_bridge_source_commit", None),
        "client_manifest_id": getattr(qmt_service, "client_manifest_id", None),
        "client_redis_version": getattr(qmt_service, "client_redis_version", None),
        "server_bridge_version": getattr(qmt_service, "server_bridge_version", None),
        "server_bridge_source_commit": getattr(qmt_service, "server_bridge_source_commit", None),
        "server_manifest_id": getattr(qmt_service, "server_manifest_id", None),
        "server_package_dir": getattr(qmt_service, "server_package_dir", None),
        "server_rpc_revision": getattr(qmt_service, "server_rpc_revision", None),
        **deployment_version_fields(qmt_service),
        "bridge_version_match": getattr(qmt_service, "bridge_version_match", False),
        "write_ready": getattr(qmt_service, "write_ready", False),
        "simulation_order_replacement_enabled": settings.simulation_order_replacement_enabled,
        "real_policy_order_replacement_enabled": settings.real_policy_order_replacement_enabled,
        "simulation_replacement_rollover_version": 1 if settings.simulation_order_replacement_enabled else None,
        "write_block_reason": getattr(qmt_service, "write_block_reason", "unknown"),
        "broker_account_status": getattr(qmt_service, "last_account_status", None),
    }


def start():
    """控制台脚本入口。

    `pyproject.toml` 里把命令行 `qmt-bridge` 绑定到了这里，
    所以不管是命令行启动还是 `python -m qmt_bridge.main`，
    最终都会走到这个函数。
    """

    import uvicorn

    uvicorn.run(app, host=settings.HOST, port=settings.PORT)


if __name__ == "__main__":
    start()
