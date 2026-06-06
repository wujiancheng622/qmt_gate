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
    # Startup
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
    # Shutdown
    try:
        await asyncio.to_thread(qmt_service.stop)
    except Exception:
        logger.exception("Failed to stop QMT Service")

app = FastAPI(title="QMT HTTP Bridge", lifespan=lifespan)

app.include_router(api.router, prefix="/api/v1")

@app.middleware("http")
async def add_trace_id_and_timing(request: Request, call_next):
    trace_id = str(uuid.uuid4())
    start = time.time()
    response = await call_next(request)
    duration_ms = int((time.time() - start) * 1000)
    response.headers["X-Trace-Id"] = trace_id
    response.headers["X-Response-Time-ms"] = str(duration_ms)
    return response

@app.get("/health")
async def health():
    return {
        "status": "ok",
        "connected": qmt_service.connected,
        "mock_mode": settings.MOCK_MODE
    }

def start():
    """Entry point for the console script 'qmt-bridge'"""
    import uvicorn
    uvicorn.run(app, host=settings.HOST, port=settings.PORT)

if __name__ == "__main__":
    start()
