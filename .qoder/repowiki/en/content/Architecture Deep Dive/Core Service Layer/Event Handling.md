# Event Handling

<cite>
**Referenced Files in This Document**
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [main.py](file://src/qmt_bridge/main.py)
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
This document explains the event-driven architecture that captures QMT callbacks and bridges them to WebSocket clients. It covers:
- How QMT callback methods transform raw events into standardized messages
- The thread-safe queue mechanism decoupling callback processing from WebSocket delivery
- Deduplication strategies to prevent duplicate events after reconnection
- The event message structure, timestamps, and data payloads
- Synchronization via missed-order sync during disconnections
- Examples of event processing patterns, error handling, and debugging techniques

## Project Structure
The event pipeline spans three layers:
- Callback layer: receives QMT events in a background thread and enqueues normalized messages
- Queue layer: a thread-safe queue buffers events for asynchronous consumers
- Delivery layer: a WebSocket endpoint polls the queue and forwards events to connected clients

```mermaid
graph TB
subgraph "QMT Layer"
XT["XtQuantTrader"]
end
subgraph "Bridge Service"
CB["QMTService<br/>Callbacks"]
Q["queue.Queue"]
end
subgraph "API Layer"
WS["WebSocket Endpoint"]
end
subgraph "Clients"
C1["WS Client A"]
C2["WS Client B"]
end
XT --> CB
CB --> Q
Q --> WS
WS --> C1
WS --> C2
```

**Diagram sources**
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)

**Section sources**
- [main.py:30-64](file://src/qmt_bridge/main.py#L30-L64)
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)

## Core Components
- QMTService: Singleton service implementing XtQuantTraderCallback; owns connection lifecycle, order/trade queries, and event callbacks; maintains deduplication sets and a thread-safe queue.
- WebSocket endpoint: Accepts connections and continuously polls the queue to send events to clients.
- SDK client: Demonstrates how external applications consume the WebSocket event stream and route events to user callbacks.

Key responsibilities:
- Transform QMT objects into JSON-friendly event messages with type, timestamp, and data
- Decouple callback execution (threaded) from network I/O (async) using queue.Queue
- Ensure idempotent delivery across reconnects using _pushed_order_ids and _pushed_trade_keys
- Catch up on missed events after reconnect by querying current state and diffing against pushed sets

**Section sources**
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

## Architecture Overview
The system uses an event-driven pattern:
- QMT calls back into QMTService in its own thread
- Callbacks normalize data and enqueue events
- A single WebSocket consumer reads from the queue and broadcasts to all clients
- On disconnect, a background thread attempts reconnect and then synchronizes missed events

```mermaid
sequenceDiagram
participant QMT as "QMT Engine"
participant Svc as "QMTService"
participant Q as "queue.Queue"
participant API as "WebSocket Endpoint"
participant Client as "WS Client"
QMT->>Svc : on_stock_order / on_stock_trade / on_stock_asset / errors
Svc->>Svc : build event {type, timestamp, data}
Svc->>Q : put(event)
loop per client
API->>Q : get_nowait()
alt event available
API-->>Client : send_json(event)
else no event
API->>API : sleep(0.01)
end
end
```

**Diagram sources**
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)

## Detailed Component Analysis

### QMTService: Callbacks and Event Normalization
QMTService implements the following callbacks:
- on_stock_order: Transforms order updates into ORDER_UPDATE events
- on_stock_trade: Transfills trade reports into TRADE_REPORT events
- on_stock_asset: Emits ASSET_UPDATE events for balance changes
- on_order_error: Emits ORDER_ERROR events when orders are rejected
- on_cancel_error: Emits CANCEL_ERROR events when cancellations fail

Each callback:
- Extracts relevant fields from the QMT object
- Builds a standardized event with type, timestamp, and data
- Adds identifiers to deduplication sets
- Enqueues the event into the shared queue

```mermaid
flowchart TD
Start([Callback Entry]) --> BuildEvent["Build event {type, timestamp, data}"]
BuildEvent --> DedupAdd["Add IDs to dedup sets"]
DedupAdd --> Enqueue["Put event into queue.Queue"]
Enqueue --> End([Callback Exit])
```

**Diagram sources**
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)

**Section sources**
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)

### Thread-Safe Queue Mechanism
- Producer: QMT callbacks run in QMT’s callback thread and push events into queue.Queue
- Consumer: WebSocket endpoint runs in FastAPI’s async event loop and polls queue.Queue.get_nowait()
- Decoupling: This design avoids blocking QMT’s callback thread with network I/O and keeps async code free from synchronous blocking calls

