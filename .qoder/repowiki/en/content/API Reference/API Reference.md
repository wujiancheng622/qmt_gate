# API Reference

<cite>
**Referenced Files in This Document**
- [main.py](file://src/qmt_bridge/main.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [client_usage.py](file://examples/client_usage.py)
- [README.md](file://README.md)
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
This document provides comprehensive API documentation for the QMT Gate service, covering all REST endpoints under /api/v1 and the WebSocket interface at /api/v1/ws/events. It details HTTP methods, URL patterns, request/response schemas, authentication considerations, error handling strategies, rate limiting behavior, versioning, real-time event types, client implementation guidelines, and performance optimization tips. The service exposes trading operations (order submission, cancellation, position management), market data access (quotes, historical K-lines, batch queries), and account management endpoints. A Python SDK is provided to simplify client integration.

## Project Structure
The service is a FastAPI application that:
- Exposes REST APIs under /api/v1
- Provides a WebSocket endpoint for real-time events at /api/v1/ws/events
- Wraps QMT/xtquant functionality via an adapter layer
- Enforces concurrency limits and timeouts to protect the underlying QMT terminal
- Offers a health check endpoint at /health

```mermaid
graph TB
Client["Client App"] --> Router["FastAPI Router<br/>/api/v1/*"]
Router --> Handler["QMTService Adapter<br/>Trading & Market Data"]
Handler --> QMT["QMT Terminal<br/>xtquant"]
Router --> WS["WebSocket /api/v1/ws/events"]
WS --> Queue["Event Queue"]
Handler --> Queue
```

**Diagram sources**
- [main.py:62-67](file://src/qmt_bridge/main.py#L62-L67)
- [api.py:102-377](file://src/qmt_bridge/app/routers/api.py#L102-L377)
- [qmt_handler.py:35-759](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L759)

**Section sources**
- [main.py:1-121](file://src/qmt_bridge/main.py#L1-L121)
- [README.md:1-78](file://README.md#L1-L78)

## Core Components
- FastAPI Application: Initializes lifespan, includes routers with /api/v1 prefix, adds middleware for tracing and timing, and exposes /health.
- Router Layer: Defines REST endpoints and WebSocket handler; enforces concurrency limits and unified timeout/error mapping.
- Service Layer: Implements QMT connection lifecycle, trading operations, market data retrieval, and event callbacks into a queue.
- Schemas: Pydantic models for requests/responses and event messages.
- Configuration: Centralized settings for host/port, timeouts, trading enablement, and logging.
- SDK: Async Python client with retry logic, convenience methods, and WebSocket event listener.

**Section sources**
- [main.py:30-103](file://src/qmt_bridge/main.py#L30-L103)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [qmt_handler.py:35-101](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L101)
- [models.py:17-92](file://src/qmt_bridge/app/schemas/models.py#L17-L92)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [sdk.py:37-476](file://src/qmt_bridge/sdk.py#L37-L476)

## Architecture Overview
The system follows a layered architecture:
- Client applications use the Python SDK or direct HTTP/WebSocket calls.
- FastAPI routes handle validation, concurrency control, and error mapping.
- QMTService adapts to xtquant/QMT, manages connections, and pushes events to a queue.
- WebSocket consumers receive real-time order updates, trade reports, asset changes, and errors.

```mermaid
sequenceDiagram
participant C as "Client"
participant R as "FastAPI Router"
participant H as "QMTService"
participant Q as "QMT Terminal"
C->>R : POST /api/v1/orders {OrderRequest}
R->>R : Check TRADING_ENABLED
R->>H : submit_order(OrderRequest)
H->>Q : order_stock(...)
Q-->>H : order_id or error
H-->>R : order_id
R-->>C : OrderResponse {order_id}
```

**Diagram sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)

**Section sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)

## Detailed Component Analysis

### REST API Endpoints (/api/v1)
All endpoints are prefixed with /api/v1 unless otherwise noted. Authentication is not enforced by default; operate within a controlled private network.

- Health Check
  - GET /health
  - Response: { status: "ok", connected: boolean }
  - Purpose: Verify service readiness and QMT connectivity.

- Trading Operations
  - POST /api/v1/orders
    - Request: OrderRequest { stock_code, volume, price, strategy_id, order_remark, direction }
    - Response: OrderResponse { order_id, message? }
    - Notes: Requires TRADING_ENABLED=true; price=0 implies market peer price first.
  - DELETE /api/v1/orders/{order_id}
    - Response: { status: "cancelled", order_id, result_code }
  - GET /api/v1/orders?cancelable_only={bool}
    - Response: { orders: [...] }
  - GET /api/v1/trades
    - Response: { trades: [...] }

- Account Management
  - GET /api/v1/assets
    - Response: { cash, market_value, total_asset }
  - GET /api/v1/positions
    - Response: { positions: [...] }

- Market Data Access
  - GET /api/v1/market_data?stock_code=&count=&start_time=&end_time=&download=&period=&dividend_type=
    - Response: { stock_code, bars: [{ time, open, high, low, close, volume, amount, settle, open_interest }] }
  - GET /api/v1/tick?stock_code=
    - Response: Latest tick fields from xtdata.
  - POST /api/v1/market_data/batch
    - Request: BatchMarketDataRequest { stock_list, field_list?, period, start_time, end_time, count, dividend_type, fill_data }
    - Response: { stock_code: [bars...] }
  - POST /api/v1/data/download?stock_code=&period=&start_time=&end_time=
    - Response: { status: "download_initiated", stock_code }
  - GET /api/v1/subscribe/whole_quote
    - Request: WholeQuoteRequest { market_list }
    - Response: { status: "subscribed", markets }

- Reference Data
  - GET /api/v1/sectors
    - Response: { sectors: ... }
  - GET /api/v1/sector_stocks?sector_name=
    - Response: { sector, stocks: [...] }
  - GET /api/v1/instrument?stock_code=
    - Response: Instrument detail object
  - GET /api/v1/trading_calendar?market=SH|SZ&start_time=&end_time=
    - Response: { calendar: ["YYYYMMDD", ...] }

- Extended Data
  - GET /api/v1/financial?stock_code=
    - Response: Financial tables per stock (columns, rows, count)
  - GET /api/v1/dividends?stock_code=
    - Response: Dividend factors (columns, rows, index, count)

Authentication
- No built-in authentication; rely on network isolation and deployment controls.

Rate Limiting and Concurrency
- Global semaphore limits concurrent requests to MAX_CONCURRENT_REQUESTS.
- If exceeded, returns 429 Too Many Concurrent Requests.
- Per-operation timeout: QMT_OPERATION_TIMEOUT; overall API request timeout: API_REQUEST_TIMEOUT.

Versioning
- All business endpoints are under /api/v1. Extend future versions by adding new prefixes (e.g., /api/v2).

Error Handling
- 400: Order submission failed or invalid parameters.
- 403: Trading disabled (TRADING_ENABLED=false).
- 404: Order not found or cannot be cancelled.
- 422: Validation errors (e.g., invalid market or date format).
- 429: Too many concurrent requests.
- 503: QMT unavailable or not connected.
- 504: Operation or API request timeout.
- 500: Internal server error.

Common Use Cases
- Submit buy/sell orders using Direction.BUY (23) or Direction.SELL (24).
- Query latest tick and historical K-lines with automatic download for intraday periods.
- Batch retrieve multi-stock K-lines efficiently.
- Monitor order status and trade reports via WebSocket.

Client Implementation Guidelines
- Use the Python SDK for simplified HTTP and WebSocket interactions, including retries and convenience methods.
- For production, configure timeouts and retries appropriately and implement idempotency where necessary.

Performance Optimization Tips
- Prefer batch endpoints for multiple stocks.
- Use appropriate periods and counts to limit payload size.
- Leverage download flags for intraday data when needed.
- Implement client-side caching for reference data (sectors, instruments).

**Section sources**
- [api.py:105-377](file://src/qmt_bridge/app/routers/api.py#L105-L377)
- [models.py:43-92](file://src/qmt_bridge/app/schemas/models.py#L43-L92)
- [qmt_handler.py:129-486](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L486)
- [config.py:107-137](file://src/qmt_bridge/app/core/config.py#L107-L137)

### WebSocket Interface (/api/v1/ws/events)
Connection Handling
- Accepts WebSocket connections and continuously polls a thread-safe queue for events.
- On disconnect, logs and exits gracefully.

Message Format
- Each event is a JSON object with:
  - type: Event type string
  - timestamp: Float timestamp
  - data: Event-specific payload

Event Types
- ORDER_UPDATE: Order status change
  - data: { order_id, status, stock_code, volume, strategy_name, order_remark }
- TRADE_REPORT: Trade execution
  - data: { order_id, stock_code, traded_price, traded_volume, traded_time }
- ASSET_UPDATE: Asset changes
  - data: { account_id, cash, market_value, total_asset }
- ORDER_ERROR: Order rejection
  - data: { order_id, error_id, error_msg, strategy_name, order_remark }
- CANCEL_ERROR: Cancel rejection
  - data: { order_id, order_sysid, error_id, error_msg }
- ERROR: Connection issues
  - data: { message }
- INFO: Reconnection info
  - data: { message, attempts }

Real-Time Interaction Patterns
- Register callbacks for ORDER_UPDATE and TRADE_REPORT in the SDK.
- Handle reconnection events and missed data synchronization automatically after reconnect.

```mermaid
sequenceDiagram
participant WS as "WebSocket Client"
participant R as "Router WS Endpoint"
participant Q as "Event Queue"
participant H as "QMTService Callbacks"
WS->>R : Connect /api/v1/ws/events
loop Poll Queue
R->>Q : get_nowait()
alt Event available
Q-->>R : Event
R-->>WS : send_json(Event)
else Empty
R->>R : sleep(0.01)
end
end
Note over H,Q : QMT callbacks push events to queue
```

**Diagram sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)

**Section sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)
- [models.py:78-92](file://src/qmt_bridge/app/schemas/models.py#L78-L92)

### Data Models and Schemas
- OrderRequest: Fields include stock_code, volume, price, strategy_id, order_remark, direction.
- OrderResponse: Fields include order_id, message.
- AssetResponse: Fields include cash, market_value, total_asset.
- Position: Fields include stock_code, volume, can_use_volume, open_price, market_value.
- EventType: Enumerates ORDER_UPDATE, TRADE_REPORT, ERROR.
- EventMessage: Standard structure for WebSocket events.

**Section sources**
- [models.py:17-92](file://src/qmt_bridge/app/schemas/models.py#L17-L92)

### SDK and Client Usage
- QMTClientConfig: Configures host, port, timeout, retries, and retry delay.
- QMTClient: Async client providing methods for all REST endpoints and WebSocket event listening.
- Convenience methods: buy(), sell(), listen_events().
- Retry Logic: Retries on 5xx and network errors with linear backoff; no retries for order submissions to avoid duplicates.

Example usage demonstrates querying assets, positions, orders, market data, sectors, instrument details, and WebSocket event streaming.

**Section sources**
- [sdk.py:37-476](file://src/qmt_bridge/sdk.py#L37-L476)
- [client_usage.py:1-336](file://examples/client_usage.py#L1-L336)

## Dependency Analysis
The service components have clear separation of concerns:
- main.py wires up FastAPI app, lifespan, middleware, and router inclusion.
- api.py defines endpoints and delegates to qmt_handler.
- qmt_handler implements QMT connection, trading, market data, and event callbacks.
- models.py defines shared schemas used by both router and SDK.
- config.py centralizes environment-based configuration.

```mermaid
graph LR
Main["main.py"] --> Router["app/routers/api.py"]
Router --> Handler["app/services/qmt_handler.py"]
Router --> Models["app/schemas/models.py"]
Handler --> Models
Main --> Config["app/core/config.py"]
SDK["sdk.py"] --> Models
SDK --> Router
```

**Diagram sources**
- [main.py:62-67](file://src/qmt_bridge/main.py#L62-L67)
- [api.py:22-27](file://src/qmt_bridge/app/routers/api.py#L22-L27)
- [qmt_handler.py:20-25](file://src/qmt_bridge/app/services/qmt_handler.py#L20-L25)
- [models.py:12-14](file://src/qmt_bridge/app/schemas/models.py#L12-L14)
- [config.py:177-179](file://src/qmt_bridge/app/core/config.py#L177-L179)
- [sdk.py:21-24](file://src/qmt_bridge/sdk.py#L21-L24)

**Section sources**
- [main.py:62-67](file://src/qmt_bridge/main.py#L62-L67)
- [api.py:22-27](file://src/qmt_bridge/app/routers/api.py#L22-L27)
- [qmt_handler.py:20-25](file://src/qmt_bridge/app/services/qmt_handler.py#L20-L25)
- [models.py:12-14](file://src/qmt_bridge/app/schemas/models.py#L12-L14)
- [config.py:177-179](file://src/qmt_bridge/app/core/config.py#L177-L179)
- [sdk.py:21-24](file://src/qmt_bridge/sdk.py#L21-L24)

## Performance Considerations
- Concurrency Control: The global semaphore prevents overwhelming the QMT terminal; adjust MAX_CONCURRENT_REQUESTS based on VM capacity.
- Timeouts: Configure QMT_OPERATION_TIMEOUT and API_REQUEST_TIMEOUT to balance responsiveness and reliability.
- Data Download: Intraday periods may trigger downloads; use explicit download endpoints to pre-warm caches.
- Batch Queries: Prefer batch endpoints for multi-stock data to reduce overhead.
- WebSocket Efficiency: The current polling approach is simple; consider asyncio.Queue for higher throughput if needed.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common Issues and Resolutions
- QMT Not Connected: Ensure ACCOUNT_ID and MINI_QMT_PATH are set; check service logs for connection failures.
- Trading Disabled: Enable TRADING_ENABLED to allow order submission.
- Timeout Errors: Increase QMT_OPERATION_TIMEOUT or API_REQUEST_TIMEOUT; investigate slow QMT responses.
- Too Many Requests: Reduce client concurrency or increase MAX_CONCURRENT_REQUESTS.
- Missing Market Data: Use download endpoints for intraday periods; verify stock codes and periods.
- WebSocket Disconnections: SDK handles reconnection; ensure heartbeat and proper error handling.

Operational Checks
- Health endpoint indicates connectivity status.
- Logs provide detailed traces with X-Trace-Id headers for request correlation.

**Section sources**
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [config.py:76-179](file://src/qmt_bridge/app/core/config.py#L76-L179)

## Conclusion
The QMT Gate service provides a robust, versioned REST API and real-time WebSocket interface for trading and market data operations through QMT/xtquant. It emphasizes safety with configurable trading controls, resilience with timeouts and retries, and scalability with concurrency limits. Clients should leverage the Python SDK for streamlined integration and follow best practices for performance and reliability.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Environment Variables and Configuration
- ACCOUNT_ID: Required QMT trading account identifier.
- MINI_QMT_PATH: Path to mini QMT user data directory.
- TRADING_ENABLED: Toggle to enable/disable trading operations.
- HOST, PORT: Service binding address and port.
- QMT_CONNECT_TIMEOUT, QMT_OPERATION_TIMEOUT, API_REQUEST_TIMEOUT: Timeouts for connection, operation, and API requests.
- MAX_CONCURRENT_REQUESTS: Maximum concurrent requests allowed.
- LOG_LEVEL, LOG_DIR, LOG_TO_FILE: Logging configuration.

**Section sources**
- [config.py:76-179](file://src/qmt_bridge/app/core/config.py#L76-L179)

### Example Workflows
- Basic Query: Retrieve assets, positions, and orders.
- Market Data: Fetch K-lines, ticks, and batch data.
- Trading: Submit orders, query orders, cancel orders.
- WebSocket: Listen for order updates and trade reports.

**Section sources**
- [client_usage.py:11-336](file://examples/client_usage.py#L11-L336)