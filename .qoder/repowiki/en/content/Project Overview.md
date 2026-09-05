# Project Overview

<cite>
**Referenced Files in This Document**
- [README.md](file://README.md)
- [main.py](file://src/qmt_bridge/main.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [client_usage.py](file://examples/client_usage.py)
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
QMT Gate is a bridge service that exposes QMT trading terminal capabilities to non-Windows applications through standard HTTP/REST and WebSocket APIs. The QMT terminal and its xtquant library run only on Windows; this service wraps those capabilities so any platform can interact with QMT via cross-platform protocols.

At a high level:
- A client (any platform) calls the QMT Bridge service over HTTP or WebSocket.
- The FastAPI server receives requests, enforces security and timeouts, and delegates to an adapter layer.
- The adapter layer communicates with the QMT terminal using the xtquant library.
- Real-time events (orders, trades, asset updates) are pushed back to clients via WebSocket.

This design enables quantitative strategies, dashboards, and research tools running on Linux/macOS to safely access QMT functionality without embedding Windows-only dependencies.

**Section sources**
- [README.md:1-78](file://README.md#L1-L78)

## Project Structure
The project follows a clean three-layer architecture:
- Presentation/API Layer: FastAPI routes define HTTP endpoints and a WebSocket endpoint for event streaming.
- Adapter Layer: A dedicated service class encapsulates all interactions with the QMT terminal via xtquant.
- Integration Layer: Configuration, models, and SDK provide consistent contracts and client convenience.

```mermaid
graph TB
Client["Client App<br/>Python SDK or any HTTP client"]
API["FastAPI Server<br/>HTTP + WebSocket"]
Router["API Routers<br/>/api/v1/*"]
Service["QMTService<br/>Adapter to xtquant"]
XTQ["xtquant Library<br/>Windows-only"]
QMT["QMT Terminal<br/>Windows-only"]
Client --> API
API --> Router
Router --> Service
Service --> XTQ
XTQ --> QMT
```

**Diagram sources**
- [main.py:62-67](file://src/qmt_bridge/main.py#L62-L67)
- [api.py:102-377](file://src/qmt_bridge/app/routers/api.py#L102-L377)
- [qmt_handler.py:35-759](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L759)

**Section sources**
- [main.py:1-121](file://src/qmt_bridge/main.py#L1-L121)
- [api.py:1-377](file://src/qmt_bridge/app/routers/api.py#L1-L377)
- [qmt_handler.py:1-759](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L759)

## Core Components
- FastAPI server: Application lifecycle, middleware for tracing, health check, and router registration.
- API routers: Define REST endpoints for orders, assets, positions, market data, sectors, instruments, calendar, financials, dividends, and batch operations; plus a WebSocket endpoint for real-time events.
- QMTService adapter: Single instance managing connection lifecycle, order submission, queries, market data retrieval, callbacks, and auto-reconnect logic.
- Configuration: Centralized settings from environment variables, including safety flags like TRADING_ENABLED, timeouts, and logging.
- Data models: Pydantic schemas defining request/response contracts shared between server and SDK.
- Python SDK: Async client with retry, timeout, and WebSocket event listening, exposing convenient methods for common tasks.

Key responsibilities by layer:
- API layer: Input validation, concurrency limits, timeouts, error mapping, and security checks.
- Adapter layer: xtquant integration, data transformation, callback handling, and reconnection.
- Client layer: Network abstraction, retries, and user-friendly methods.

**Section sources**
- [main.py:30-103](file://src/qmt_bridge/main.py#L30-L103)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [qmt_handler.py:35-127](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L127)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [models.py:17-92](file://src/qmt_bridge/app/schemas/models.py#L17-L92)
- [sdk.py:37-137](file://src/qmt_bridge/sdk.py#L37-L137)

## Architecture Overview
The bridge service implements a three-layer architecture designed for reliability, safety, and cross-platform accessibility.

```mermaid
sequenceDiagram
participant C as "Client"
participant S as "FastAPI Server"
participant R as "API Router"
participant A as "QMTService"
participant X as "xtquant"
participant T as "QMT Terminal"
C->>S : HTTP POST /api/v1/orders
S->>R : Route handler
R->>R : Check TRADING_ENABLED
R->>A : submit_order(order)
A->>X : order_stock(...)
X->>T : Submit order
T-->>X : Order result
X-->>A : Result code
A-->>R : order_id
R-->>C : {order_id}
```

```mermaid
sequenceDiagram
participant C as "Client"
participant S as "FastAPI Server"
participant W as "WebSocket Endpoint"
participant A as "QMTService"
C->>S : WS CONNECT /api/v1/ws/events
S->>W : Accept connection
loop Event stream
A-->>W : ORDER_UPDATE / TRADE_REPORT / ASSET_UPDATE
W-->>C : JSON event
end
```

**Diagram sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:489-581](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L581)

## Detailed Component Analysis

### FastAPI Server and Lifecycle
- Creates the application, registers routers under /api/v1, and provides a health endpoint.
- Uses a lifespan manager to start and stop the QMTService with timeouts to avoid blocking startup.
- Adds middleware to attach trace IDs and response timing headers for observability.

Practical implications:
- Health checks expose whether the service is connected to QMT.
- Middleware helps diagnose slow requests across layers.

**Section sources**
- [main.py:30-103](file://src/qmt_bridge/main.py#L30-L103)

### API Routers: Security, Concurrency, Timeouts
- Enforces TRADING_ENABLED before allowing order submissions.
- Limits concurrent requests via a semaphore to protect the Windows VM and QMT terminal.
- Wraps QMT calls with per-operation and per-request timeouts, mapping errors to appropriate HTTP status codes.
- Exposes comprehensive endpoints for trading, market data, sectors, instruments, calendar, financials, dividends, and batch operations.
- Provides a WebSocket endpoint that streams events from QMT callbacks.

Security model highlights:
- TRADING_ENABLED defaults to False to prevent accidental live trading.
- Requests are limited to avoid overwhelming the backend.
- Errors are normalized into clear HTTP responses.

**Section sources**
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [api.py:144-377](file://src/qmt_bridge/app/routers/api.py#L144-L377)

### QMTService Adapter: xtquant Integration and Reconnection
- Manages a single connection to the QMT terminal via xtquant, subscribing to account events.
- Implements order submission, asset/position/order/trade queries, market data retrieval, sector/instrument details, and calendar queries.
- Handles QMT callbacks (order updates, trade reports, asset changes, errors) by pushing events into a thread-safe queue consumed by the WebSocket endpoint.
- Includes robust auto-reconnect logic: background thread attempts reconnection, resubscribes, and syncs missed orders/trades after reconnect.

Data flow notes:
- Market data methods transform DataFrame-like structures into JSON-friendly lists/dicts.
- Callbacks ensure real-time consistency even after network interruptions.

**Section sources**
- [qmt_handler.py:35-127](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L127)
- [qmt_handler.py:129-357](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L357)
- [qmt_handler.py:359-486](file://src/qmt_bridge/app/services/qmt_handler.py#L359-L486)
- [qmt_handler.py:489-759](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L759)

### Configuration and Safety Controls
- Centralizes environment-based configuration with defaults and validation.
- Critical settings include:
  - ACCOUNT_ID (required)
  - MINI_QMT_PATH (QMT installation/user data path)
  - TRADING_ENABLED (default False to prevent unintended trading)
  - HOST/PORT (server binding)
  - Timeouts for connect, operation, and API requests
  - Retry parameters and logging options
- Logs masked account info and key settings at startup for auditability.

Operational guidance:
- Keep TRADING_ENABLED=False in development/testing.
- Use private networks and restrict exposure since authentication is not enabled by default.

**Section sources**
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [README.md:73-78](file://README.md#L73-L78)

### Data Models: Shared Contracts
- Defines enums for direction and order status.
- Pydantic models for order requests/responses, assets, positions, and WebSocket events.
- Ensures consistent serialization and validation across server and SDK.

Usage:
- Routers validate incoming requests against these models.
- SDK uses the same models to construct payloads and parse responses.

**Section sources**
- [models.py:17-92](file://src/qmt_bridge/app/schemas/models.py#L17-L92)

### Python SDK: Client-Side Convenience
- Async client wrapping HTTP and WebSocket communication.
- Built-in retry with exponential backoff for transient server errors.
- Methods for assets, positions, orders, market data, sectors, instruments, calendar, financials, dividends, and batch operations.
- WebSocket listener supports registering callbacks for order updates and trade reports.

Client-server pattern example:
- Configure QMTClientConfig with host/port.
- Call async methods like get_assets() or submit_order().
- Optionally start listen_events() to receive real-time updates.

**Section sources**
- [sdk.py:37-137](file://src/qmt_bridge/sdk.py#L37-L137)
- [sdk.py:139-476](file://src/qmt_bridge/sdk.py#L139-L476)
- [client_usage.py:11-51](file://examples/client_usage.py#L11-L51)
- [client_usage.py:53-104](file://examples/client_usage.py#L53-L104)
- [client_usage.py:142-183](file://examples/client_usage.py#L142-L183)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)

## Dependency Analysis
The system exhibits clear separation of concerns with minimal coupling:
- main.py depends on config, routers, and qmt_service.
- api.py depends on config, models, and qmt_service.
- qmt_handler.py depends on config, models, and xtquant.
- sdk.py depends on models and aiohttp.

```mermaid
graph LR
Main["main.py"] --> Config["config.py"]
Main --> Router["api.py"]
Main --> Handler["qmt_handler.py"]
Router --> Config
Router --> Models["models.py"]
Router --> Handler
Handler --> Models
Handler --> XTQ["xtquant"]
SDK["sdk.py"] --> Models
SDK --> HTTP["aiohttp"]
```

**Diagram sources**
- [main.py:21-25](file://src/qmt_bridge/main.py#L21-L25)
- [api.py:22-27](file://src/qmt_bridge/app/routers/api.py#L22-L27)
- [qmt_handler.py:20-25](file://src/qmt_bridge/app/services/qmt_handler.py#L20-L25)
- [sdk.py:21-23](file://src/qmt_bridge/sdk.py#L21-L23)

**Section sources**
- [main.py:21-25](file://src/qmt_bridge/main.py#L21-L25)
- [api.py:22-27](file://src/qmt_bridge/app/routers/api.py#L22-L27)
- [qmt_handler.py:20-25](file://src/qmt_bridge/app/services/qmt_handler.py#L20-L25)
- [sdk.py:21-23](file://src/qmt_bridge/sdk.py#L21-L23)

## Performance Considerations
- Concurrency control: A semaphore limits concurrent requests to protect the Windows VM and QMT terminal from overload.
- Timeouts: Per-operation and per-request timeouts prevent hanging calls and free resources promptly.
- Threading: Blocking QMT calls are offloaded to threads to keep the async event loop responsive.
- Reconnection: Background reconnection minimizes downtime and ensures event continuity.
- Data transformation: Market data is converted to lightweight JSON structures to reduce payload size and improve client consumption.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and remedies:
- Trading disabled: If order submission returns 403, verify TRADING_ENABLED is set to True in production environments only.
- Not connected: If endpoints return 503, the service may not be connected to QMT; check health endpoint and logs.
- Timeouts: 504 indicates QMT operation or API request exceeded configured timeouts; adjust timeouts or investigate QMT responsiveness.
- Too many requests: 429 indicates concurrency limit reached; reduce load or increase MAX_CONCURRENT_REQUESTS cautiously.
- WebSocket disconnects: Reconnect automatically on server side; client should handle reconnection and resume listening.

Operational tips:
- Use the health endpoint to monitor connectivity.
- Inspect logs for masked account details and error messages.
- Validate environment variables and paths (e.g., MINI_QMT_PATH).

**Section sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [api.py:55-101](file://src/qmt_bridge/app/routers/api.py#L55-L101)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [config.py:103-106](file://src/qmt_bridge/app/core/config.py#L103-L106)

## Conclusion
QMT Gate provides a secure, reliable bridge between non-Windows applications and the Windows-only QMT terminal via xtquant. Its three-layer architecture separates concerns, enforces safety controls, and offers both REST and WebSocket interfaces for comprehensive trading and market data access. The included Python SDK simplifies client development while preserving flexibility for direct HTTP usage. With built-in concurrency limits, timeouts, and auto-reconnect, the service balances usability with resilience suitable for production scenarios.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Practical Client-Server Communication Examples
- Basic query: Create a client, call get_assets(), and print results.
- Market data: Fetch K-lines and tick data for a stock.
- Trading: Submit an order using OrderRequest; cancel orders if needed.
- Events: Start listen_events() and register callbacks for order updates and trade reports.

These patterns are demonstrated in the examples file and SDK methods.

**Section sources**
- [client_usage.py:11-51](file://examples/client_usage.py#L11-L51)
- [client_usage.py:53-104](file://examples/client_usage.py#L53-L104)
- [client_usage.py:142-183](file://examples/client_usage.py#L142-L183)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)
- [sdk.py:139-476](file://src/qmt_bridge/sdk.py#L139-L476)