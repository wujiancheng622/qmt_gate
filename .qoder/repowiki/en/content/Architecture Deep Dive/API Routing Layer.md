# API Routing Layer

<cite>
**Referenced Files in This Document**
- [main.py](file://src/qmt_bridge/main.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [client_usage.py](file://examples/client_usage.py)
- [README.md](file://README.md)
</cite>

## Table of Contents
1. [Introduction](#introduction)
2. [Project Structure](#project-structure)
3. [Core Components](#core-components)
4. [Architecture Overview](#architecture-overview)
5. [Detailed Component Analysis](#detailed-component-analysis)
6. [Dependency Analysis](#dependency-analysis)
7. [Performance Considerations](#performance-considerations)
8. [Security and Validation](#security-and-validation)
9. [WebSocket Event Flow](#websocket-event-flow)
10. [Troubleshooting Guide](#troubleshooting-guide)
11. [Conclusion](#conclusion)

## Introduction
This document describes the FastAPI routing layer that exposes REST APIs and WebSocket endpoints for interacting with the QMT terminal via a bridge service. It explains how HTTP and WebSocket requests flow through validation, concurrency control, timeout protection, and delegation to the QMTService. It also documents endpoint design patterns, request/response schemas, error handling strategies, rate limiting approaches, real-time event broadcasting, security considerations, input validation using Pydantic models, and logging strategies for audit trails and debugging.

## Project Structure
The project is organized into clear layers:
- Application entrypoint and lifecycle management
- API router defining HTTP and WebSocket endpoints
- Service layer wrapping QMT/xtquant calls
- Pydantic schemas defining request/response contracts
- Centralized configuration and logging
- SDK providing a client wrapper over the HTTP/WebSocket surface

```mermaid
graph TB
Client["HTTP / WebSocket Clients"] --> Router["FastAPI Router<br/>REST + WebSocket"]
Router --> Middleware["Trace ID + Timing Middleware"]
Router --> Service["QMTService (Singleton)<br/>Ordering, Market Data, Events"]
Service --> QMT["QMT Terminal / xtquant"]
Router --> Schemas["Pydantic Models<br/>Request/Response Contracts"]
Router --> Config["Settings<br/>Timeouts, Limits, Flags"]
```

**Diagram sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [api.py:31-102](file://src/qmt_bridge/app/routers/api.py#L31-L102)
- [qmt_handler.py:35-75](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L75)
- [models.py:43-92](file://src/qmt_bridge/app/schemas/models.py#L43-L92)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

**Section sources**
- [main.py:1-121](file://src/qmt_bridge/main.py#L1-L121)
- [api.py:1-377](file://src/qmt_bridge/app/routers/api.py#L1-L377)
- [qmt_handler.py:1-759](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L759)
- [models.py:1-92](file://src/qmt_bridge/app/schemas/models.py#L1-L92)
- [config.py:1-180](file://src/qmt_bridge/app/core/config.py#L1-L180)

## Core Components
- FastAPI application and lifespan: initializes QMT connection with timeouts and graceful shutdown; mounts routers under /api/v1; adds trace headers and health check.
- API router: defines all REST endpoints and one WebSocket endpoint; enforces concurrency limits and per-operation/API timeouts; maps exceptions to HTTP status codes.
- QMTService: singleton managing QMT connection, trading operations, market data retrieval, callbacks, and reconnection logic; pushes events to a thread-safe queue consumed by WebSocket.
- Pydantic models: define OrderRequest, OrderResponse, Direction, AssetResponse, Position, EventType, EventMessage used across routes and SDK.
- Configuration: centralized settings for host/port, trading flags, timeouts, retries, logging, and concurrency limits; validates critical values at startup.

**Section sources**
- [main.py:30-103](file://src/qmt_bridge/main.py#L30-L103)
- [api.py:31-102](file://src/qmt_bridge/app/routers/api.py#L31-L102)
- [qmt_handler.py:35-101](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L101)
- [models.py:17-92](file://src/qmt_bridge/app/schemas/models.py#L17-L92)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

## Architecture Overview
The routing layer sits between external clients and the QMT terminal. It provides a stable HTTP/WebSocket surface while protecting the underlying terminal from overload and ensuring consistent error handling and observability.

```mermaid
sequenceDiagram
participant C as "Client"
participant F as "FastAPI App"
participant R as "Router"
participant L as "Concurrency Limiter"
participant T as "Timeout Wrapper"
participant S as "QMTService"
participant Q as "QMT Terminal"
C->>F : HTTP Request
F->>R : Route Handler
R->>L : Acquire Semaphore (short wait)
alt Concurrency OK
L-->>R : Proceed
R->>T : Wrap call(fn, args)
T->>S : Execute in thread pool
S->>Q : Call xtquant/QMT
Q-->>S : Result or Error
S-->>T : Return value or raise
T-->>R : Return or map to HTTPException
R-->>C : JSON Response
else Too many concurrent requests
L-->>R : TimeoutError
R-->>C : 429 Too Many Requests
end
```

**Diagram sources**
- [api.py:31-102](file://src/qmt_bridge/app/routers/api.py#L31-L102)
- [main.py:70-86](file://src/qmt_bridge/main.py#L70-L86)
- [qmt_handler.py:76-101](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L101)

## Detailed Component Analysis

### HTTP Endpoints and Request Flow
- POST /api/v1/orders: Submit an order after checking TRADING_ENABLED; returns OrderResponse.
- GET /api/v1/assets: Returns cash, market_value, total_asset.
- GET /api/v1/positions: Returns positions list.
- GET /api/v1/market_data: Single stock K-line/tick-like bars.
- GET /api/v1/tick: Latest tick for a stock.
- GET /api/v1/sectors: Sector list.
- GET /api/v1/sector_stocks: Stocks in a sector.
- GET /api/v1/instrument: Instrument details.
- GET /api/v1/trading_calendar: Calendar with market and date range validation.
- DELETE /api/v1/orders/{order_id}: Cancel order.
- GET /api/v1/orders: Query orders.
- GET /api/v1/trades: Query trades.
- GET /api/v1/financial: Financial data for a stock.
- GET /api/v1/dividends: Dividend factors.
- POST /api/v1/subscribe/whole_quote: Subscribe whole quote markets.
- POST /api/v1/market_data/batch: Batch market data.
- POST /api/v1/data/download: Trigger history download.

All endpoints are wrapped by:
- Concurrency limiter: short-wait semaphore to avoid queuing indefinitely; returns 429 when saturated.
- Operation timeout: wraps each QMT call with a configurable timeout; returns 504 on timeout.
- API-level timeout: wraps entire route execution; returns 504 if exceeded.
- Exception mapping: converts runtime errors like “not connected” to 503; other errors to 500; preserves HTTPExceptions.

```mermaid
flowchart TD
Start(["Route Entry"]) --> CheckTrading{"POST /orders?<br/>TRADING_ENABLED?"}
CheckTrading --> |No| Deny["403 Forbidden"]
CheckTrading --> |Yes| Limit["Acquire Semaphore<br/>short wait"]
Limit --> |Timeout| RateLimit["429 Too Many Requests"]
Limit --> |OK| Exec["Execute QMT call in thread"]
Exec --> OpTimeout{"Operation Timeout?"}
OpTimeout --> |Yes| OpFail["504 Gateway Timeout"]
OpTimeout --> |No| MapErr{"RuntimeError 'not connected'?"}
MapErr --> |Yes| Unavail["503 Service Unavailable"]
MapErr --> |No| Success["Return JSON"]
```

**Diagram sources**
- [api.py:31-102](file://src/qmt_bridge/app/routers/api.py#L31-L102)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [api.py:192-239](file://src/qmt_bridge/app/routers/api.py#L192-L239)

**Section sources**
- [api.py:105-349](file://src/qmt_bridge/app/routers/api.py#L105-L349)

### WebSocket Endpoint
- GET /api/v1/ws/events: Accepts WebSocket connections and continuously reads from QMTService.queue, sending events to clients. Uses a small sleep to avoid busy polling.

Event types include ORDER_UPDATE, TRADE_REPORT, ASSET_UPDATE, ERROR, INFO, etc., produced by QMTService callbacks.

```mermaid
sequenceDiagram
participant WS as "WebSocket Client"
participant Router as "WS Route"
participant Q as "QMTService.queue"
participant CB as "QMT Callbacks"
WS->>Router : Connect /ws/events
Router->>WS : accept()
loop Poll Queue
Router->>Q : get_nowait()
alt Event available
Q-->>Router : event
Router-->>WS : send_json(event)
else No event
Router->>Router : sleep(0.01)
end
end
Note over CB,Q : QMT callbacks push events into queue
```

**Diagram sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)

**Section sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)

### QMTService Responsibilities
- Connection lifecycle: start(), stop(), connected flag, subscribe account.
- Trading: submit_order(), cancel_order(), query_orders(), query_trades().
- Market data: get_market_data(), get_tick_data(), get_sector_list(), get_stock_list_in_sector(), get_instrument_detail(), get_trading_calendar(), get_financial_data(), get_divid_factors(), get_market_data_ex(), subscribe_whole_quote().
- Callbacks: on_stock_order, on_stock_trade, on_stock_asset, on_order_error, on_cancel_error, on_disconnected.
- Reconnect: background thread attempts reconnect every 5 seconds; resubscribes and syncs missed orders/trades.

```mermaid
classDiagram
class QMTService {
+start()
+stop()
+submit_order(order) int
+cancel_order(order_id) int
+get_assets()
+get_positions() List[Dict]
+get_market_data(...)
+get_tick_data(stock_code)
+get_sector_list()
+get_stock_list_in_sector(sector_name)
+get_instrument_detail(stock_code)
+get_trading_calendar(market,start,end)
+get_financial_data(stock_code)
+get_divid_factors(stock_code)
+get_market_data_ex(...)
+subscribe_whole_quote(markets)
+on_stock_order(order)
+on_stock_trade(trade)
+on_stock_asset(asset)
+on_order_error(error)
+on_cancel_error(error)
+on_disconnected()
}
```

**Diagram sources**
- [qmt_handler.py:35-759](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L759)

**Section sources**
- [qmt_handler.py:76-101](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L101)
- [qmt_handler.py:102-486](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L486)
- [qmt_handler.py:489-759](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L759)

### Request/Response Schemas
- OrderRequest: stock_code, volume, price, strategy_id, order_remark, direction (BUY=23, SELL=24).
- OrderResponse: order_id, message.
- AssetResponse: cash, market_value, total_asset.
- Position: stock_code, volume, can_use_volume, open_price, market_value.
- EventType: ORDER_UPDATE, TRADE_REPORT, ERROR.
- EventMessage: type, timestamp, data.

These models enforce input validation and provide consistent response shapes across routes and SDK.

**Section sources**
- [models.py:17-92](file://src/qmt_bridge/app/schemas/models.py#L17-L92)

### Configuration and Timeouts
Key settings:
- ACCOUNT_ID, MINI_QMT_PATH, HOST, PORT
- TRADING_ENABLED (default False)
- QMT_CONNECT_TIMEOUT, QMT_OPERATION_TIMEOUT, API_REQUEST_TIMEOUT
- MAX_CONCURRENT_REQUESTS
- LOG_LEVEL, LOG_DIR, LOG_TO_FILE
- Retry-related: MAX_RETRY_ATTEMPTS, RETRY_DELAY

Validation ensures positive timeouts and sane limits; logs masked account info and key flags at startup.

**Section sources**
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

## Dependency Analysis
The routing layer depends on:
- FastAPI for HTTP/WebSocket handling
- Pydantic for schema validation
- asyncio for concurrency control and timeouts
- QMTService singleton for business logic and terminal interaction
- Settings for runtime configuration

```mermaid
graph LR
Main["main.py"] --> Router["app/routers/api.py"]
Router --> Schemas["app/schemas/models.py"]
Router --> Service["app/services/qmt_handler.py"]
Router --> Config["app/core/config.py"]
Service --> QMT["QMT Terminal / xtquant"]
```

**Diagram sources**
- [main.py:21-67](file://src/qmt_bridge/main.py#L21-L67)
- [api.py:22-27](file://src/qmt_bridge/app/routers/api.py#L22-L27)
- [qmt_handler.py:20-25](file://src/qmt_bridge/app/services/qmt_handler.py#L20-L25)
- [config.py:14-36](file://src/qmt_bridge/app/core/config.py#L14-L36)

**Section sources**
- [main.py:21-67](file://src/qmt_bridge/main.py#L21-L67)
- [api.py:22-27](file://src/qmt_bridge/app/routers/api.py#L22-L27)
- [qmt_handler.py:20-25](file://src/qmt_bridge/app/services/qmt_handler.py#L20-L25)
- [config.py:14-36](file://src/qmt_bridge/app/core/config.py#L14-L36)

## Performance Considerations
- Concurrency control: A global asyncio.Semaphore limits concurrent QMT calls to protect the Windows VM and terminal. When saturated, requests receive 429 quickly without long server-side queues.
- Timeouts: Two-layer timeout protection:
  - Per-operation timeout prevents blocking on slow QMT calls.
  - API-level timeout caps total request time including any internal waits.
- Threaded execution: Blocking QMT calls run in a thread pool via asyncio.to_thread to keep the async event loop responsive.
- WebSocket polling: Simple queue.get_nowait with short sleep avoids CPU spikes while maintaining responsiveness.
- Data transformation: Market data conversions from DataFrame-like structures to JSON-friendly lists minimize serialization overhead and ensure compatibility.

[No sources needed since this section provides general guidance derived from analyzed files]

## Security and Validation
- Trading gate: POST /orders checks TRADING_ENABLED before submission to prevent accidental live trading.
- Input validation: All request bodies and parameters validated via Pydantic models and explicit checks (e.g., trading calendar dates and market codes).
- Authentication: The service currently has no built-in authentication; it should be deployed behind access controls (firewall, reverse proxy auth) as noted in documentation.
- Logging: Structured JSON file logging enabled by configuration; console logs remain readable. Trace IDs added to responses for request correlation.

**Section sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [api.py:192-239](file://src/qmt_bridge/app/routers/api.py#L192-L239)
- [config.py:33-51](file://src/qmt_bridge/app/core/config.py#L33-L51)
- [config.py:124-133](file://src/qmt_bridge/app/core/config.py#L124-L133)
- [main.py:70-86](file://src/qmt_bridge/main.py#L70-L86)
- [README.md:73-78](file://README.md#L73-L78)

## WebSocket Event Flow
- QMT callbacks push events into a thread-safe queue.
- The WebSocket route polls the queue and forwards events to connected clients.
- Reconnection logic notifies clients about disconnect/reconnect states and syncs missed orders/trades after recovery.

```mermaid
sequenceDiagram
participant QCB as "QMT Callbacks"
participant QS as "QMTService.queue"
participant WSR as "WebSocket Route"
participant CL as "Clients"
QCB->>QS : put(event)
loop For each connected client
WSR->>QS : get_nowait()
alt Event present
QS-->>WSR : event
WSR-->>CL : send_json(event)
else Empty
WSR->>WSR : sleep(0.01)
end
end
```

**Diagram sources**
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

**Section sources**
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

## Troubleshooting Guide
Common issues and resolutions:
- 429 Too Many Requests: Indicates concurrency limit reached; reduce client load or increase MAX_CONCURRENT_REQUESTS.
- 504 Gateway Timeout: QMT operation or API request timed out; investigate terminal responsiveness or adjust timeouts.
- 503 Service Unavailable: QMT not connected or unavailable; check connection status and reconnection logs.
- 403 Forbidden: Trading disabled; set TRADING_ENABLED=true only in authorized environments.
- WebSocket disconnects: Monitor logs for disconnect/reconnect events; verify network stability and QMT terminal availability.

Operational tips:
- Use /health to check connectivity.
- Inspect X-Trace-Id and X-Response-Time-ms headers for request tracing.
- Review structured logs in LOG_DIR/service.log for detailed context.

**Section sources**
- [api.py:31-102](file://src/qmt_bridge/app/routers/api.py#L31-L102)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [config.py:124-133](file://src/qmt_bridge/app/core/config.py#L124-L133)

## Conclusion
The FastAPI routing layer provides a robust, secure, and observable interface to the QMT terminal. It enforces strict concurrency limits and timeouts to protect the backend, uses Pydantic models for reliable validation, and offers both REST and WebSocket interfaces for querying and real-time updates. With centralized configuration, structured logging, and clear error mapping, it supports safe deployment in controlled environments and integrates cleanly with client SDKs for higher-level usage.

[No sources needed since this section summarizes without analyzing specific files]