# Python SDK Guide

<cite>
**Referenced Files in This Document**
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [client_usage.py](file://examples/client_usage.py)
- [README.md](file://README.md)
- [pyproject.toml](file://pyproject.toml)
</cite>

## Table of Contents
1. [Introduction](#introduction)
2. [Project Structure](#project-structure)
3. [Core Components](#core-components)
4. [Architecture Overview](#architecture-overview)
5. [Detailed Component Analysis](#detailed-component-analysis)
6. [Dependency Analysis](#dependency-analysis)
7. [Performance Considerations](#performance-considerations)
8. [Troubleshooting Guide](#troubleshooting-guide)
9. [Conclusion](#conclusion)
10. [Appendices](#appendices)

## Introduction
This guide documents the QMT Gate Python SDK, which provides an asynchronous client to interact with a QMT Bridge service. The SDK abstracts HTTP and WebSocket communication, handles retries and timeouts, and exposes trading, market data, and asset management operations through clean async methods. It is designed for cross-platform clients that connect to a Windows-based QMT Bridge service exposing standard REST and WebSocket endpoints.

Key capabilities:
- Installation via pip and environment setup
- Client initialization with configuration options
- Connection management patterns (HTTP requests with retry, WebSocket event streaming)
- Trading operations: order submission with price types, cancellation, position queries, asset management
- Market data access: real-time quotes, historical K-line, batch operations
- WebSocket event listening with callback handlers for order updates, trade reports, and asset changes
- Async/await patterns, error handling, retry logic, and best practices
- Configuration options, timeout settings, and performance optimization techniques

**Section sources**
- [README.md:1-78](file://README.md#L1-L78)
- [pyproject.toml:1-69](file://pyproject.toml#L1-L69)

## Project Structure
The repository organizes functionality into a clear separation between the SDK client, API routes, data models, and the QMT adapter layer:

- SDK client: asynchronous HTTP/WebSocket client with retry and event handling
- API routes: FastAPI endpoints mapping to QMT service calls
- Data models: Pydantic models defining request/response contracts
- QMT handler: core adapter wrapping xtquant/QMT interactions
- Configuration: centralized settings for server-side behavior

```mermaid
graph TB
subgraph "Client"
SDK["QMTClient<br/>sdk.py"]
Config["QMTClientConfig<br/>sdk.py"]
end
subgraph "Server"
Router["FastAPI Routes<br/>api.py"]
Handler["QMTService<br/>qmt_handler.py"]
Models["Pydantic Models<br/>models.py"]
Settings["Settings<br/>config.py"]
end
SDK --> Router
Router --> Handler
Router --> Models
Handler --> Settings
```

**Diagram sources**
- [sdk.py:37-82](file://src/qmt_bridge/sdk.py#L37-L82)
- [api.py:102-103](file://src/qmt_bridge/app/routers/api.py#L102-L103)
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [models.py:43-76](file://src/qmt_bridge/app/schemas/models.py#L43-L76)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

**Section sources**
- [README.md:57-69](file://README.md#L57-L69)
- [sdk.py:1-25](file://src/qmt_bridge/sdk.py#L1-L25)
- [api.py:1-13](file://src/qmt_bridge/app/routers/api.py#L1-L13)

## Core Components
- QMTClientConfig: defines host, port, timeout, max_retries, retry_delay for client connections
- QMTClient: async client providing methods for assets, positions, orders, market data, sectors, instruments, calendar, financial data, dividends, whole quote subscription, history download, buy/sell helpers, and WebSocket event listening
- OrderRequest/OrderResponse/AssetResponse/Position: typed models ensuring consistent payloads across client and server
- QMTService: singleton adapter managing QMT connection lifecycle, trading operations, market data retrieval, callbacks, and reconnection logic
- FastAPI router: exposes REST endpoints and WebSocket stream with concurrency limits and timeouts

Key responsibilities:
- SDK encapsulates URL construction, aiohttp session management, JSON parsing, retry logic, and WebSocket event routing
- Server enforces trading safety flags, maps errors to HTTP status codes, and protects underlying QMT calls with timeouts and concurrency control

**Section sources**
- [sdk.py:37-82](file://src/qmt_bridge/sdk.py#L37-L82)
- [sdk.py:139-476](file://src/qmt_bridge/sdk.py#L139-L476)
- [models.py:17-92](file://src/qmt_bridge/app/schemas/models.py#L17-L92)
- [qmt_handler.py:35-127](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L127)
- [api.py:105-119](file://src/qmt_bridge/app/routers/api.py#L105-L119)

## Architecture Overview
The system follows a layered architecture:

- Client layer (SDK): async HTTP/WebSocket client with retry and event handling
- Service layer (FastAPI): route handlers, concurrency limiting, timeout protection, error mapping
- Adapter layer (QMTService): wraps xtquant/QMT calls, manages connection state, callbacks, and reconnection
- Data layer (xtdata/xtquant): market data and trading engine integration

```mermaid
sequenceDiagram
participant App as "Your Application"
participant SDK as "QMTClient"
participant API as "FastAPI Router"
participant Svc as "QMTService"
participant XQ as "xtquant/QMT"
App->>SDK : submit_order(OrderRequest)
SDK->>API : POST /api/v1/orders
API->>Svc : submit_order(order)
Svc->>XQ : order_stock(...)
XQ-->>Svc : order_id or error
Svc-->>API : result
API-->>SDK : OrderResponse
SDK-->>App : OrderResponse
Note over SDK,API : Retry on 5xx/network errors with linear backoff
```

**Diagram sources**
- [sdk.py:169-175](file://src/qmt_bridge/sdk.py#L169-L175)
- [api.py:105-119](file://src/qmt_bridge/app/routers/api.py#L105-L119)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)

**Section sources**
- [README.md:3-7](file://README.md#L3-L7)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)

## Detailed Component Analysis

### Client Initialization and Configuration
- Use QMTClientConfig to set host, port, timeout, max_retries, retry_delay
- Instantiate QMTClient(config) to create an async client
- Base URLs are constructed automatically for REST and WebSocket endpoints

Configuration highlights:
- Default host/port align with typical local deployment
- Timeout applies to single HTTP requests; WebSocket uses separate connect/read timeouts
- Retry strategy uses linear backoff for transient failures

Best practices:
- Centralize config via environment variables
- Adjust timeouts based on network conditions and server load
- Keep max_retries conservative to avoid amplifying server load

**Section sources**
- [sdk.py:37-82](file://src/qmt_bridge/sdk.py#L37-L82)
- [client_usage.py:17-24](file://examples/client_usage.py#L17-L24)

### Connection Management Patterns
- HTTP requests use aiohttp sessions with per-request timeouts and automatic retry on 5xx/network errors/timeouts
- Order submissions disable retries to prevent duplicate orders
- WebSocket listener runs as a long-lived task with heartbeat and auto-reconnect on failure

Patterns:
- Create one QMTClient per process or per logical tenant
- Run listen_events() in a background task and stop it gracefully when shutting down
- Use asyncio.gather() for concurrent independent queries

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [client_usage.py:273-299](file://examples/client_usage.py#L273-L299)

### Trading Operations
- Submit order with explicit direction and price type:
  - Price > 0: limit order
  - Price == 0: market order using peer-first price
- Cancel order by order_id
- Query orders and trades
- Asset and position queries return typed responses

Price type handling:
- SDK constructs payload with direction and price; server maps to QMT constants
- Avoid ambiguous numeric price types by relying on price semantics

Safety controls:
- Server enforces TRADING_ENABLED flag; otherwise returns 403
- Concurrency limiter prevents overload; returns 429 if exceeded

Examples:
- See example usage for order submission, querying cancelable orders, and cancellation flow

**Section sources**
- [sdk.py:169-200](file://src/qmt_bridge/sdk.py#L169-L200)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)
- [api.py:105-119](file://src/qmt_bridge/app/routers/api.py#L105-L119)
- [client_usage.py:142-191](file://examples/client_usage.py#L142-L191)

### Market Data Access
- Real-time quotes: get_tick(code) returns latest tick fields
- Historical K-line: get_kline(code, period, count, start_time, end_time, dividend_type)
- Batch operations: get_market_data_batch(stock_list, field_list, period, start_time, end_time, count, dividend_type, fill_data)
- Additional utilities: sectors, sector stocks, instrument info, trading calendar, financial data, dividends, whole quote subscription, explicit history download

Behavior notes:
- Minute-level K-line may trigger automatic download of historical data
- Batch endpoint pre-downloads history per stock before querying
- Returns structured bars suitable for JSON consumption

**Section sources**
- [sdk.py:202-263](file://src/qmt_bridge/sdk.py#L202-L263)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)
- [client_usage.py:53-104](file://examples/client_usage.py#L53-L104)

### WebSocket Event Listening
- listen_events() connects to ws://host:port/api/v1/ws/events
- Registers user callbacks: on_order_update, on_trade_report
- Supports both sync and async callbacks; awaits if coroutine is returned
- Auto-reconnects on failure with exponential-like delay based on retry_delay

Event types:
- ORDER_UPDATE: order status changes
- TRADE_REPORT: execution reports
- ASSET_UPDATE: asset changes (logged and queued)

Usage pattern:
- Start listen_events() in a background task
- Register callbacks before starting
- Stop gracefully by setting running=False and cancelling the task

**Section sources**
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [qmt_handler.py:489-558](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L558)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)

### Error Handling and Retry Logic
- HTTP retry:
  - Retries on 5xx, network errors, and timeouts
  - Linear backoff: attempt i waits retry_delay * (i + 1) seconds
  - Order POST disables retries to prevent duplicates
- WebSocket retry:
  - On connection failure, sleeps max(1.0, retry_delay) before reconnecting
- Server-side:
  - Concurrency limiter returns 429 on overload
  - Timeouts map to 504; connection issues map to 503; internal errors to 500

Best practices:
- Wrap critical calls in try/except blocks
- Log errors and implement application-level retry/backoff where appropriate
- Use cancelable_only=True to focus on actionable orders

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)

### Performance Optimization Techniques
- Use batch endpoints for multiple stocks to reduce round trips
- Limit count and time ranges for K-line queries to minimize payload size
- Prefer concurrent independent queries via asyncio.gather()
- Tune timeout and retry parameters based on network stability and server capacity
- Use fill_data=True for continuous series when needed
- Pre-download minute-level data to avoid repeated downloads during frequent queries

[No sources needed since this section provides general guidance]

## Dependency Analysis
The SDK depends on aiohttp for async HTTP/WebSocket and pydantic for model validation. The server adds FastAPI, uvicorn, and optional dependencies for data processing and logging.

```mermaid
graph LR
SDK["sdk.py"] --> AIOHTTP["aiohttp"]
SDK --> MODELS["app/schemas/models.py"]
API["app/routers/api.py"] --> FASTAPI["fastapi"]
API --> HANDLER["app/services/qmt_handler.py"]
HANDLER --> XTQ["xtquant"]
CONFIG["app/core/config.py"] --> ENV[".env / os.getenv"]
```

**Diagram sources**
- [sdk.py:14-24](file://src/qmt_bridge/sdk.py#L14-L24)
- [api.py:15-27](file://src/qmt_bridge/app/routers/api.py#L15-L27)
- [qmt_handler.py:14-26](file://src/qmt_bridge/app/services/qmt_handler.py#L14-L26)
- [config.py:14-36](file://src/qmt_bridge/app/core/config.py#L14-L36)
- [pyproject.toml:24-45](file://pyproject.toml#L24-L45)

**Section sources**
- [pyproject.toml:24-45](file://pyproject.toml#L24-L45)
- [sdk.py:14-24](file://src/qmt_bridge/sdk.py#L14-L24)
- [api.py:15-27](file://src/qmt_bridge/app/routers/api.py#L15-L27)

## Performance Considerations
- Concurrency:
  - Server enforces MAX_CONCURRENT_REQUESTS; adjust based on VM resources
  - Client can parallelize independent reads via asyncio.gather()
- Timeouts:
  - Tune QMT_OPERATION_TIMEOUT and API_REQUEST_TIMEOUT to balance responsiveness and reliability
  - Client timeout should reflect expected response times
- Data volume:
  - Use count and date ranges to limit K-line payloads
  - Batch endpoints reduce overhead for multi-stock queries
- Network:
  - Increase retry_delay under unstable networks
  - Prefer local deployments to minimize latency

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- Trading disabled:
  - Ensure TRADING_ENABLED=True on server; otherwise order creation returns 403
- Connection unavailable:
  - Check QMT connection status; server returns 503 if not connected
- Too many requests:
  - Reduce client concurrency or increase MAX_CONCURRENT_REQUESTS; server returns 429
- Timeouts:
  - Increase API_REQUEST_TIMEOUT or QMT_OPERATION_TIMEOUT; server returns 504
- WebSocket disconnects:
  - Client auto-reconnects; verify network and server health
- Missing market data:
  - For minute-level K-lines, ensure download has completed; server auto-enables download when needed

Operational tips:
- Monitor logs for connection states and errors
- Validate inputs (e.g., market must be SH/SZ; dates must be YYYYMMDD)
- Use cancelable_only filter to focus on actionable orders

**Section sources**
- [api.py:105-119](file://src/qmt_bridge/app/routers/api.py#L105-L119)
- [api.py:192-239](file://src/qmt_bridge/app/routers/api.py#L192-L239)
- [qmt_handler.py:605-689](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L689)

## Conclusion
The QMT Gate Python SDK provides a robust, async-first interface to interact with QMT via a bridge service. It simplifies connection management, offers comprehensive trading and market data operations, and supports real-time event streaming. By following the recommended configuration, error handling, and performance tuning practices, you can build reliable trading applications that integrate seamlessly with QMT.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Installation and Setup
- Install the package via pip:
  - pip install qmt-data-bridge
- Configure environment variables on the server:
  - ACCOUNT_ID, MINI_QMT_PATH, PORT, LOG_LEVEL, TRADING_ENABLED, etc.
- Start the service and verify health endpoint

**Section sources**
- [README.md:11-27](file://README.md#L11-L27)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

### API Reference Summary
- Orders: POST /api/v1/orders, GET /api/v1/orders, DELETE /api/v1/orders/{order_id}
- Assets: GET /api/v1/assets
- Positions: GET /api/v1/positions
- Market data: GET /api/v1/market_data, GET /api/v1/tick, POST /api/v1/market_data/batch
- Utilities: GET /api/v1/sectors, GET /api/v1/sector_stocks, GET /api/v1/instrument, GET /api/v1/trading_calendar, GET /api/v1/financial, GET /api/v1/dividends, POST /api/v1/data/download, POST /api/v1/subscribe/whole_quote
- WebSocket: WS /api/v1/ws/events

**Section sources**
- [api.py:105-377](file://src/qmt_bridge/app/routers/api.py#L105-L377)

### Best Practices Checklist
- Centralize configuration via environment variables
- Use typed models for requests/responses
- Implement application-level retries for idempotent operations
- Prefer batch endpoints for multi-stock queries
- Monitor and log errors; handle timeouts and connectivity issues gracefully
- Validate inputs on both client and server sides

[No sources needed since this section provides general guidance]