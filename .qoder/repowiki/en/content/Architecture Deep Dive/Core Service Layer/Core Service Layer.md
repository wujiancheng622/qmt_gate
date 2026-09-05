# Core Service Layer

<cite>
**Referenced Files in This Document**
- [main.py](file://src/qmt_bridge/main.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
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

## Introduction
This document explains the QMTService core component that provides a single, managed connection to the QMT terminal and exposes trading, market data, and event streaming capabilities via HTTP and WebSocket. It covers:
- Singleton-based connection management to prevent multiple instances connecting to the same account
- Service lifecycle: initialization, connection establishment, automatic reconnection with backoff-like behavior, and graceful shutdown
- Trading operations layer: order submission, cancellation, position queries, and asset management
- Market data abstraction layer wrapping xtquant for historical K-lines, real-time ticks, sector information, instrument details, financial data, dividends, and calendar
- Event-driven architecture using thread-safe queues to bridge QMT callbacks (order updates, trade reports, asset changes) to WebSocket clients
- Error handling strategies, timeout management, and connection state monitoring

## Project Structure
The service is organized into clear layers:
- Entry point and application lifecycle: FastAPI app startup/shutdown, health check, middleware
- API router: HTTP endpoints, concurrency limiting, timeouts, error mapping
- Core service: singleton QMTService managing connection, trading, market data, events, and reconnection
- Schemas: request/response models shared between server and SDK
- Configuration: environment-driven settings, validation, logging setup
- SDK: client wrapper over HTTP/WebSocket APIs with retries and event listening

```mermaid
graph TB
Client["Client / SDK"] --> HTTP["FastAPI Router<br/>/api/v1/*"]
HTTP --> Service["QMTService (Singleton)<br/>Trading + Market Data + Events"]
Service --> QMT["xtquant / QMT Terminal"]
Service --> Queue["Thread-safe Queue"]
Queue --> WS["WebSocket /ws/events"]
Config["Settings<br/>config.py"] --> HTTP
Config --> Service
```

**Diagram sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

**Section sources**
- [main.py:1-121](file://src/qmt_bridge/main.py#L1-L121)
- [api.py:1-377](file://src/qmt_bridge/app/routers/api.py#L1-L377)
- [qmt_handler.py:1-759](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L759)
- [config.py:1-180](file://src/qmt_bridge/app/core/config.py#L1-L180)
- [models.py:1-92](file://src/qmt_bridge/app/schemas/models.py#L1-L92)
- [sdk.py:1-476](file://src/qmt_bridge/sdk.py#L1-L476)

## Core Components
- QMTService (singleton): encapsulates XtQuantTrader lifecycle, trading calls, market data calls, callback queue, and reconnection logic
- API Router: defines REST endpoints, enforces concurrency limits and timeouts, maps errors to HTTP status codes
- Configuration: centralized settings with validation, logging, and environment loading
- Models: Pydantic schemas for requests/responses and event messages
- SDK: asynchronous client with retry logic and WebSocket event listener

Key responsibilities:
- Ensure only one QMT connection exists per process
- Provide robust error handling and timeouts at both API and service layers
- Bridge asynchronous HTTP/WebSocket clients to synchronous QMT callbacks via a thread-safe queue
- Offer comprehensive market data and trading APIs

**Section sources**
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [models.py:17-92](file://src/qmt_bridge/app/schemas/models.py#L17-L92)
- [sdk.py:62-137](file://src/qmt_bridge/sdk.py#L62-L137)

## Architecture Overview
The system follows a layered architecture:
- FastAPI lifespan manages service start/stop with timeouts
- API router applies concurrency control and uniform error mapping
- QMTService implements singleton pattern and wraps xtquant functionality
- Thread-safe queue decouples QMT callbacks from WebSocket broadcasting
- SDK provides a user-friendly interface with retries and event subscription

```mermaid
sequenceDiagram
participant App as "FastAPI App"
participant Router as "API Router"
participant Service as "QMTService"
participant QMT as "XtQuantTrader"
participant WS as "WebSocket Client"
App->>Service : start() on lifespan
Service->>QMT : register_callback()
Service->>QMT : start()
Service->>QMT : connect()
alt connected
Service->>QMT : subscribe(account)
Service-->>App : connected = True
else not connected
Service->>Service : _start_reconnect()
end
Router->>Service : submit_order/get_assets/etc.
Service-->>Router : result or exception
Router-->>WS : push events from queue
```

**Diagram sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [qmt_handler.py:76-93](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L93)
- [api.py:55-101](file://src/qmt_bridge/app/routers/api.py#L55-L101)
- [qmt_handler.py:617-698](file://src/qmt_bridge/app/services/qmt_handler.py#L617-L698)

## Detailed Component Analysis

### QMTService: Singleton Pattern and Connection Management
- Singleton implementation ensures a single instance per process, preventing multiple connections to the same account and avoiding state conflicts
- Initialization sets account, mini-QMT path, session ID, queue, and connection flag; creates XtQuantTrader and StockAccount
- start(): registers callback, starts trader, connects, subscribes account on success; otherwise triggers reconnect
- stop(): stops reconnect thread, stops trader, marks disconnected
- Reconnection: background thread attempts periodic reconnection, replaces old trader, resubscribes, notifies via queue, and syncs missed orders/trades

```mermaid
classDiagram
class QMTService {
-_instance : QMTService
-initialized : bool
-account_id : str
-mini_qmt_path : str
-session_id : int
-queue : Queue
-connected : bool
-_reconnect_thread : Thread
-_reconnect_stop : Event
-_pushed_order_ids : Set
-_pushed_trade_keys : Set
-trader : XtQuantTrader
-account : StockAccount
+__new__()
+__init__()
+start()
+stop()
+submit_order(order) int
+get_assets()
+get_positions() List[Dict]
+get_market_data(...)
+get_tick_data(...)
+get_sector_list()
+get_stock_list_in_sector(sector_name)
+get_instrument_detail(stock_code)
+get_trading_calendar(market,start,end) list[str]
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
+on_order_error(error)
+on_cancel_error(error)
+on_disconnected()
-_start_reconnect()
-_stop_reconnect()
-_reconnect_loop()
-_sync_missed_orders()
}
```

**Diagram sources**
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [qmt_handler.py:76-166](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L166)
- [qmt_handler.py:168-307](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L307)
- [qmt_handler.py:309-486](file://src/qmt_bridge/app/services/qmt_handler.py#L309-L486)
- [qmt_handler.py:489-754](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L754)

**Section sources**
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [qmt_handler.py:76-93](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L93)
- [qmt_handler.py:617-698](file://src/qmt_bridge/app/services/qmt_handler.py#L617-L698)

### Service Lifecycle: Initialization, Connection, Reconnection, Shutdown
- Initialization: singleton created once; configuration loaded; logging configured
- Startup: lifespan invokes qmt_service.start() with timeout protection; on success, subscribed to account; on failure, reconnect started
- Reconnection: daemon thread loops every fixed interval, creates new trader, registers callback, connects, subscribes, replaces old trader, pushes INFO event, and syncs missed orders/trades
- Shutdown: lifespan invokes qmt_service.stop(); stops reconnect thread, stops trader, marks disconnected

```mermaid
flowchart TD
Start([Start]) --> Init["Initialize QMTService"]
Init --> Connect["Connect to QMT"]
Connect --> Connected{"Connected?"}
Connected -- Yes --> Subscribe["Subscribe Account"]
Subscribe --> Ready([Ready])
Connected -- No --> Reconnect["Start Reconnect Loop"]
Reconnect --> Attempt["Attempt Reconnect"]
Attempt --> Success{"Success?"}
Success -- Yes --> Replace["Replace Trader & Subscribe"]
Replace --> Sync["Sync Missed Orders/Trades"]
Sync --> Ready
Success -- No --> Wait["Wait Interval"]
Wait --> Attempt
Ready --> Stop(["Stop"])
Stop --> StopReconnect["Stop Reconnect Thread"]
StopReconnect --> StopTrader["Stop Trader"]
StopTrader --> End([End])
```

**Diagram sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [qmt_handler.py:76-93](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L93)
- [qmt_handler.py:617-698](file://src/qmt_bridge/app/services/qmt_handler.py#L617-L698)
- [qmt_handler.py:699-754](file://src/qmt_bridge/app/services/qmt_handler.py#L699-L754)

**Section sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [qmt_handler.py:76-93](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L93)
- [qmt_handler.py:617-698](file://src/qmt_bridge/app/services/qmt_handler.py#L617-L698)
- [qmt_handler.py:699-754](file://src/qmt_bridge/app/services/qmt_handler.py#L699-L754)

### Trading Operations Layer
- Order submission: validates connection, maps price type (limit vs market), calls xtquant order_stock, returns order id
- Cancellation: validates connection, calls cancel_order_stock
- Position queries: validates connection, queries all positions, converts to dict list
- Asset management: validates connection, queries stock asset, raises if unavailable
- Order/trade queries: validates connection, queries orders/trades, converts to JSON-friendly structures

```mermaid
sequenceDiagram
participant Client as "HTTP Client"
participant Router as "API Router"
participant Service as "QMTService"
participant QMT as "XtQuantTrader"
Client->>Router : POST /api/v1/orders
Router->>Router : Check TRADING_ENABLED
Router->>Service : submit_order(OrderRequest)
Service->>Service : validate connected
Service->>QMT : order_stock(account, code, direction, volume, price_type, price, strategy, remark)
QMT-->>Service : order_id
Service-->>Router : order_id
Router-->>Client : OrderResponse
```

**Diagram sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)

**Section sources**
- [qmt_handler.py:102-166](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L166)
- [qmt_handler.py:302-357](file://src/qmt_bridge/app/services/qmt_handler.py#L302-L357)
- [api.py:105-141](file://src/qmt_bridge/app/routers/api.py#L105-L141)

### Market Data Abstraction Layer
Wraps xtquant functionality to provide:
- Historical K-lines: get_market_data with optional download for minute-level data; transforms DataFrame-style results to bars list
- Real-time ticks: get_full_tick for latest tick data
- Sector information: get_sector_list and get_stock_list_in_sector
- Instrument details: get_instrument_detail
- Financial data: get_financial_data converted to dict structure
- Dividends: get_divid_factors converted to dict structure
- Calendar: get_trading_calendar for SH/SZ markets
- Batch market data: get_market_data_ex with per-stock grouping and numpy/pandas scalar conversion

```mermaid
flowchart TD
Request["Market Data Request"] --> DownloadCheck{"Period requires download?"}
DownloadCheck -- Yes --> Download["download_history_data"]
DownloadCheck -- No --> Query["get_market_data"]
Download --> Query
Query --> Transform["Transform DataFrame to Bars"]
Transform --> Return["Return JSON-friendly structure"]
```

**Diagram sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

**Section sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:252-307](file://src/qmt_bridge/app/services/qmt_handler.py#L252-L307)
- [qmt_handler.py:360-486](file://src/qmt_bridge/app/services/qmt_handler.py#L360-L486)

### Event-Driven Architecture: Callbacks to WebSocket
- QMT callbacks (order updates, trade reports, asset changes, errors) are handled by QMTService methods
- Each callback constructs an event dict with type, timestamp, and data, then puts it into a thread-safe queue
- WebSocket endpoint polls the queue and sends events to connected clients
- Reconnection flow pushes INFO events and syncs missed orders/trades to ensure consistency

```mermaid
sequenceDiagram
participant QMT as "QMT Terminal"
participant Service as "QMTService"
participant Queue as "Thread-Safe Queue"
participant WS as "WebSocket Endpoint"
participant Client as "WebSocket Client"
QMT->>Service : on_stock_order/on_stock_trade/on_stock_asset
Service->>Queue : put(event)
loop Polling
WS->>Queue : get_nowait()
alt event available
WS-->>Client : send_json(event)
else no event
WS->>WS : sleep(0.01)
end
end
```

**Diagram sources**
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

**Section sources**
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

### Error Handling Strategies, Timeout Management, and Connection State Monitoring
- API layer:
  - Concurrency limit via semaphore with fast-fail (429 Too Many Requests)
  - Per-operation timeout via asyncio.wait_for with QMT_OPERATION_TIMEOUT (504 Gateway Timeout)
  - Overall API timeout via asyncio.wait_for with API_REQUEST_TIMEOUT (504 Gateway Timeout)
  - Runtime errors mapped to 503 (not connected/unavailable) or 500 (internal server error)
- Service layer:
  - Connection checks before operations raise RuntimeError if not connected
  - Reconnection loop with fixed interval and error logging
  - Graceful shutdown stops reconnect thread and trader
- Health monitoring:
  - /health endpoint returns connected status
  - WebSocket events include ERROR and INFO messages for disconnection/reconnection

```mermaid
flowchart TD
Request["HTTP Request"] --> Limit["Concurrency Limit"]
Limit --> TimeoutOp["Operation Timeout"]
TimeoutOp --> TimeoutApi["API Timeout"]
TimeoutApi --> Execute["Execute QMT Call"]
Execute --> Success{"Success?"}
Success -- Yes --> Response["Return Result"]
Success -- No --> MapError["Map Error to HTTP Status"]
MapError --> Response
```

**Diagram sources**
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

**Section sources**
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [qmt_handler.py:102-166](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L166)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

## Dependency Analysis
- main.py depends on config, routers, and qmt_service for lifecycle management
- api.py depends on config, models, and qmt_service for routing and error handling
- qmt_handler.py depends on xtquant and config for core functionality
- sdk.py depends on models for client-side request/response types
- All components depend on config for settings and logging

```mermaid
graph LR
Main["main.py"] --> Config["config.py"]
Main --> Api["api.py"]
Main --> Service["qmt_handler.py"]
Api --> Config
Api --> Models["models.py"]
Api --> Service
Service --> Config
Service --> XQ["xtquant"]
SDK["sdk.py"] --> Models
SDK --> Api
```

**Diagram sources**
- [main.py:23-25](file://src/qmt_bridge/main.py#L23-L25)
- [api.py:25-27](file://src/qmt_bridge/app/routers/api.py#L25-L27)
- [qmt_handler.py:20-25](file://src/qmt_bridge/app/services/qmt_handler.py#L20-L25)
- [sdk.py:23-23](file://src/qmt_bridge/sdk.py#L23-L23)

**Section sources**
- [main.py:23-25](file://src/qmt_bridge/main.py#L23-L25)
- [api.py:25-27](file://src/qmt_bridge/app/routers/api.py#L25-L27)
- [qmt_handler.py:20-25](file://src/qmt_bridge/app/services/qmt_handler.py#L20-L25)
- [sdk.py:23-23](file://src/qmt_bridge/sdk.py#L23-L23)

## Performance Considerations
- Concurrency limiting protects QMT terminal from overload; consider tuning MAX_CONCURRENT_REQUESTS based on VM capacity
- Operation timeouts prevent blocking threads indefinitely; adjust QMT_OPERATION_TIMEOUT and API_REQUEST_TIMEOUT for your environment
- Reconnection interval is fixed; for high availability, consider exponential backoff to reduce load during outages
- WebSocket polling uses small sleeps; for high throughput, consider async queues or event-driven patterns
- Market data downloads may be I/O bound; batch requests can reduce overhead

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- Connection failures: check ACCOUNT_ID and MINI_QMT_PATH; verify QMT terminal is running; monitor /health endpoint
- Order submission failures: ensure TRADING_ENABLED is true; check order parameters; review ORDER_ERROR events
- Market data empty: verify stock_code exists; use download=True for minute-level data; check logs for debug output
- WebSocket disconnects: handle reconnection; monitor ERROR events; ensure client reconnects automatically
- Timeouts: increase QMT_OPERATION_TIMEOUT or API_REQUEST_TIMEOUT; investigate slow QMT responses

**Section sources**
- [qmt_handler.py:605-616](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L616)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

## Conclusion
QMTService provides a robust, single-connection foundation for interacting with the QMT terminal through a well-structured API layer. Its singleton pattern prevents state conflicts, while its lifecycle management ensures reliable connectivity with automatic reconnection. The trading and market data abstractions offer a consistent interface over xtquant, and the event-driven architecture enables real-time updates via WebSocket. With comprehensive error handling, timeouts, and monitoring, the service is production-ready for trading applications.

[No sources needed since this section summarizes without analyzing specific files]