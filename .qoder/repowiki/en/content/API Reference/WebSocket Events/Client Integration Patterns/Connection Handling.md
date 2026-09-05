# Connection Handling

<cite>
**Referenced Files in This Document**
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [client_usage.py](file://examples/client_usage.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [sdk_guide.md](file://docs/guides/sdk_guide.md)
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
This document explains how client applications establish, authenticate (via service configuration), and manage the lifecycle of WebSocket connections to the QMT Bridge service. It covers connection setup using QMTClient configuration, automatic reconnection strategies on both client and server sides, health monitoring through heartbeat mechanisms, connection pooling considerations for multiple concurrent connections, resource cleanup to prevent memory leaks, network error handling patterns, timeout configurations, and debugging techniques using logging and diagnostics. Complete code examples are referenced via file paths so you can see proper initialization, graceful shutdown, and error recovery patterns without embedding raw code here.

## Project Structure
The project exposes a REST API and a WebSocket endpoint that stream order updates and trade reports from the underlying QMT system. Clients interact with the service through:
- A Python SDK (QMTClient) that encapsulates HTTP requests and WebSocket event streaming
- An example application demonstrating usage patterns
- A FastAPI router exposing endpoints and the WebSocket channel
- A service layer managing the QMT connection lifecycle, callbacks, and reconnection
- Centralized configuration for timeouts, retries, and operational settings

```mermaid
graph TB
Client["Client Application"] --> SDK["QMTClient (SDK)"]
SDK --> |HTTP| Router["FastAPI Router"]
SDK --> |WebSocket| Router
Router --> Service["QMTService (Singleton)"]
Service --> QMT["QMT/xtquant Terminal"]
Service --> Queue["Event Queue"]
Router --> WS["WebSocket Endpoint"]
WS --> Queue
```

**Diagram sources**
- [sdk.py:62-82](file://src/qmt_bridge/sdk.py#L62-L82)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)

**Section sources**
- [sdk.py:62-82](file://src/qmt_bridge/sdk.py#L62-L82)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)

## Core Components
- QMTClientConfig: Defines host, port, request timeout, retry count, and retry delay used by the SDK.
- QMTClient: Async client wrapping HTTP calls with retry logic and a long-running WebSocket listener with heartbeat.
- QMTService: Singleton managing QMT terminal connection, callbacks, queueing events, and background reconnection.
- FastAPI Router: Exposes REST endpoints and a WebSocket endpoint that fans out events from the shared queue.
- Settings: Centralized configuration for timeouts, retries, concurrency limits, and logging.

Key responsibilities:
- Connection establishment: SDK builds base URLs and WebSocket URL; service connects to QMT terminal.
- Authentication: No per-request token is required; access is controlled by service configuration (e.g., TRADING_ENABLED).
- Lifecycle management: SDK runs a loop to maintain WebSocket connectivity; service manages QMT connection and reconnection.
- Health monitoring: SDK uses aiohttp heartbeat; service emits INFO/ERROR events during reconnects.
- Resource cleanup: SDK stops listening loop; service stops trader and reconnect threads.

**Section sources**
- [sdk.py:37-82](file://src/qmt_bridge/sdk.py#L37-L82)
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

## Architecture Overview
The end-to-end flow for WebSocket event streaming involves:
- Client creates QMTClient with QMTClientConfig and sets callbacks for order updates and trade reports.
- Client starts listen_events(), which opens a WebSocket connection with heartbeat enabled.
- Server-side WebSocket endpoint accepts connections and polls the shared queue for events.
- QMTService receives callbacks from QMT terminal and enqueues events into the queue.
- On disconnect or failure, both client and server implement reconnection strategies.

```mermaid
sequenceDiagram
participant App as "Client App"
participant SDK as "QMTClient"
participant Router as "FastAPI Router"
participant Service as "QMTService"
participant QMT as "QMT Terminal"
App->>SDK : Create QMTClient(config)
App->>SDK : Set on_order_update / on_trade_report
App->>SDK : Start listen_events()
SDK->>Router : ws_connect(ws_url, heartbeat=30)
Router->>Router : accept()
Note over SDK,Router : Heartbeat keeps connection alive
QMT-->>Service : Callbacks (orders/trades/errors)
Service->>Service : Enqueue events to queue
Router->>Service : Poll queue.get_nowait()
Service-->>Router : Event
Router-->>SDK : send_json(event)
SDK-->>App : Invoke registered callbacks
```

**Diagram sources**
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:489-581](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L581)

## Detailed Component Analysis

### QMTClient: Connection Setup, Reconnection, and Cleanup
- Configuration: QMTClientConfig provides host, port, timeout, max_retries, retry_delay. The SDK constructs base_url and ws_url accordingly.
- HTTP retries: _request_json_with_retry implements linear backoff for 5xx/network errors/timeouts; POST to /orders uses single attempt to avoid duplicate orders.
- WebSocket listener: listen_events() opens a persistent connection with heartbeat=30 seconds, processes TEXT messages, handles ERROR types, and logs connection state changes.
- Reconnection strategy: On exceptions, the client sleeps for at least retry_delay before reconnecting, preventing rapid reconnection storms.
- Event routing: _handle_event dispatches ORDER_UPDATE and TRADE_REPORT to user-provided callbacks; supports both sync and async callbacks.
- Graceful shutdown: stop() sets running=False to exit the loop; examples demonstrate task cancellation and setting flags to ensure clean termination.

```mermaid
flowchart TD
Start(["listen_events Entry"]) --> Connect["ws_connect(ws_url, heartbeat=30)"]
Connect --> Loop{"running?"}
Loop --> |Yes| ReadMsg["Read message"]
ReadMsg --> TypeCheck{"Message type"}
TypeCheck --> |TEXT| Handle["Parse JSON and route to callbacks"]
TypeCheck --> |ERROR| Break["Break loop"]
Handle --> Loop
Break --> Close["Connection closed"]
Close --> Retry{"Exception?"}
Retry --> |Yes| Wait["Sleep(max(1.0, retry_delay))"]
Wait --> Connect
Retry --> |No| End(["Exit"])
Loop --> |No| End
```

**Diagram sources**
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

**Section sources**
- [sdk.py:37-82](file://src/qmt_bridge/sdk.py#L37-L82)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)

### QMTService: QMT Connection Lifecycle and Reconnection
- Singleton pattern ensures one QMT connection context per process.
- start(): registers callback, starts trader, connects, subscribes account; if connect fails, starts background reconnect thread.
- stop(): stops reconnect thread, stops trader, marks disconnected.
- Callbacks: on_stock_order, on_stock_trade, on_stock_asset, on_order_error, on_cancel_error enqueue events to queue; on_disconnected triggers reconnect.
- Reconnect mechanism: Background thread attempts reconnect every fixed interval, creates new trader instance, subscribes, replaces old trader, notifies clients, and syncs missed orders/trades after reconnect.

```mermaid
classDiagram
class QMTService {
+account_id
+mini_qmt_path
+session_id
+queue
+connected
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
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [qmt_handler.py:618-754](file://src/qmt_bridge/app/services/qmt_handler.py#L618-L754)

**Section sources**
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [qmt_handler.py:618-754](file://src/qmt_bridge/app/services/qmt_handler.py#L618-L754)

### FastAPI Router: Concurrency Limits, Timeouts, and WebSocket Fan-out
- Concurrency control: Semaphore limits concurrent requests to protect backend resources; fast-fail returns 429 when saturated.
- Timeout layers:
  - Per-operation timeout wraps synchronous QMT calls via asyncio.to_thread with QMT_OPERATION_TIMEOUT.
  - API-level timeout wraps entire request with API_REQUEST_TIMEOUT.
- Error mapping: Converts runtime errors like “not connected” or “unavailable” to 503; other exceptions map to 500; operation/API timeouts map to 504.
- WebSocket endpoint: Accepts connections and continuously polls the shared queue to push events to clients; handles disconnect gracefully.

```mermaid
sequenceDiagram
participant Client as "Client"
participant Router as "FastAPI Router"
participant Service as "QMTService"
participant WS as "WebSocket Endpoint"
Client->>Router : HTTP Request
Router->>Router : Acquire semaphore (limit concurrency)
Router->>Service : Call QMT method (threaded)
Service-->>Router : Result or Exception
Router-->>Client : Response or Error (status codes)
Client->>WS : ws_connect("/ws/events")
WS->>Service : Poll queue.get_nowait()
Service-->>WS : Event
WS-->>Client : send_json(event)
```

**Diagram sources**
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

**Section sources**
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

### Configuration and Timeouts
- Client-side timeouts: QMTClientConfig.timeout controls total HTTP request timeout; WebSocket connection uses socket-level connect timeout and no total timeout to avoid killing long-lived connections.
- Server-side timeouts:
  - QMT_CONNECT_TIMEOUT: Used for initial QMT terminal connection timing.
  - QMT_OPERATION_TIMEOUT: Protects individual QMT operations.
  - API_REQUEST_TIMEOUT: Protects overall API request duration.
- Retries:
  - Client: Linear backoff for 5xx/network errors/timeouts; order POST uses single attempt to prevent duplicates.
  - Server: Fixed-interval reconnect loop for QMT terminal; does not use exponential backoff in current implementation.

**Section sources**
- [sdk.py:37-82](file://src/qmt_bridge/sdk.py#L37-L82)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:423-452](file://src/qmt_bridge/sdk.py#L423-L452)
- [config.py:107-117](file://src/qmt_bridge/app/core/config.py#L107-L117)
- [qmt_handler.py:640-698](file://src/qmt_bridge/app/services/qmt_handler.py#L640-L698)

### Authentication and Access Control
- No per-request authentication tokens are implemented in this codebase.
- Access control is enforced via configuration:
  - TRADING_ENABLED must be True to allow order submission; otherwise, the router returns 403.
  - HOST defaults to loopback; expose only when necessary and secure via deployment/firewall.

**Section sources**
- [config.py:103-105](file://src/qmt_bridge/app/core/config.py#L103-L105)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)

### Connection Pooling Strategies
- HTTP connections: Each SDK request creates a new aiohttp.ClientSession scoped to the request; this avoids session reuse across requests but simplifies timeout handling. For high-throughput scenarios, consider maintaining a shared session pool with connection limits and keep-alive tuning.
- WebSocket connections: The SDK maintains one WebSocket connection per client instance. For multiple concurrent clients, each should run its own QMTClient instance and listen_events() task. Avoid sharing a single WebSocket across tasks to prevent race conditions.
- Server-side concurrency: The router uses a semaphore to limit concurrent QMT operations, protecting the terminal and VM resources.

Recommendations:
- Use a bounded connection pool for HTTP if scaling beyond simple request-per-session patterns.
- Ensure each client has an independent QMTClient and event loop task.
- Monitor server-side semaphore saturation and adjust MAX_CONCURRENT_REQUESTS based on capacity.

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:423-452](file://src/qmt_bridge/sdk.py#L423-L452)
- [api.py:31-52](file://src/qmt_bridge/app/routers/api.py#L31-L52)

### Resource Cleanup and Memory Leak Prevention
- Client-side:
  - Stop listening loop by setting running=False and canceling the task.
  - Ensure callbacks do not hold references to large objects; process events promptly.
- Server-side:
  - QMTService.stop() stops reconnect thread and trader; reconnect thread joins with timeout to avoid hanging.
  - Events are queued via a thread-safe queue; consumers should drain it efficiently to prevent backlog growth.

Best practices:
- Always wrap listen_events() in try/finally to guarantee cleanup.
- Log and monitor queue sizes to detect backpressure early.
- Avoid storing full payloads in long-lived structures unless necessary.

**Section sources**
- [sdk.py:472-476](file://src/qmt_bridge/sdk.py#L472-L476)
- [client_usage.py:255-270](file://examples/client_usage.py#L255-L270)
- [qmt_handler.py:94-100](file://src/qmt_bridge/app/services/qmt_handler.py#L94-L100)
- [qmt_handler.py:632-638](file://src/qmt_bridge/app/services/qmt_handler.py#L632-L638)

### Network Error Handling Patterns
- Client:
  - Catches aiohttp.ClientError and asyncio.TimeoutError; retries with linear backoff for transient failures.
  - Order POST uses single attempt to avoid duplicate submissions.
- Server:
  - Maps “not connected” or “unavailable” to 503; operation/API timeouts to 504; unhandled exceptions to 500.
  - WebSocket endpoint logs disconnects and exits cleanly.

Recovery patterns:
- Client: Reconnect loop with minimum delay to avoid thundering herd.
- Server: Background reconnect thread with fixed interval; after reconnect, sync missed orders/trades to ensure consistency.

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:423-452](file://src/qmt_bridge/sdk.py#L423-L452)
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)
- [qmt_handler.py:605-698](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L698)

### Debugging Techniques
- Logging:
  - Client logs connection attempts, errors, and disconnections.
  - Server logs configuration, connection states, reconnect attempts, and errors.
- Diagnostics:
  - Use get_health() to verify service availability.
  - Inspect queue behavior and event types to validate streaming correctness.
  - Review server logs for timeout and concurrency issues.

Operational tips:
- Enable LOG_TO_FILE for structured JSON logs in production.
- Adjust LOG_LEVEL to DEBUG temporarily for deeper insights.
- Monitor MAX_CONCURRENT_REQUESTS and adjust based on observed saturation.

**Section sources**
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [config.py:32-51](file://src/qmt_bridge/app/core/config.py#L32-L51)
- [config.py:119-133](file://src/qmt_bridge/app/core/config.py#L119-L133)
- [qmt_handler.py:640-698](file://src/qmt_bridge/app/services/qmt_handler.py#L640-L698)

## Dependency Analysis
The following diagram shows key dependencies between components involved in connection handling:

```mermaid
graph LR
Config["Settings (config.py)"] --> Router["Router (api.py)"]
Config --> Service["QMTService (qmt_handler.py)"]
Models["Models (models.py)"] --> Router
Models --> SDK["QMTClient (sdk.py)"]
SDK --> Router
Router --> Service
Service --> QMT["QMT Terminal"]
```

**Diagram sources**
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [api.py:15-27](file://src/qmt_bridge/app/routers/api.py#L15-L27)
- [models.py:12-92](file://src/qmt_bridge/app/schemas/models.py#L12-L92)
- [sdk.py:14-25](file://src/qmt_bridge/sdk.py#L14-L25)
- [qmt_handler.py:14-27](file://src/qmt_bridge/app/services/qmt_handler.py#L14-L27)

**Section sources**
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [api.py:15-27](file://src/qmt_bridge/app/routers/api.py#L15-L27)
- [models.py:12-92](file://src/qmt_bridge/app/schemas/models.py#L12-L92)
- [sdk.py:14-25](file://src/qmt_bridge/sdk.py#L14-L25)
- [qmt_handler.py:14-27](file://src/qmt_bridge/app/services/qmt_handler.py#L14-L27)

## Performance Considerations
- Timeouts:
  - Configure QMT_OPERATION_TIMEOUT and API_REQUEST_TIMEOUT to balance responsiveness and reliability.
  - Avoid setting total WebSocket timeouts; rely on heartbeat and socket-level connect timeouts.
- Retries:
  - Tune max_retries and retry_delay in QMTClientConfig to match network stability and business constraints.
  - Order POST uses single attempt to prevent duplicate orders; handle idempotency at the application level if needed.
- Concurrency:
  - Adjust MAX_CONCURRENT_REQUESTS to match VM/QMT capacity; monitor 429 responses to gauge saturation.
- Data volume:
  - Batch market data queries reduce overhead; prefer batch endpoints for large datasets.
- Memory:
  - Process events promptly; avoid retaining large payloads in callbacks or queues.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- Cannot connect to QMT terminal:
  - Verify ACCOUNT_ID and MINI_QMT_PATH; check TRADING_ENABLED if placing orders.
  - Review server logs for connection errors and reconnect attempts.
- Frequent WebSocket disconnects:
  - Check network stability; increase retry_delay on client side.
  - Ensure heartbeat is enabled and firewall allows long-lived connections.
- High latency or timeouts:
  - Increase QMT_OPERATION_TIMEOUT or API_REQUEST_TIMEOUT cautiously.
  - Reduce concurrent requests or scale backend resources.
- Missing events after reconnect:
  - Confirm server-side sync of missed orders/trades; inspect queue for backlogs.

Diagnostics:
- Use get_health() to verify service status.
- Enable detailed logging and review structured logs for timestamps and levels.
- Monitor queue size and consumer throughput to detect bottlenecks.

**Section sources**
- [config.py:107-117](file://src/qmt_bridge/app/core/config.py#L107-L117)
- [sdk.py:423-452](file://src/qmt_bridge/sdk.py#L423-L452)
- [qmt_handler.py:605-698](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L698)

## Conclusion
The QMT Bridge provides a robust foundation for client applications to connect via HTTP and WebSocket, with clear separation of concerns between SDK, router, and service layers. The SDK offers configurable timeouts, retries, and a resilient WebSocket listener with heartbeat. The server enforces concurrency limits, maps errors consistently, and manages QMT connection lifecycle with background reconnection and event synchronization. By following the recommended configurations, error handling patterns, and resource cleanup procedures, clients can achieve reliable, scalable, and maintainable connections to the QMT Bridge service.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Example References
- Basic query and trading examples: [client_usage.py:11-190](file://examples/client_usage.py#L11-L190)
- WebSocket event streaming example: [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)
- SDK guide with configuration and best practices: [sdk_guide.md:9-24](file://docs/guides/sdk_guide.md#L9-L24), [sdk_guide.md:135-152](file://docs/guides/sdk_guide.md#L135-L152)

**Section sources**
- [client_usage.py:11-190](file://examples/client_usage.py#L11-L190)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)
- [sdk_guide.md:9-24](file://docs/guides/sdk_guide.md#L9-L24)
- [sdk_guide.md:135-152](file://docs/guides/sdk_guide.md#L135-L152)