Behavior:
- If no event is available, the consumer sleeps briefly and retries
- Multiple clients can connect; each has its own polling loop reading from the same queue

**Section sources**
- [qmt_handler.py:61-69](file://src/qmt_bridge/app/services/qmt_handler.py#L61-L69)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)

### Event Deduplication Strategy
To prevent duplicates after reconnection:
- _pushed_order_ids: set of order IDs already emitted as ORDER_UPDATE
- _pushed_trade_keys: set of composite keys “order_id_traded_time” for trades

When reconnecting:
- Query full list of orders and trades
- For each item not present in the corresponding set, emit a new event and add to the set

```mermaid
flowchart TD
Reconnect([Reconnected]) --> Sync["Query orders and trades"]
Sync --> CheckOrders{"Order ID in _pushed_order_ids?"}
CheckOrders --> |No| EmitOrder["Emit ORDER_UPDATE"]
EmitOrder --> AddOrder["Add order_id to set"]
CheckOrders --> |Yes| SkipOrder["Skip"]
Sync --> CheckTrades{"Trade key in _pushed_trade_keys?"}
CheckTrades --> |No| EmitTrade["Emit TRADE_REPORT"]
EmitTrade --> AddTrade["Add trade_key to set"]
CheckTrades --> |Yes| SkipTrade["Skip"]
```

**Diagram sources**
- [qmt_handler.py:699-754](file://src/qmt_bridge/app/services/qmt_handler.py#L699-L754)

**Section sources**
- [qmt_handler.py:67-69](file://src/qmt_bridge/app/services/qmt_handler.py#L67-L69)
- [qmt_handler.py:699-754](file://src/qmt_bridge/app/services/qmt_handler.py#L699-L754)

### Event Message Structure
All events follow a consistent envelope:
- type: string identifying the event kind (e.g., ORDER_UPDATE, TRADE_REPORT, ASSET_UPDATE, ORDER_ERROR, CANCEL_ERROR, ERROR, INFO)
- timestamp: float representing server time at event creation
- data: dict with payload specific to the event type

Examples of payloads:
- ORDER_UPDATE: includes order_id, status, stock_code, volume, strategy_name, order_remark
- TRADE_REPORT: includes order_id, stock_code, traded_price, traded_volume, traded_time
- ASSET_UPDATE: includes account_id, cash, market_value, total_asset
- ORDER_ERROR: includes order_id, error_id, error_msg, strategy_name, order_remark
- CANCEL_ERROR: includes order_id, order_sysid, error_id, error_msg
- ERROR/INFO: includes human-readable message for connectivity states

These structures are used consistently across callbacks and synchronization logic.

**Section sources**
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)
- [qmt_handler.py:699-754](file://src/qmt_bridge/app/services/qmt_handler.py#L699-L754)
- [models.py:78-92](file://src/qmt_bridge/app/schemas/models.py#L78-L92)

### Synchronization After Disconnection
When QMT disconnects:
- on_disconnected marks the service as disconnected and emits an ERROR event
- A background reconnect thread starts, periodically attempting to reconnect
- On successful reconnect:
  - Subscribes to the account
  - Emits an INFO event indicating reconnection
  - Calls _sync_missed_orders to catch up on missed events

_sync_missed_orders:
- Queries all orders and trades for the day
- Filters out items already seen via deduplication sets
- Emits missing events and records them in the sets

```mermaid
sequenceDiagram
participant QMT as "QMT Engine"
participant Svc as "QMTService"
participant RT as "Reconnect Thread"
participant WS as "WebSocket Endpoint"
QMT->>Svc : on_disconnected()
Svc->>Svc : connected=False
Svc->>WS : queue.put({type : "ERROR", ...})
Svc->>RT : start reconnect loop
RT->>QMT : connect/subscribe
RT->>Svc : connected=True
Svc->>WS : queue.put({type : "INFO", ...})
Svc->>Svc : _sync_missed_orders()
Svc->>WS : queue.put(missing ORDER_UPDATE/TRADE_REPORT)
```

**Diagram sources**
- [qmt_handler.py:605-689](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L689)
- [qmt_handler.py:699-754](file://src/qmt_bridge/app/services/qmt_handler.py#L699-L754)

**Section sources**
- [qmt_handler.py:605-689](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L689)
- [qmt_handler.py:699-754](file://src/qmt_bridge/app/services/qmt_handler.py#L699-L754)

### WebSocket Delivery and Client Consumption
- Server-side: The WebSocket endpoint accepts connections and continuously polls the queue to forward events to clients
- Client-side: The SDK provides listen_events to maintain a long-lived WebSocket connection and route events to user-provided callbacks

```mermaid
sequenceDiagram
participant Client as "SDK Client"
participant WS as "WebSocket Endpoint"
participant Q as "queue.Queue"
participant Svc as "QMTService"
Client->>WS : ws_connect("/ws/events")
loop incoming events
Svc->>Q : put(event)
WS->>Q : get_nowait()
alt event available
WS-->>Client : send_json(event)
Client->>Client : route to on_order_update/on_trade_report
else empty
WS->>WS : sleep(0.01)
end
end
```

**Diagram sources**
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

**Section sources**
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

## Dependency Analysis
- QMTService depends on xtquant.xttrader and xtquant.xttype for trading and callbacks
- API router depends on qmt_service singleton for both HTTP endpoints and event queue access
- Configuration drives timeouts, ports, and feature flags used by main and routers
- SDK depends on aiohttp to connect to the WebSocket endpoint and route events to user callbacks

```mermaid
graph LR
Main["main.py"] --> Router["routers/api.py"]
Router --> Handler["services/qmt_handler.py"]
Handler --> XT["xtquant"]
Router --> Models["schemas/models.py"]
Main --> Config["core/config.py"]
SDK["sdk.py"] --> Router
```

**Diagram sources**
- [main.py:23-27](file://src/qmt_bridge/main.py#L23-L27)
- [api.py:25-27](file://src/qmt_bridge/app/routers/api.py#L25-L27)
- [qmt_handler.py:20-25](file://src/qmt_bridge/app/services/qmt_handler.py#L20-L25)
- [models.py:12-14](file://src/qmt_bridge/app/schemas/models.py#L12-L14)
- [config.py:53-180](file://src/qmt_bridge/app/core/config.py#L53-L180)
- [sdk.py:21-23](file://src/qmt_bridge/sdk.py#L21-L23)

**Section sources**
- [main.py:23-27](file://src/qmt_bridge/main.py#L23-L27)
- [api.py:25-27](file://src/qmt_bridge/app/routers/api.py#L25-L27)
- [qmt_handler.py:20-25](file://src/qmt_bridge/app/services/qmt_handler.py#L20-L25)
- [models.py:12-14](file://src/qmt_bridge/app/schemas/models.py#L12-L14)
- [config.py:53-180](file://src/qmt_bridge/app/core/config.py#L53-L180)
- [sdk.py:21-23](file://src/qmt_bridge/sdk.py#L21-L23)

## Performance Considerations
- The current WebSocket consumer uses a busy-poll loop with short sleeps; this is simple but may increase CPU usage under high throughput
- Consider migrating to asyncio.Queue or event-driven mechanisms to reduce polling overhead
- The queue is thread-safe and suitable for producer-consumer patterns between threaded callbacks and async consumers
- Deduplication sets grow over time; consider periodic cleanup or bounded caches if needed for long-running services

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and debugging techniques:
- No events received:
  - Verify QMT connection status via health endpoint
  - Check logs for “Disconnected, reconnecting...” and subsequent “Reconnected” messages
  - Confirm WebSocket endpoint is accepting connections and polling the queue
- Duplicate events after restart:
  - Ensure deduplication sets are populated before reconnect sync
  - Validate that _sync_missed_orders runs after successful reconnect
- High CPU usage:
  - Review WebSocket polling loop; consider reducing sleep interval or switching to non-blocking queue APIs
- Order errors:
  - Inspect ORDER_ERROR events for error_id and error_msg to diagnose rejection reasons
- Cancel errors:
  - Inspect CANCEL_ERROR events for order_id and error details

Useful logging points:
- Asset updates log masked account info and balances
- Order and cancel errors log warning-level details
- Reconnect attempts log attempt counts and outcomes
- Sync logs report counts of newly synced orders and trades

**Section sources**
- [qmt_handler.py:536-603](file://src/qmt_bridge/app/services/qmt_handler.py#L536-L603)
- [qmt_handler.py:605-689](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L689)
- [qmt_handler.py:699-754](file://src/qmt_bridge/app/services/qmt_handler.py#L699-L754)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

## Conclusion
The QMT Bridge employs a robust, thread-safe event pipeline that transforms QMT callbacks into standardized messages and delivers them to WebSocket clients. Deduplication sets ensure idempotency across reconnects, while a background reconnect mechanism restores connectivity and catches up on missed events. The separation of concerns—callbacks, queue, and delivery—provides resilience and clarity, making it straightforward to extend with new event types or improve performance through more efficient consumption patterns.