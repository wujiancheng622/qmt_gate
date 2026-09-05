# Event Processing

<cite>
**Referenced Files in This Document**
- [main.py](file://src/qmt_bridge/main.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [client_usage.py](file://examples/client_usage.py)
- [test_production_contract.py](file://tests/test_production_contract.py)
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
This document explains the event processing patterns implemented in the QMT Bridge system for order updates and trade reports. It covers message parsing, event routing, business logic boundaries, asynchronous event handling via callbacks, ordering guarantees under high-frequency conditions, conflict resolution strategies for concurrent events, custom handler implementation, processing pipelines, persistence patterns for audit trails, memory management for high-volume streams, backpressure techniques, filtering, testing, and debugging guidance.

The system exposes:
- HTTP endpoints for trading and data queries
- A WebSocket stream that pushes ORDER_UPDATE and TRADE_REPORT events to clients
- An SDK that connects to the service and routes events to user-provided callbacks

## Project Structure
The event pipeline spans several layers:
- Service entrypoint initializes lifecycle and middleware
- API router defines HTTP endpoints and a WebSocket endpoint
- QMT adapter receives native callbacks from the trading engine and enqueues events
- WebSocket consumer reads from the queue and forwards events to connected clients
- SDK client connects to the WebSocket and dispatches events to registered callbacks

```mermaid
graph TB
subgraph "Client"
SDK["QMTClient (SDK)"]
end
subgraph "Service"
Main["FastAPI App (main.py)"]
Router["HTTP/WebSocket Routers (api.py)"]
Handler["QMTService (qmt_handler.py)"]
Config["Settings (config.py)"]
Models["Models (models.py)"]
end
subgraph "External"
QMT["QMT/xtquant Engine"]
end
SDK --> Router
Router --> Handler
Handler --> QMT
Handler --> |queue| Router
Router --> |WebSocket| SDK
Main --> Router
Router --> Config
Router --> Models
```

**Diagram sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [models.py:78-92](file://src/qmt_bridge/app/schemas/models.py#L78-L92)

**Section sources**
- [main.py:1-121](file://src/qmt_bridge/main.py#L1-L121)
- [api.py:1-377](file://src/qmt_bridge/app/routers/api.py#L1-L377)
- [qmt_handler.py:1-759](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L759)
- [config.py:1-180](file://src/qmt_bridge/app/core/config.py#L1-L180)
- [models.py:1-92](file://src/qmt_bridge/app/schemas/models.py#L1-L92)

## Core Components
- QMTService: Singleton adapter over xtquant; manages connection lifecycle, submits orders, queries state, and implements callback methods that enqueue events.
- API Router: FastAPI endpoints with concurrency limits, timeouts, error mapping, and a WebSocket endpoint that polls the event queue.
- SDK Client: Async HTTP client with retry/backoff and a WebSocket listener that routes events to user callbacks.
- Configuration: Centralized settings including timeouts, retries, logging, and safety switches.
- Models: Shared request/response/event schemas used by both server and SDK.

Key responsibilities:
- Message parsing: JSON payloads parsed at HTTP boundaries; event messages built in QMTService callbacks.
- Event routing: SDK routes events by type to on_order_update or on_trade_report handlers.
- Business logic boundary: API layer validates and gates operations; service layer performs domain calls; SDK provides convenience wrappers.

**Section sources**
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [sdk.py:62-82](file://src/qmt_bridge/sdk.py#L62-L82)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [models.py:43-92](file://src/qmt_bridge/app/schemas/models.py#L43-L92)

## Architecture Overview
End-to-end flow for order/trade events:

```mermaid
sequenceDiagram
participant QMT as "QMT/xtquant"
participant Svc as "QMTService (qmt_handler.py)"
participant WS as "WebSocket (api.py)"
participant SDK as "QMTClient (sdk.py)"
QMT->>Svc : Callback (order/trade)
Svc->>Svc : Build event {type, timestamp, data}
Svc->>WS : Put into thread-safe queue
WS->>WS : Poll queue.get_nowait()
WS-->>SDK : send_json(event)
SDK->>SDK : _handle_event(type)
SDK-->>SDK : Invoke registered callback (sync or async)
```

**Diagram sources**
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [sdk.py:423-470](file://src/qmt_bridge/sdk.py#L423-L470)

## Detailed Component Analysis

### QMTService: Event Production and Reconnection
- Connection lifecycle: start registers callback, connects, subscribes; stop tears down and marks disconnected.
- Order submission: maps price semantics to constants and delegates to trader.
- Query APIs: assets, positions, orders, trades return normalized structures.
- Event callbacks:
  - on_stock_order: builds ORDER_UPDATE event, records pushed order_id for deduplication, enqueues.
  - on_stock_trade: builds TRADE_REPORT event using composite key (order_id + traded_time), enqueues.
  - Asset/error/cancel callbacks: build typed events and enqueue.
- Reconnect mechanism: background thread attempts reconnect every fixed interval, re-subscribes, notifies clients, and syncs missed orders/trades using sets to avoid duplicates.

Ordering and deduplication:
- Events are produced in the order received from QMT callbacks.
- Deduplication uses sets of pushed identifiers to prevent duplicate broadcasts after reconnect.

Conflict resolution strategy:
- For same order updates, later events overwrite earlier state on the client side; the server ensures no duplicates per order_id.
- For trades, composite key prevents duplicate trade reports even if timestamps repeat.

Memory considerations:
- Sets grow with unique IDs; consider periodic pruning or bounded history if needed.

**Section sources**
- [qmt_handler.py:76-100](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L100)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)

#### Class Diagram: QMTService
```mermaid
classDiagram
class QMTService {
+bool connected
+queue Queue
+start()
+stop()
+submit_order(order) int
+get_assets()
+get_positions() List[Dict]
+query_orders(cancelable_only) List[Dict]
+query_trades() List[Dict]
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
- [qmt_handler.py:76-100](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L100)
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)

### API Router: Concurrency Control, Timeouts, and WebSocket Streaming
- Concurrency limiting: global asyncio.Semaphore protects against overwhelming QMT; short wait window returns 429 when saturated.
- Timeout protection:
  - Per-operation timeout for blocking QMT calls via asyncio.to_thread.
  - Overall API request timeout wrapping each route.
- Error mapping:
  - Disconnected/unavailable -> 503
  - Operation/API timeouts -> 504
  - Other runtime errors -> 500
- WebSocket endpoint:
  - Accepts connections and continuously polls the shared queue.
  - Sends JSON events to clients; handles disconnects gracefully.

Backpressure and filtering:
- The semaphore acts as backpressure at the HTTP boundary.
- WebSocket polling is simple; for high throughput, consider asyncio.Queue or rate-limiting per client.

**Section sources**
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

#### Sequence Diagram: HTTP Order Submission
```mermaid
sequenceDiagram
participant C as "Client"
participant R as "Router (api.py)"
participant S as "QMTService (qmt_handler.py)"
participant T as "QMT/xtquant"
C->>R : POST /orders
R->>R : Check TRADING_ENABLED
R->>R : Acquire semaphore (concurrency limit)
R->>S : submit_order(OrderRequest)
S->>T : order_stock(...)
T-->>S : order_id
S-->>R : order_id
R-->>C : 200 {order_id}
```

**Diagram sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)

### SDK Client: Asynchronous Event Handling and Callback Routing
- HTTP requests:
  - Retries only on 5xx/network errors/timeouts with linear backoff.
  - Special handling for order POST to avoid retries on idempotency-sensitive paths.
- WebSocket event listening:
  - Long-lived connection with heartbeat.
  - Parses text messages and routes by event type to registered callbacks.
  - Supports both synchronous and asynchronous callbacks.

Custom event handlers:
- Assign callables to on_order_update and on_trade_report.
- Example usage demonstrates printing order updates and trade reports.

Event ordering guarantees:
- Events are processed in arrival order per connection.
- If multiple consumers connect, each sees its own ordered stream.

Conflict resolution and idempotency:
- SDK does not deduplicate; rely on server-side deduplication and stable order_id/trade keys.

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:423-470](file://src/qmt_bridge/sdk.py#L423-L470)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)

#### Flowchart: SDK Event Routing
```mermaid
flowchart TD
Start(["WebSocket message"]) --> Parse["Parse JSON"]
Parse --> Type{"event.type"}
Type --> |ORDER_UPDATE| CallOrder["Call on_order_update(data)"]
Type --> |TRADE_REPORT| CallTrade["Call on_trade_report(data)"]
Type --> |Other| Ignore["Ignore or log"]
CallOrder --> AwaitCheck{"Is coroutine?"}
CallTrade --> AwaitCheck
AwaitCheck --> |Yes| Await["await result"]
AwaitCheck --> |No| Done["Done"]
Await --> Done
Ignore --> Done
```

**Diagram sources**
- [sdk.py:454-470](file://src/qmt_bridge/sdk.py#L454-L470)

### Data Models and Event Schema
- EventType enum standardizes event types across components.
- EventMessage model documents the structure of WebSocket messages: type, timestamp, data.
- OrderRequest/OrderResponse define order submission contract.

These models ensure consistent parsing and validation between server and SDK.

**Section sources**
- [models.py:78-92](file://src/qmt_bridge/app/schemas/models.py#L78-L92)
- [models.py:43-57](file://src/qmt_bridge/app/schemas/models.py#L43-L57)

## Dependency Analysis
High-level dependencies among modules:

```mermaid
graph LR
Main["main.py"] --> Router["app/routers/api.py"]
Router --> Handler["app/services/qmt_handler.py"]
Router --> Config["app/core/config.py"]
Router --> Models["app/schemas/models.py"]
SDK["sdk.py"] --> Models
SDK --> Router
Handler --> Config
```

**Diagram sources**
- [main.py:23-25](file://src/qmt_bridge/main.py#L23-L25)
- [api.py:22-27](file://src/qmt_bridge/app/routers/api.py#L22-L27)
- [qmt_handler.py:24-25](file://src/qmt_bridge/app/services/qmt_handler.py#L24-L25)
- [sdk.py:23-23](file://src/qmt_bridge/sdk.py#L23-L23)

Coupling and cohesion:
- Router depends on service and config; service depends on config and external xtquant.
- SDK depends on models and aiohttp; it is decoupled from server internals except for protocol contracts.
- Cohesion is strong within each module: routers handle HTTP concerns, service handles trading integration, SDK handles client ergonomics.

Potential circular dependencies:
- None observed; imports are one-directional from higher layers to lower layers.

**Section sources**
- [main.py:23-25](file://src/qmt_bridge/main.py#L23-L25)
- [api.py:22-27](file://src/qmt_bridge/app/routers/api.py#L22-L27)
- [qmt_handler.py:24-25](file://src/qmt_bridge/app/services/qmt_handler.py#L24-L25)
- [sdk.py:23-23](file://src/qmt_bridge/sdk.py#L23-L23)

## Performance Considerations
- Concurrency control:
  - Semaphore limits concurrent QMT operations to protect the Windows VM and terminal.
  - Short acquisition timeout yields fast failure (429) instead of long queues.
- Timeouts:
  - Per-operation and overall API timeouts prevent hanging requests.
- Memory management:
  - Thread-safe queue buffers events; consider bounded size and backpressure if event volume exceeds consumer capacity.
  - Deduplication sets grow indefinitely; implement periodic cleanup or retention policies for long-running services.
- Backpressure:
  - At HTTP layer: semaphore and 429 responses.
  - At WebSocket layer: current polling loop may lag under high load; consider asyncio.Queue with backpressure and per-client throttling.
- Filtering:
  - Extend SDK to support filters (e.g., by stock_code or strategy_id) before invoking callbacks to reduce processing overhead.
- Batch operations:
  - Use batch market data endpoints to reduce round-trips and improve throughput.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and diagnostics:
- QMT not connected:
  - Service raises RuntimeError; router maps to 503.
  - Health endpoint shows connected status.
- WebSocket disconnects:
  - Service emits ERROR event and starts reconnect; INFO event on reconnection.
  - SDK reconnects with exponential backoff based on retry_delay.
- Duplicate events:
  - Server deduplicates by order_id and composite trade keys; verify client-side state updates are idempotent.
- Slow or stalled requests:
  - Check operation and API timeouts; inspect logs for 504 responses.
- High CPU/memory:
  - Review queue growth and set sizes; add bounds or periodic pruning.
  - Add per-client rate limiting if many subscribers exist.

Testing and debugging:
- Unit tests validate behavior without connecting to QMT:
  - Price type selection for orders.
  - Disconnected behavior and HTTP status mapping.
  - Calendar parameter validation.
  - SDK request construction and non-retry behavior for order POST.
- Logging:
  - JSON file logging configured via settings; use structured logs for auditing and analysis.
  - Trace ID and response time headers help correlate requests.

**Section sources**
- [api.py:75-101](file://src/qmt_bridge/app/routers/api.py#L75-L101)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)
- [config.py:119-133](file://src/qmt_bridge/app/core/config.py#L119-L133)
- [test_production_contract.py:38-121](file://tests/test_production_contract.py#L38-L121)
- [test_production_contract.py:154-190](file://tests/test_production_contract.py#L154-L190)

## Conclusion
The QMT Bridge implements a robust event processing pipeline:
- QMTService produces standardized events from trading callbacks and ensures deduplication and reconnection resilience.
- API Router provides controlled access with concurrency limits, timeouts, and a WebSocket stream for real-time events.
- SDK offers an ergonomic client with retries, backoff, and flexible callback-based event handling.

For high-frequency scenarios, extend backpressure at the WebSocket layer, bound memory usage for queues and deduplication sets, and add filtering to process only relevant messages. Persist events to an audit trail by writing serialized events to durable storage alongside existing structured logs.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Custom Event Handlers Example
- Register callbacks on the SDK client to handle ORDER_UPDATE and TRADE_REPORT events.
- Both sync and async handlers are supported; await if the handler returns a coroutine.

Reference example path:
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)

**Section sources**
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)
- [sdk.py:423-470](file://src/qmt_bridge/sdk.py#L423-L470)

### Processing Pipelines for Complex Transformations
- Implement transformation steps in your callback chain:
  - Validate and normalize fields
  - Enrich with additional context (e.g., instrument details)
  - Route to downstream systems (databases, message brokers)
- Ensure idempotency and error handling at each step to maintain consistency.

[No sources needed since this section provides general guidance]

### Event Persistence Patterns for Audit Trails
- Write events to append-only logs or databases with schema matching EventMessage.
- Include correlation IDs (e.g., order_id) and timestamps for traceability.
- Combine with structured JSON logs for machine-readable audit trails.

[No sources needed since this section provides general guidance]

### Testing Event Handlers
- Mock QMTService to simulate events and verify handler behavior.
- Validate HTTP error mappings and timeouts using test utilities.
- Confirm SDK request construction and retry behavior with monkeypatching.

**Section sources**
- [test_production_contract.py:38-121](file://tests/test_production_contract.py#L38-L121)
- [test_production_contract.py:154-190](file://tests/test_production_contract.py#L154-L190)