# SDK Design Patterns

<cite>
**Referenced Files in This Document**
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [client_usage.py](file://examples/client_usage.py)
- [sdk_guide.md](file://docs/guides/sdk_guide.md)
- [README.md](file://README.md)
- [verify_suite.py](file://tests/integration/verify_suite.py)
</cite>

## Table of Contents
1. Introduction
2. Project Structure
3. Core Components
4. Architecture Overview
5. Detailed Component Analysis
6. Dependency Analysis
7. Performance Considerations
8. Troubleshooting Guide
9. Conclusion
10. Appendices

## Introduction
This document explains the Python SDK design and implementation patterns for connecting to the QMT Gate service. The SDK provides an async client built on aiohttp that offers non-blocking HTTP and WebSocket communication with the QMT Bridge service. It documents retry behavior, event-driven interfaces for real-time market data and trading events, helper methods for common trading operations, configuration management, and best practices for integration with trading strategies.

The system architecture separates concerns into:
- SDK client: HTTP and WebSocket client with retries and event callbacks
- API layer: FastAPI routes exposing REST and WebSocket endpoints
- Service layer: Adapter to QMT/xtquant with connection lifecycle and event queueing
- Configuration: Centralized settings and environment-based initialization

[No sources needed since this section summarizes without analyzing specific files]

## Project Structure
The repository organizes code by feature and layer:
- src/qmt_bridge/sdk.py: Async SDK client (HTTP + WebSocket)
- src/qmt_bridge/app/: Server-side components (FastAPI router, services, schemas, config)
- examples/client_usage.py: Usage examples demonstrating SDK features
- docs/guides/sdk_guide.md: SDK usage guide and best practices
- tests/integration/verify_suite.py: Integration tests covering core flows

```mermaid
graph TB
Client["Python SDK Client<br/>aiohttp HTTP + WebSocket"]
API["FastAPI Router<br/>REST + WebSocket"]
Service["QMT Handler<br/>XtQuant adapter"]
Config["Settings<br/>Environment config"]
Models["Pydantic Models<br/>OrderRequest, Position, etc."]
Client --> API
API --> Service
API --> Models
Service --> Config
```

**Diagram sources**
- [sdk.py:62-137](file://src/qmt_bridge/sdk.py#L62-L137)
- [api.py:102-377](file://src/qmt_bridge/app/routers/api.py#L102-L377)
- [qmt_handler.py:35-127](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L127)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [models.py:43-92](file://src/qmt_bridge/app/schemas/models.py#L43-L92)

**Section sources**
- [README.md:1-78](file://README.md#L1-L78)
- [sdk.py:1-12](file://src/qmt_bridge/sdk.py#L1-L12)

## Core Components
- QMTClientConfig: Typed configuration for host, port, timeouts, retries, and delay.
- QMTClient: Async client providing HTTP methods (assets, positions, orders, market data) and WebSocket event listening with user callbacks.
- Pydantic models: OrderRequest, OrderResponse, AssetResponse, Position, EventType, EventMessage define the contract between SDK and server.
- FastAPI router: Exposes REST endpoints and a WebSocket endpoint for event streaming; enforces concurrency limits and timeouts.
- QMTService: Singleton adapter to xtquant with connection lifecycle, order/trade queries, market data retrieval, and event queueing.
- Settings: Centralized configuration loader with validation and logging setup.

Key responsibilities:
- SDK abstracts URL construction, request/response parsing, and retry logic.
- Router protects underlying QMT calls with concurrency control and timeout wrappers.
- Service handles QMT connectivity, callback registration, and event queuing.
- Config ensures safe defaults and validates critical parameters at startup.

**Section sources**
- [sdk.py:37-81](file://src/qmt_bridge/sdk.py#L37-L81)
- [models.py:43-92](file://src/qmt_bridge/app/schemas/models.py#L43-L92)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [qmt_handler.py:35-127](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L127)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

## Architecture Overview
The SDK communicates with the QMT Bridge via HTTP and WebSocket:
- HTTP requests are wrapped with retry logic and JSON parsing.
- WebSocket connects to /ws/events and dispatches events to registered callbacks.
- The server enforces concurrency limits and maps errors to appropriate HTTP status codes.
- The service manages QMT connections, subscribes to account events, and queues them for WebSocket clients.

```mermaid
sequenceDiagram
participant App as "Strategy App"
participant SDK as "QMTClient"
participant API as "FastAPI Router"
participant Svc as "QMTService"
participant QMT as "XtQuant/QMT"
App->>SDK : submit_order(order)
SDK->>API : POST /api/v1/orders (JSON)
API->>API : _call_api() timeout + semaphore
API->>Svc : submit_order(order)
Svc->>QMT : order_stock(...)
QMT-->>Svc : order_id or error
Svc-->>API : result
API-->>SDK : {order_id}
SDK-->>App : OrderResponse
Note over SDK,API : Retry only on 5xx/network errors
```

**Diagram sources**
- [sdk.py:169-175](file://src/qmt_bridge/sdk.py#L169-L175)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)

```mermaid
sequenceDiagram
participant App as "Strategy App"
participant SDK as "QMTClient"
participant WS as "WebSocket Endpoint"
participant Svc as "QMTService"
App->>SDK : listen_events()
SDK->>WS : ws_connect(ws_url)
loop On message
WS-->>SDK : TEXT event
SDK->>SDK : _handle_event(data)
alt ORDER_UPDATE
SDK->>App : on_order_update(data)
else TRADE_REPORT
SDK->>App : on_trade_report(data)
end
end
```

**Diagram sources**
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)

## Detailed Component Analysis

### QMTClient: Async HTTP and WebSocket Client
- Base URL and WebSocket URL composition from QMTClientConfig.
- Request wrapper with retry for 5xx and network errors; linear backoff using retry_delay.
- Helper methods for assets, positions, orders, market data, sectors, instruments, calendar, financials, dividends, whole quote subscription, and history download.
- buy/sell helpers construct payloads with direction constants and default remarks.
- WebSocket listener runs a long-lived connection, parses messages, and invokes user callbacks for ORDER_UPDATE and TRADE_REPORT. Supports both sync and async callbacks.

Retry mechanism details:
- Attempts limited to max_retries for general requests; order submission uses single attempt to avoid duplicate submissions.
- Retries only on server 5xx, aiohttp.ClientError, or asyncio.TimeoutError.
- Linear backoff: sleep(retry_delay * (attempt + 1)).

Connection pooling:
- Uses aiohttp.ClientSession per request within context managers; sessions are created per call rather than shared across the client lifetime. This avoids session closure issues but does not pool connections across requests. For higher throughput, consider reusing a single ClientSession per process.

Event-driven interface:
- on_order_update and on_trade_report can be set to any callable; if coroutine, awaited automatically.
- listen_events loops until running flag is False; supports heartbeat and graceful reconnect attempts.

```mermaid
flowchart TD
Start(["_request_json_with_retry"]) --> BuildURL["Build full URL"]
BuildURL --> Attempt{"Attempt < max?"}
Attempt --> |Yes| DoRequest["aiohttp.request(method, url)"]
DoRequest --> Parse["Parse JSON payload"]
Parse --> StatusCheck{"status >= 500?"}
StatusCheck --> |Yes| RaiseRetryable["Raise _ServerRetryableError"]
StatusCheck --> |No| ReturnOK["Return (status, payload)"]
RaiseRetryable --> Backoff["sleep(retry_delay * (attempt+1))"]
Backoff --> Attempt
Attempt --> |No| RaiseLast["Raise last error"]
```

**Diagram sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)

**Section sources**
- [sdk.py:62-137](file://src/qmt_bridge/sdk.py#L62-L137)
- [sdk.py:139-421](file://src/qmt_bridge/sdk.py#L139-L421)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

### FastAPI Router: Concurrency Control, Timeouts, Error Mapping
- Global semaphore limits concurrent requests to protect Windows VM and QMT terminal.
- _call_qmt wraps synchronous QMT calls in thread executor with operation timeout.
- _call_api adds API-level timeout and maps runtime errors to HTTP status codes (503 for unavailable, 500 for internal).
- Endpoints expose assets, positions, orders, market data, tick, sectors, instrument info, trading calendar, financials, dividends, whole quote subscription, batch market data, and history download.
- WebSocket endpoint polls a thread-safe queue from QMTService and sends events to connected clients.

```mermaid
flowchart TD
Req["Incoming Request"] --> Limit["_limit_concurrency()"]
Limit --> CallQMT["_call_qmt(fn, args)"]
CallQMT --> TimeoutOp{"Operation timeout?"}
TimeoutOp --> |Yes| Err504["HTTP 504"]
TimeoutOp --> |No| CallAPI["_call_api(fn, args)"]
CallAPI --> TimeoutAPI{"API timeout?"}
TimeoutAPI --> |Yes| Err504
TimeoutAPI --> |No| MapErr["Map RuntimeError -> 503/500"]
MapErr --> Resp["Return JSON response"]
```

**Diagram sources**
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [api.py:105-377](file://src/qmt_bridge/app/routers/api.py#L105-L377)

**Section sources**
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [api.py:105-377](file://src/qmt_bridge/app/routers/api.py#L105-L377)

### QMTService: QMT Adapter and Event Queue
- Singleton pattern ensures one connection context per process.
- Manages XtQuantTrader lifecycle: start, connect, subscribe, stop.
- Provides methods for orders, positions, market data, tick, sectors, instruments, calendar, financials, dividends, whole quote subscription, and batch market data.
- Callbacks route QMT events into a thread-safe queue for WebSocket consumers.
- Reconnect mechanism: background thread periodically attempts reconnection, resubscribes, and syncs missed orders/trades after recovery.

```mermaid
classDiagram
class QMTService {
-account_id : str
-mini_qmt_path : str
-session_id : int
-queue : Queue
-connected : bool
+start()
+stop()
+submit_order(order)
+get_assets()
+get_positions()
+get_market_data(...)
+get_tick_data(...)
+get_sector_list()
+get_stock_list_in_sector(sector_name)
+get_instrument_detail(stock_code)
+get_trading_calendar(market, start_time, end_time)
+cancel_order(order_id)
+query_orders(cancelable_only)
+query_trades()
+get_financial_data(stock_code)
+get_divid_factors(stock_code)
+subscribe_whole_quote(market_list)
+get_market_data_ex(...)
+on_stock_order(order)
+on_stock_trade(trade)
+on_stock_asset(asset)
+on_order_error(order_error)
+on_cancel_error(cancel_error)
+on_disconnected()
-_start_reconnect()
-_stop_reconnect()
-_reconnect_loop()
-_sync_missed_orders()
}
```

**Diagram sources**
- [qmt_handler.py:35-127](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L127)
- [qmt_handler.py:489-759](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L759)

**Section sources**
- [qmt_handler.py:35-127](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L127)
- [qmt_handler.py:489-759](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L759)

### Configuration Management
- QMTClientConfig: Defines host, port, timeout, max_retries, retry_delay for SDK initialization.
- Settings: Loads .env if present, sets defaults, validates critical values, initializes logging, and prints masked account info.
- Environment variables include ACCOUNT_ID, MINI_QMT_PATH, TRADING_ENABLED, PORT, LOG_LEVEL, timeouts, retry settings, and concurrency limits.

Best practices:
- Use environment variables for credentials and sensitive settings.
- Validate inputs early (e.g., market must be SH/SZ, dates must be YYYYMMDD).
- Keep TRADING_ENABLED false in non-production environments.

**Section sources**
- [sdk.py:37-81](file://src/qmt_bridge/sdk.py#L37-L81)
- [config.py:21-179](file://src/qmt_bridge/app/core/config.py#L21-L179)

### Helper Methods for Common Trading Operations
- buy(code, volume, price=0, strategy_id="default", order_remark=""): Constructs order payload with direction BUY and submits via POST /orders.
- sell(code, volume, price=0, strategy_id="default", order_remark=""): Constructs order payload with direction SELL and submits via POST /orders.
- Parameter validation: Direction enum ensures valid values; price=0 indicates market price; volume must be positive (enforced by model).
- Error handling: Non-200 responses raise RuntimeError with server payload; exceptions propagate to caller.

Usage examples demonstrate basic queries, market data retrieval, trading operations, and WebSocket event listening.

**Section sources**
- [sdk.py:374-421](file://src/qmt_bridge/sdk.py#L374-L421)
- [models.py:31-52](file://src/qmt_bridge/app/schemas/models.py#L31-L52)
- [client_usage.py:142-180](file://examples/client_usage.py#L142-L180)

## Dependency Analysis
- SDK depends on aiohttp for HTTP and WebSocket; imports Pydantic models for type safety.
- Router depends on FastAPI, pydantic, and QMTService; uses global semaphore for concurrency control.
- Service depends on xtquant (XtQuantTrader, xtdata) and threading for callbacks and reconnect.
- Config centralizes environment loading and logging; used by router and service.

```mermaid
graph LR
SDK["sdk.py"] --> Models["schemas/models.py"]
SDK --> AIOHTTP["aiohttp"]
API["app/routers/api.py"] --> Models
API --> Service["app/services/qmt_handler.py"]
API --> Config["app/core/config.py"]
Service --> Config
Service --> XTQ["xtquant"]
```

**Diagram sources**
- [sdk.py:14-24](file://src/qmt_bridge/sdk.py#L14-L24)
- [api.py:15-27](file://src/qmt_bridge/app/routers/api.py#L15-L27)
- [qmt_handler.py:14-26](file://src/qmt_bridge/app/services/qmt_handler.py#L14-L26)
- [config.py:14-36](file://src/qmt_bridge/app/core/config.py#L14-L36)

**Section sources**
- [sdk.py:14-24](file://src/qmt_bridge/sdk.py#L14-L24)
- [api.py:15-27](file://src/qmt_bridge/app/routers/api.py#L15-L27)
- [qmt_handler.py:14-26](file://src/qmt_bridge/app/services/qmt_handler.py#L14-L26)
- [config.py:14-36](file://src/qmt_bridge/app/core/config.py#L14-L36)

## Performance Considerations
- Concurrency protection: Router uses a semaphore to limit concurrent QMT calls, preventing overload of Windows VM and QMT terminal.
- Timeouts: Operation-level and API-level timeouts prevent hanging requests; adjust settings based on environment responsiveness.
- Data batching: Use get_market_data_batch to fetch multiple stocks efficiently; split large lists into batches to avoid memory pressure.
- WebSocket efficiency: Long-lived connection reduces overhead; use heartbeat and handle errors gracefully.
- Connection pooling: Current SDK creates a new ClientSession per request; for high-throughput scenarios, consider maintaining a single session per process to reuse TCP connections.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- Trading disabled: Submitting orders returns 403 when TRADING_ENABLED=False; enable only in controlled environments.
- QMT not connected: Requests return 503; ensure service started and connected; monitor logs for connection status.
- Timeout errors: 504 indicates slow QMT operations; increase QMT_OPERATION_TIMEOUT or API_REQUEST_TIMEOUT as needed.
- WebSocket disconnects: Listener reconnects with delay; check network stability and service health.
- Missing data: Market data may require downloading historical data first; use explicit download endpoint or allow auto-download for minute-level periods.

Operational tips:
- Verify server reachability via /health before starting strategies.
- Use integration tests to validate endpoints and responses.
- Log masked account information and key configuration at startup for auditability.

**Section sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [api.py:120-141](file://src/qmt_bridge/app/routers/api.py#L120-L141)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [verify_suite.py:24-33](file://tests/integration/verify_suite.py#L24-L33)

## Conclusion
The QMT Bridge Python SDK provides a robust, async-first interface for interacting with QMT via HTTP and WebSocket. It encapsulates retry logic, event-driven callbacks, and helper methods to simplify trading workflows. The server enforces concurrency limits and timeouts to protect underlying systems, while the service manages QMT connectivity and event propagation. Following the documented configuration and best practices ensures reliable integration with trading strategies.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Best Practices for SDK Usage
- Initialize QMTClientConfig with appropriate timeouts and retries; prefer environment variables for credentials.
- Use helper methods buy/sell for quick operations; otherwise construct OrderRequest for precise control.
- Run WebSocket listeners in separate tasks; handle cancellation and stopping cleanly.
- Batch market data requests and process results incrementally to manage memory.
- Monitor server health and logs; integrate structured logging for observability.

**Section sources**
- [sdk_guide.md:9-33](file://docs/guides/sdk_guide.md#L9-L33)
- [sdk_guide.md:188-264](file://docs/guides/sdk_guide.md#L188-L264)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)