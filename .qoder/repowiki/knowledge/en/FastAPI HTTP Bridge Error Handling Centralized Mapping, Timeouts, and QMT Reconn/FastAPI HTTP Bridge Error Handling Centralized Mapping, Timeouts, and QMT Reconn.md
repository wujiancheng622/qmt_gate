---
kind: error_handling
name: 'FastAPI HTTP Bridge Error Handling: Centralized Mapping, Timeouts, and QMT Reconnect'
category: error_handling
scope:
    - '**'
source_files:
    - src/qmt_bridge/app/routers/api.py
    - src/qmt_bridge/app/services/qmt_handler.py
    - src/qmt_bridge/app/core/config.py
    - src/qmt_bridge/main.py
---

## Overview

The QMT Data Bridge is a FastAPI service that wraps the synchronous QMT/xtquant trading terminal. Error handling is intentionally centralized at the HTTP/routing layer so that business logic in `services/qmt_handler.py` stays free of HTTP concerns, while every external request passes through a uniform error-mapping pipeline.

## Architecture and Conventions

### 1. Layered exception propagation
- **Service layer** (`app/services/qmt_handler.py`): raises plain Python exceptions — mostly `RuntimeError("QMT not connected")`, `RuntimeError("... unavailable")`, or `ImportError` when `xtdata` is missing. It never knows about HTTP status codes.
- **Routing layer** (`app/routers/api.py`): every endpoint calls helpers `_call_qmt()` and `_call_api()` which wrap the actual service call. These helpers are the single place where Python exceptions are mapped to `fastapi.HTTPException` with specific status codes.
- **Application layer** (`main.py`): a lifespan manager wraps startup/shutdown with `asyncio.wait_for(..., timeout=settings.QMT_CONNECT_TIMEOUT)` and logs failures without re-raising, so a bad QMT connection does not crash the whole process.

### 2. Centralized mapping in `_call_api` (api.py)
```python
except HTTPException:
    raise
except asyncio.TimeoutError:
    raise HTTPException(status_code=504, detail="API request timeout")
except RuntimeError as e:
    msg = str(e).lower()
    if "not connected" in msg or "unavailable" in msg:
        raise HTTPException(status_code=503, detail=msg)
    logger.exception("RuntimeError in QMT call")
    raise HTTPException(status_code=500, detail="Internal server error")
except Exception:
    logger.exception("Unhandled exception in QMT call")
    raise HTTPException(status_code=500, detail="Internal server error")
```
This is the de facto contract: unknown runtime errors become 500; connection/unavailability become 503; timeouts become 504; all are logged with full stack traces via `logger.exception`.

### 3. Two-tier timeout protection
- Per-operation timeout via `_call_qmt`: `asyncio.wait_for(asyncio.to_thread(fn), timeout=settings.QMT_OPERATION_TIMEOUT)` → 504 on `asyncio.TimeoutError`.
- Per-request timeout via `_call_api`: outer `asyncio.wait_for(..., timeout=settings.API_REQUEST_TIMEOUT)` → also 504.
- A third guard is concurrency-based: `_limit_concurrency()` uses an `asyncio.Semaphore(settings.MAX_CONCURRENT_REQUESTS)` with a 0.01s wait window; exceeding it raises `HTTPException(429, "Too many concurrent requests")`.

### 4. Validation and configuration errors
- Route-level input validation uses Pydantic models (`OrderRequest`, `WholeQuoteRequest`, `BatchMarketDataRequest`). Invalid payloads produce FastAPI's default 422 responses automatically.
- Business validation inside routes raises explicit 4xx `HTTPException`s (e.g. 403 when `TRADING_ENABLED=False`, 422 for invalid `market` / date strings, 404 for missing orders).
- Startup-time configuration validation in `core/config.py` raises `ValueError` during `Settings.__init__` for required env vars (`ACCOUNT_ID`) and for non-positive timeout/retry values. Because `settings` is created at import time, these failures fail the process early.

### 5. Logging strategy
- `core/config.py` configures `logging.basicConfig(level=logging.INFO)` and adds a JSON-formatted file handler writing to `logs/service.log` using a custom `_JsonLogFormatter` that includes timestamp, level, logger name, message, and optional `exc_info`.
- All unexpected errors in the routing layer are logged with `logger.exception(...)` before being re-raised as HTTP exceptions, ensuring structured error records even when the response is a 500.
- Service-layer callbacks (`on_order_error`, `on_cancel_error`, `on_disconnected`) log warnings/info and push typed events into an in-process queue rather than raising, because they run in QMT callback threads.

### 6. WebSocket error flow
- The `/ws/events` endpoint reads from `qmt_service.queue` (a `queue.Queue` populated by QMT callbacks) and sends JSON events to clients. Disconnection is handled gracefully via `except WebSocketDisconnect: logger.info(...)` — no traceback is raised.
- Operational errors from QMT (order rejection, cancel failure, disconnect) are surfaced to clients as typed event objects (`ORDER_ERROR`, `CANCEL_ERROR`, `ERROR`, `INFO`) rather than HTTP errors.

### 7. No custom exception class hierarchy
There is no dedicated `errors/` package or custom exception base class. Errors are expressed as:
- Built-in exceptions (`ValueError`, `RuntimeError`, `ImportError`, `asyncio.TimeoutError`, `Empty`, `WebSocketDisconnect`).
- `fastapi.HTTPException` instances with explicit `status_code` + `detail`.
- Typed event dicts pushed onto the shared queue for async consumers.

### 8. Middleware
A single HTTP middleware (`add_trace_id_and_timing`) injects `X-Trace-Id` and `X-Response-Time-ms` headers on every response. It does not catch or transform exceptions; it only wraps `call_next` around timing/tracing.

## Key Files
- `src/qmt_bridge/app/routers/api.py` — central error-to-HTTP mapping, timeouts, concurrency limits, route-level validation.
- `src/qmt_bridge/app/services/qmt_handler.py` — service-layer exceptions (`RuntimeError`), QMT callback error handlers, reconnect loop.
- `src/qmt_bridge/app/core/config.py` — startup-time `ValueError` validation, JSON file logging setup.
- `src/qmt_bridge/main.py` — lifespan startup/shutdown error handling, health endpoint.

## Conventions Observed
- Never swallow exceptions silently in the HTTP path; always log with `logger.exception` before returning 500.
- Map domain-specific runtime states to distinct HTTP codes (403 trading disabled, 422 validation, 429 rate-limited, 503 unavailable, 504 timeout, 500 internal).
- Keep service code exception-free of HTTP semantics; let the router decide how to present them.
- Use `asyncio.wait_for` uniformly for both per-call and per-request timeouts instead of ad-hoc timers.
- Surface asynchronous operational errors (QMT order/cancel errors, disconnects) as typed events over WebSocket, not as HTTP responses.