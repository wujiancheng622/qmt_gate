# Connection Management

<cite>
**Referenced Files in This Document**
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [main.py](file://src/qmt_bridge/main.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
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
This document explains the QMT connection management system implemented in the bridge service. It focuses on how a single QMTService instance is created per process, how connections are initialized and established with XtQuantTrader and StockAccount, how session IDs are generated, and how automatic reconnection works using background threading. It also covers connection state monitoring, error handling for failures, the role of the mini_qmt_path configuration for Windows QMT terminal integration, and provides practical troubleshooting guidance and production best practices.

## Project Structure
The connection lifecycle spans several modules:
- Configuration loads environment variables and validates settings, including the path to the mini QMT user data directory used by the underlying QMT terminal.
- The FastAPI application initializes and starts the QMT service during startup and stops it during shutdown.
- The core QMT service encapsulates the singleton pattern, connection management, callbacks, and reconnection logic.
- The API router exposes HTTP endpoints that call into the service while enforcing concurrency limits and timeouts.
- The SDK provides a client-side wrapper for REST and WebSocket interactions with the service.

```mermaid
graph TB
A["FastAPI App<br/>main.py"] --> B["QMT Service Singleton<br/>qmt_handler.py"]
A --> C["HTTP/WS Router<br/>api.py"]
C --> B
D["Configuration<br/>config.py"] --> B
D --> A
E["SDK Client<br/>sdk.py"] --> C
```

**Diagram sources**
- [main.py:30-64](file://src/qmt_bridge/main.py#L30-L64)
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [sdk.py:62-90](file://src/qmt_bridge/sdk.py#L62-L90)

**Section sources**
- [main.py:30-64](file://src/qmt_bridge/main.py#L30-L64)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [sdk.py:62-90](file://src/qmt_bridge/sdk.py#L62-L90)

## Core Components
- QMTService: Implements the singleton pattern to ensure exactly one connection context per process. It holds the account, mini QMT path, session ID, trader instance, and connection state. It manages start/stop, order submission, queries, market data, callbacks, and automatic reconnection.
- Configuration: Centralizes environment-based settings such as ACCOUNT_ID, MINI_QMT_PATH, TRADING_ENABLED, timeouts, retry parameters, and logging configuration.
- FastAPI Lifespan: Starts the QMT service asynchronously at boot with a timeout guard and stops it gracefully on shutdown.
- API Router: Exposes HTTP endpoints and a WebSocket event stream, wrapping calls to the service with concurrency limiting and timeouts, and mapping errors to appropriate HTTP status codes.
- SDK: Provides an asynchronous client for REST and WebSocket operations, including retries and linear backoff for network errors.

**Section sources**
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [main.py:30-64](file://src/qmt_bridge/main.py#L30-L64)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [sdk.py:62-90](file://src/qmt_bridge/sdk.py#L62-L90)

## Architecture Overview
The connection architecture centers around a single QMTService instance that owns the underlying XtQuantTrader and StockAccount objects. The FastAPI lifespan triggers service initialization and connection establishment. On failure or disconnect, a background thread attempts to reconnect with a fixed interval, creating new trader instances and restoring subscriptions. Events from QMT callbacks are enqueued and delivered via WebSocket to clients.

```mermaid
sequenceDiagram
participant App as "FastAPI App"
participant Svc as "QMTService"
participant Trader as "XtQuantTrader"
participant Acc as "StockAccount"
participant WS as "WebSocket Clients"
App->>Svc : start()
Svc->>Trader : register_callback(self)
Svc->>Trader : start()
Svc->>Trader : connect()
alt Connected
Svc->>Acc : subscribe(account)
Svc-->>App : connected = True
App-->>WS : health returns connected=True
else Not Connected
Svc->>Svc : _start_reconnect()
Note over Svc : Background thread waits and retries
end
```

**Diagram sources**
- [main.py:44-59](file://src/qmt_bridge/main.py#L44-L59)
- [qmt_handler.py:76-93](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L93)
- [qmt_handler.py:617-698](file://src/qmt_bridge/app/services/qmt_handler.py#L617-L698)

## Detailed Component Analysis

### Singleton Pattern and Instance Lifecycle
- Singleton enforcement: The class-level `_instance` ensures only one QMTService exists per process. `__new__` creates the instance once; `__init__` runs initialization only if not already initialized.
- Initialization fields:
  - Account ID from configuration.
  - Mini QMT path from configuration (Windows QMT user data directory).
  - Session ID generated as current timestamp integer.
  - Thread-safe queue for events.
  - Connection flag and reconnection state.
  - XtQuantTrader and StockAccount constructed with mini QMT path and session/account respectively.
- Start flow: Registers callback, starts trader, connects, subscribes account on success, otherwise starts background reconnection.
- Stop flow: Stops reconnection thread, stops trader, marks disconnected.

```mermaid
classDiagram
class QMTService {
+account_id
+mini_qmt_path
+session_id
+queue
+connected
+_reconnect_thread
+_reconnect_stop
+_pushed_order_ids
+_pushed_trade_keys
+start()
+stop()
+submit_order(order) int
+get_assets()
+get_positions() Dict[]
+get_market_data(...)
+on_stock_order(order)
+on_stock_trade(trade)
+on_disconnected()
-_start_reconnect()
-_stop_reconnect()
-_reconnect_loop()
-_sync_missed_orders()
}
class XtQuantTraderCallback
class XtQuantTrader
class StockAccount
QMTService --|> XtQuantTraderCallback : "extends"
QMTService --> XtQuantTrader : "uses"
QMTService --> StockAccount : "uses"
```

**Diagram sources**
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [qmt_handler.py:76-100](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L100)

**Section sources**
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [qmt_handler.py:76-100](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L100)

### Connection Establishment and State Monitoring
- Initialization uses XtQuantTrader(mini_qmt_path, session_id) and StockAccount(account_id).
- Connection is established via trader.connect(). Success sets connected=True and subscribes the account; failure triggers background reconnection.
- Health endpoint exposes connected status for external monitoring.

```mermaid
flowchart TD
Start(["Service start"]) --> Init["Create XtQuantTrader<br/>and StockAccount"]
Init --> Connect["trader.connect()"]
Connect --> Result{"Result == 0?"}
Result --> |Yes| Subscribe["Subscribe account"]
Subscribe --> Connected["connected = True"]
Result --> |No| Reconnect["_start_reconnect()"]
Connected --> Health["Health returns connected=True"]
Reconnect --> Wait["Background thread waits"]
```

**Diagram sources**
- [qmt_handler.py:71-93](file://src/qmt_bridge/app/services/qmt_handler.py#L71-L93)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

**Section sources**
- [qmt_handler.py:71-93](file://src/qmt_bridge/app/services/qmt_handler.py#L71-L93)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

### Automatic Reconnection Mechanism
- Trigger points: Initial connection failure and on_disconnected callback.
- Background thread: Daemon thread runs a loop that sleeps for a fixed interval, then attempts to reconnect.
- Reconnect strategy: Creates a new XtQuantTrader with a fresh session_id, registers callback, starts, and connects. On success, replaces old trader, subscribes account, updates connected flag, notifies via queue, and syncs missed orders/trades.
- Graceful stop: _stop_reconnect sets a stop event and joins the thread with a timeout.

```mermaid
sequenceDiagram
participant Svc as "QMTService"
participant Thread as "Reconnect Thread"
participant Trader as "XtQuantTrader"
Svc->>Thread : _start_reconnect()
loop Until stopped or success
Thread->>Thread : sleep(interval)
Thread->>Svc : generate new session_id
Thread->>Trader : new XtQuantTrader(path, session_id)
Thread->>Trader : register_callback(self)
Thread->>Trader : start()
Thread->>Trader : connect()
alt Connected
Thread->>Svc : replace trader, subscribe, connected=True
Thread-->>Svc : notify via queue
Thread->>Svc : _sync_missed_orders()
Thread-->>Thread : break
else Failed
Thread->>Trader : stop()
Thread-->>Thread : continue loop
end
end
```

**Diagram sources**
- [qmt_handler.py:605-698](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L698)

**Section sources**
- [qmt_handler.py:605-698](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L698)

### Callbacks and Event Flow
- Order update, trade report, asset update, order error, cancel error, and disconnect events are handled by dedicated methods.
- Each callback constructs an event dict and pushes it onto the thread-safe queue for WebSocket consumers.
- Disconnect event sets connected=False, emits an error message, and starts reconnection.

```mermaid
sequenceDiagram
participant QMT as "QMT Terminal"
participant Svc as "QMTService"
participant Queue as "Event Queue"
participant WS as "WebSocket Server"
QMT-->>Svc : on_stock_order / on_stock_trade / on_stock_asset / on_order_error / on_cancel_error / on_disconnected
Svc->>Queue : put(event)
WS->>Queue : get_nowait()
Queue-->>WS : event
WS-->>Client : send_json(event)
```

**Diagram sources**
- [qmt_handler.py:489-616](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L616)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

**Section sources**
- [qmt_handler.py:489-616](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L616)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

### Relationship Between mini_qmt_path and Windows QMT Integration
- The mini QMT path is read from configuration and passed to XtQuantTrader during both initial creation and reconnection.
- This path typically points to the mini QMT user data directory on Windows, enabling the bridge to integrate with the local QMT terminal.
- Misconfiguration here will cause connection failures and repeated reconnect attempts.

**Section sources**
- [config.py:88-91](file://src/qmt_bridge/app/core/config.py#L88-L91)
- [qmt_handler.py:57-72](file://src/qmt_bridge/app/services/qmt_handler.py#L57-L72)
- [qmt_handler.py:661-668](file://src/qmt_bridge/app/services/qmt_handler.py#L661-L668)

### Error Handling and API Mapping
- Runtime errors indicating disconnection or unavailability are mapped to HTTP 503.
- Operation timeouts map to HTTP 504.
- Unhandled exceptions map to HTTP 500.
- Trading disabled results in HTTP 403.
- Order submission failures return HTTP 400.

```mermaid
flowchart TD
Call["_call_api(fn, args)"] --> Try["Execute fn in thread with timeout"]
Try --> Timeout{"Timeout?"}
Timeout --> |Yes| Map504["Raise HTTP 504"]
Timeout --> |No| CheckConn{"RuntimeError 'not connected'/'unavailable'?"}
CheckConn --> |Yes| Map503["Raise HTTP 503"]
CheckConn --> |No| OtherErr{"Other RuntimeError?"}
OtherErr --> |Yes| Map500["Log and raise HTTP 500"]
OtherErr --> |No| Success["Return result"]
```

**Diagram sources**
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)

**Section sources**
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)

## Dependency Analysis
- QMTService depends on:
  - Configuration for account and mini QMT path.
  - xtquant.xttrader.XtQuantTrader and xtquant.xttype.StockAccount for connection and trading.
  - Threading for background reconnection.
  - Queue for event distribution.
- API router depends on:
  - QMTService for business operations.
  - Settings for concurrency limits and timeouts.
- FastAPI lifespan depends on:
  - QMTService start/stop for lifecycle management.
- SDK depends on:
  - HTTP and WebSocket endpoints exposed by the router.

```mermaid
graph LR
Config["config.Settings"] --> Svc["QMTService"]
Svc --> Trader["XtQuantTrader"]
Svc --> Acc["StockAccount"]
Router["API Router"] --> Svc
App["FastAPI App"] --> Router
App --> Svc
SDK["QMTClient"] --> Router
```

**Diagram sources**
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [main.py:30-64](file://src/qmt_bridge/main.py#L30-L64)
- [sdk.py:62-90](file://src/qmt_bridge/sdk.py#L62-L90)

**Section sources**
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [main.py:30-64](file://src/qmt_bridge/main.py#L30-L64)
- [sdk.py:62-90](file://src/qmt_bridge/sdk.py#L62-L90)

## Performance Considerations
- Concurrency control: The router uses a semaphore to limit concurrent requests, protecting the Windows VM and QMT terminal from overload.
- Timeouts: Separate timeouts protect startup connection, individual QMT operations, and overall API requests.
- Event throughput: The simple polling approach for WebSocket may be sufficient for moderate traffic but can be optimized with async queues for high-throughput scenarios.
- Reconnection frequency: Fixed interval reconnection avoids thundering herds; consider tuning based on environment stability.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- Connection fails at startup:
  - Verify ACCOUNT_ID and MINI_QMT_PATH are correctly set.
  - Ensure the QMT terminal is installed and accessible at the configured path.
  - Check logs for connection errors and adjust QMT_CONNECT_TIMEOUT if necessary.
- Frequent disconnects:
  - Inspect on_disconnected logs and reconnect attempt counts.
  - Validate network stability and QMT terminal availability.
  - Confirm that reconnection thread is running and not being stopped prematurely.
- Orders not submitted:
  - Ensure TRADING_ENABLED is true when submitting real orders.
  - Check that the service reports connected=True in the health endpoint.
  - Review order error callbacks for rejection reasons (e.g., insufficient funds, invalid code).
- Market data empty:
  - For minute-level data, ensure download is enabled or explicitly trigger history download.
  - Verify stock_code format and availability in the configured market.
- WebSocket events delayed:
  - Monitor queue size and consumer latency.
  - Consider optimizing the WebSocket consumer or switching to async queues under load.

Best practices for production:
- Set explicit timeouts for connection, operation, and API requests.
- Use TRADING_ENABLED=false in non-production environments to prevent accidental trades.
- Configure robust logging with JSON formatting for structured analysis.
- Monitor health endpoint and implement alerting on connected=False.
- Ensure proper graceful shutdown to avoid resource leaks.

**Section sources**
- [config.py:76-179](file://src/qmt_bridge/app/core/config.py#L76-L179)
- [qmt_handler.py:76-100](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L100)
- [qmt_handler.py:605-698](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L698)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

## Conclusion
The QMT connection management system implements a robust singleton-backed service that centralizes connection lifecycle, reconnection, and event handling. By leveraging configuration-driven settings, strict timeouts, and clear error mapping, it provides a stable interface for trading and market data operations. Proper configuration of mini_qmt_path and careful monitoring of connection states are essential for reliable production deployments.

[No sources needed since this section summarizes without analyzing specific files]