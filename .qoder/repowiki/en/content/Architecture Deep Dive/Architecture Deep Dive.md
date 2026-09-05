# Architecture Deep Dive

<cite>
**Referenced Files in This Document**
- [main.py](file://src/qmt_bridge/main.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [README.md](file://README.md)
- [pyproject.toml](file://pyproject.toml)
- [requirements.txt](file://src/qmt_bridge/requirements.txt)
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
This document provides an architectural deep dive into the QMT Gate system, a bridge that exposes QMT/xtquant capabilities via standard HTTP and WebSocket APIs using FastAPI. It explains the layered design (FastAPI router layer, QMTService business logic layer, and xtquant adapter layer), request flows from clients to the QMT terminal and back, singleton connection management, event-driven real-time updates, timeout and concurrency controls, system boundaries, data flow diagrams, integration patterns, cross-cutting concerns (configuration, error handling, security), and technology stack decisions with third-party dependencies.

## Project Structure
The service is organized into clear layers:
- Entry point and application lifecycle: main.py
- Configuration and logging: app/core/config.py
- HTTP/WebSocket routes and request handling: app/routers/api.py
- Business logic and QMT adapter: app/services/qmt_handler.py
- Shared request/response models: app/schemas/models.py
- Client SDK for external consumers: sdk.py

```mermaid
graph TB
subgraph "Client"
A["External App / Strategy"]
B["QMTClient SDK"]
end
subgraph "QMT Bridge Service"
C["FastAPI Router Layer<br/>HTTP + WebSocket"]
D["QMTService (Singleton)<br/>Business Logic"]
E["Configuration & Logging"]
end
subgraph "Terminal Adapter"
F["xtquant (xtdata, XtQuantTrader)"]
G["QMT Terminal"]
end
A --> B
B --> C
C --> D
D --> E
D --> F
F --> G
```

**Diagram sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

**Section sources**
- [main.py:1-121](file://src/qmt_bridge/main.py#L1-L121)
- [README.md:1-78](file://README.md#L1-L78)

## Core Components
- FastAPI Router Layer: Defines REST endpoints and a WebSocket endpoint; enforces concurrency limits, timeouts, and maps errors to HTTP status codes.
- QMTService (Singleton): Manages connection lifecycle to QMT, encapsulates trading and market data operations, handles callbacks, and pushes events to a thread-safe queue.
- xtquant Adapter Layer: Wraps xtquant.xtdata and XtQuantTrader calls; transforms DataFrame-like results into JSON-friendly structures.
- Configuration Center: Centralizes environment-based configuration, validation, and logging setup.
- Client SDK: Provides async HTTP and WebSocket client with retries and convenience methods.

**Section sources**
- [api.py:1-101](file://src/qmt_bridge/app/routers/api.py#L1-L101)
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [sdk.py:62-138](file://src/qmt_bridge/sdk.py#L62-L138)

## Architecture Overview
The system follows a three-layer architecture:
- Presentation Layer (FastAPI): Exposes HTTP and WebSocket interfaces, validates inputs, applies global middleware (trace IDs, timing), and enforces safety gates (e.g., TRADING_ENABLED).
- Business Logic Layer (QMTService): Orchestrates operations against QMT, manages connection state, implements retry/reconnect logic, and normalizes responses.
- Adapter Layer (xtquant): Bridges Python code to the QMT terminal through xtquant libraries.

```mermaid
sequenceDiagram
participant Client as "Client"
participant SDK as "QMTClient SDK"
participant API as "FastAPI Router"
participant Svc as "QMTService"
participant XTQ as "xtquant"
participant QMT as "QMT Terminal"
Client->>SDK : "submit_order(order)"
SDK->>API : "POST /api/v1/orders"
API->>API : "Check TRADING_ENABLED, apply concurrency/timeout"
API->>Svc : "submit_order(order)"
Svc->>XTQ : "order_stock(...)"
XTQ->>QMT : "Submit order"
QMT-->>XTQ : "Order result"
XTQ-->>Svc : "Result"
Svc-->>API : "Order ID"
API-->>SDK : "OrderResponse"
Note over Svc,QMT : "Callbacks push ORDER_UPDATE/TRADE_REPORT to queue"
SDK->>API : "GET /health"
API-->>SDK : "connected status"
```

**Diagram sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

## Detailed Component Analysis

### FastAPI Router Layer
Responsibilities:
- Define REST endpoints for orders, assets, positions, market data, sectors, instruments, calendar, financials, dividends, and batch operations.
- Provide a WebSocket endpoint streaming events from QMTService’s queue.
- Enforce concurrency control via an asyncio.Semaphore with fast-fail behavior (429 Too Many Requests).
- Wrap all QMT calls with operation-level and API-level timeouts, mapping exceptions to appropriate HTTP statuses.
- Apply a global middleware to inject trace IDs and response timing headers.

Key behaviors:
- Concurrency limiter uses a short wait window to avoid server-side queuing buildup.
- Unified call wrappers handle timeouts and exception mapping for consistent error responses.
- Trading gate checks prevent live trading unless explicitly enabled.

```mermaid
flowchart TD
Start(["Request Received"]) --> CheckTrading{"TRADING_ENABLED?"}
CheckTrading --> |No| Deny["403 Forbidden"]
CheckTrading --> |Yes| Acquire["Acquire Semaphore (short timeout)"]
Acquire --> |Timeout| TooMany["429 Too Many Requests"]
Acquire --> |Success| CallQMT["Call QMTService with operation timeout"]
CallQMT --> Success{"Operation OK?"}
Success --> |No| MapError["Map to HTTP 5xx/4xx"]
Success --> |Yes| Return["Return JSON Response"]
Deny --> End(["End"])
TooMany --> End
MapError --> End
Return --> End
```

**Diagram sources**
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)

**Section sources**
- [api.py:1-377](file://src/qmt_bridge/app/routers/api.py#L1-L377)
- [main.py:70-86](file://src/qmt_bridge/main.py#L70-L86)

### QMTService (Singleton)
Responsibilities:
- Manage connection lifecycle to QMT via XtQuantTrader, including start, stop, and auto-reconnect.
- Encapsulate trading operations (submit/cancel orders, query orders/trades) and market data retrieval (K-lines, ticks, sectors, instruments, calendar, financials, dividends).
- Handle QMT callbacks (order updates, trade reports, asset changes, errors) and push them into a thread-safe queue for WebSocket streaming.
- Implement reconnection logic with deduplication of pushed events to avoid duplicates after reconnect.

Singleton pattern:
- Ensures a single instance per process to maintain one QMT connection context and shared state (queue, connection flag, session id).
- Prevents multiple instances from connecting to the same account simultaneously.

Reconnection mechanism:
- Background thread periodically attempts reconnection every fixed interval until successful or stopped.
- On reconnect, subscribes to the account and syncs missed orders/trades by querying full-day lists and filtering previously pushed items.

```mermaid
classDiagram
class QMTService {
-string account_id
-string mini_qmt_path
-int session_id
-bool connected
-Queue queue
-set _pushed_order_ids
-set _pushed_trade_keys
+start() void
+stop() void
+submit_order(order) int
+get_assets() Asset
+get_positions() Dict[]
+get_market_data(...) Dict
+get_tick_data(...) Dict
+get_sector_list() List
+get_stock_list_in_sector(sector) List
+get_instrument_detail(code) Dict
+get_trading_calendar(market,start,end) str[]
+cancel_order(order_id) int
+query_orders(cancelable_only) Dict[]
+query_trades() Dict[]
+get_financial_data(stock_code) Dict
+get_divid_factors(stock_code) Dict
+subscribe_whole_quote(markets) void
+get_market_data_ex(...) Dict
+on_stock_order(order) void
+on_stock_trade(trade) void
+on_stock_asset(asset) void
+on_order_error(error) void
+on_cancel_error(error) void
+on_disconnected() void
-_start_reconnect() void
-_stop_reconnect() void
-_reconnect_loop() void
-_sync_missed_orders() void
}
```

**Diagram sources**
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [qmt_handler.py:76-101](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L101)
- [qmt_handler.py:102-167](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L167)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:252-300](file://src/qmt_bridge/app/services/qmt_handler.py#L252-L300)
- [qmt_handler.py:302-357](file://src/qmt_bridge/app/services/qmt_handler.py#L302-L357)
- [qmt_handler.py:359-486](file://src/qmt_bridge/app/services/qmt_handler.py#L359-L486)
- [qmt_handler.py:488-603](file://src/qmt_bridge/app/services/qmt_handler.py#L488-L603)
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)

**Section sources**
- [qmt_handler.py:35-759](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L759)

### xtquant Adapter Layer
Responsibilities:
- Interact with xtdata for market data, sector info, instrument details, calendar, financials, dividends, and whole quote subscriptions.
- Use XtQuantTrader for trading operations and subscription to account events.
- Transform complex data structures (e.g., DataFrames) into JSON-friendly dictionaries/lists for API responses.

Integration points:
- Market data retrieval includes optional history download for intraday periods before querying.
- Batch market data retrieval downloads history per stock and aggregates results into per-stock bar arrays.

**Section sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:252-300](file://src/qmt_bridge/app/services/qmt_handler.py#L252-L300)
- [qmt_handler.py:359-486](file://src/qmt_bridge/app/services/qmt_handler.py#L359-L486)

### Configuration Management
Centralized settings object:
- Loads environment variables and .env file if present.
- Validates critical parameters (e.g., ACCOUNT_ID required, positive timeouts, retry settings).
- Configures logging with optional JSON file output and console handler.
- Adds XTQUANT_PATH to sys.path when set to enable importing xtquant.
- Prints masked sensitive configuration at startup.

Security considerations:
- Default host binds to loopback; explicit HOST must be configured for cross-host access.
- TRADING_ENABLED acts as a hard gate for live trading.

**Section sources**
- [config.py:21-36](file://src/qmt_bridge/app/core/config.py#L21-L36)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

### Client SDK
Responsibilities:
- Provide async HTTP and WebSocket client with configurable timeouts and retries.
- Offer convenience methods for common operations (buy/sell helpers).
- Route WebSocket events to user-provided callbacks based on event type.

Retry strategy:
- Retries only on 5xx and network errors/timeouts with linear backoff.
- Order POST requests do not retry to avoid duplicate submissions.

WebSocket listener:
- Maintains a long-lived connection with heartbeat and graceful reconnection on failure.

**Section sources**
- [sdk.py:28-138](file://src/qmt_bridge/sdk.py#L28-L138)
- [sdk.py:139-183](file://src/qmt_bridge/sdk.py#L139-L183)
- [sdk.py:184-372](file://src/qmt_bridge/sdk.py#L184-L372)
- [sdk.py:374-476](file://src/qmt_bridge/sdk.py#L374-L476)

## Dependency Analysis
Technology stack and relationships:
- FastAPI and Uvicorn provide the web server and ASGI runtime.
- Pydantic defines request/response schemas and validation.
- aiohttp powers the client SDK’s HTTP and WebSocket communication.
- xtquant bridges to the QMT terminal for trading and market data.
- Optional packages support data processing and storage (pandas, numpy, pyarrow, fastparquet).

```mermaid
graph LR
A["FastAPI/Uvicorn"] --> B["Router Layer"]
B --> C["QMTService"]
C --> D["xtquant (xtdata, XtQuantTrader)"]
D --> E["QMT Terminal"]
F["aiohttp"] --> G["QMTClient SDK"]
G --> B
H["Pydantic"] --> B
I["Config & Logging"] --> B
I --> C
```

**Diagram sources**
- [pyproject.toml:24-45](file://pyproject.toml#L24-L45)
- [requirements.txt:1-15](file://src/qmt_bridge/requirements.txt#L1-L15)
- [main.py:21-25](file://src/qmt_bridge/main.py#L21-L25)
- [api.py:22-27](file://src/qmt_bridge/app/routers/api.py#L22-L27)
- [qmt_handler.py:20-25](file://src/qmt_bridge/app/services/qmt_handler.py#L20-L25)
- [sdk.py:21-23](file://src/qmt_bridge/sdk.py#L21-L23)

**Section sources**
- [pyproject.toml:1-69](file://pyproject.toml#L1-L69)
- [requirements.txt:1-15](file://src/qmt_bridge/requirements.txt#L1-L15)

## Performance Considerations
- Concurrency control: The semaphore prevents overwhelming the Windows VM and QMT terminal; fast-fail returns 429 to encourage client-side backoff.
- Timeouts: Operation-level and API-level timeouts protect against hanging calls; connect timeout guards startup.
- Event streaming: Simple polling of a thread-safe queue; can evolve to asyncio.Queue or more event-driven mechanisms for higher throughput.
- Data transformation: Market data conversion from DataFrame-like structures to JSON arrays adds CPU overhead; consider batching and caching strategies where appropriate.
- Reconnection: Periodic background reconnection minimizes downtime; deduplication avoids duplicate events.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and strategies:
- Connection failures: Startup timeout logs indicate QMT connect issues; check MINI_QMT_PATH and ACCOUNT_ID.
- Trading disabled: 403 responses when TRADING_ENABLED is False; enable only in controlled environments.
- Unavailable data: Empty bars or fields may indicate missing history; use explicit download endpoints or ensure download=True for intraday periods.
- WebSocket disconnects: Errors logged; client SDK reconnects automatically with backoff.
- Reconnect gaps: After reconnect, missed orders/trades are synced; verify dedup sets and queue consumption.

Operational tips:
- Use health endpoint to verify connectivity.
- Inspect X-Trace-Id and X-Response-Time-ms headers for request tracing and latency analysis.
- Review structured logs in logs/service.log for detailed diagnostics.

**Section sources**
- [main.py:44-59](file://src/qmt_bridge/main.py#L44-L59)
- [api.py:75-101](file://src/qmt_bridge/app/routers/api.py#L75-L101)
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

## Conclusion
The QMT Gate system cleanly separates concerns across presentation, business logic, and adapter layers, enabling robust exposure of QMT capabilities via standard APIs. Singleton connection management ensures stable state, while event-driven streaming supports real-time updates. Timeout and concurrency controls protect backend resources, and centralized configuration plus structured logging improve operational visibility. The SDK simplifies client integration with retries and convenient methods. Together, these design choices deliver a reliable, scalable bridge between external applications and the QMT terminal.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### System Boundaries and Integration Patterns
- External boundary: HTTP and WebSocket endpoints exposed by FastAPI.
- Internal boundary: QMTService encapsulates all QMT interactions; adapters isolate xtquant specifics.
- Integration patterns:
  - Request-response for REST endpoints.
  - Event streaming via WebSocket for real-time updates.
  - Callback-driven event ingestion from QMT into a queue for decoupled consumption.

```mermaid
graph TB
Client["Clients"] --> API["FastAPI Endpoints"]
API --> Svc["QMTService"]
Svc --> XTQ["xtquant"]
XTQ --> QMT["QMT Terminal"]
Svc --> Queue["Event Queue"]
Queue --> WS["WebSocket Stream"]
WS --> Client
```

**Diagram sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:488-603](file://src/qmt_bridge/app/services/qmt_handler.py#L488-L603)

### Security Considerations
- TRADING_ENABLED gate prevents accidental live trading.
- Default binding to loopback reduces exposure; configure HOST carefully.
- Sensitive configuration loaded from environment/.env; logs mask account identifiers.
- No authentication in current implementation; deploy behind trusted networks or add auth middleware.

**Section sources**
- [config.py:92-105](file://src/qmt_bridge/app/core/config.py#L92-L105)
- [config.py:160-174](file://src/qmt_bridge/app/core/config.py#L160-L174)
- [README.md:73-78](file://README.md#L73-L78)