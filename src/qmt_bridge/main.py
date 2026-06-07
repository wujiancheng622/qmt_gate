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

from fastapi import FastAPI, Request

from .app.core.config import settings
from .app.routers import api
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
app.include_router(api.router, prefix="/api/v1")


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
    return response


@app.get("/health")
async def health():
    """最小健康检查接口。

    返回值里最关键的两个字段：

    - `connected`: 当前是否已经连上真实 QMT
    - `mock_mode`: 当前是否处于 Mock 模式

    这两个状态一起看，基本就能快速判断服务当前处于：

    - 真实连接模式
    - 模拟联调模式
    - 启动了但底层未成功连接
    """

    return {
        "status": "ok",
        "connected": qmt_service.connected,
        "mock_mode": settings.MOCK_MODE,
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
