# WebSocket Events

<cite>
**Referenced Files in This Document**
- [main.py](file://src/qmt_bridge/main.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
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
This document provides detailed API documentation for the real-time event streaming endpoint at /api/v1/ws/events. It explains how clients establish a WebSocket connection, the message format and event types delivered over the stream, and how the server efficiently pushes events using a polling loop with queue.get_nowait() and asyncio.sleep(0.01). It also covers timestamp handling, error scenarios, client implementation patterns (subscription, disconnection handling, retry logic), and performance considerations for high-frequency event processing and memory management.

## Project Structure
The WebSocket event streaming is implemented across several modules:
- FastAPI application entrypoint and lifespan management
- HTTP and WebSocket route definitions
- QMT service adapter that receives callbacks from the trading system and enqueues events
- Configuration and data models
- SDK for client-side consumption including WebSocket listening

```mermaid
graph TB
Client["Client App"] --> WS["WebSocket Endpoint<br/>/api/v1/ws/events"]
WS --> Handler["QMTService<br/>Event Queue"]
Handler --> QMT["QMT/xtquant Trader"]
WS --> |send_json| Client
Handler --> |queue.put| WS
```

**Diagram sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:35-759](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L759)

**Section sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

## Core Components
- WebSocket endpoint: Accepts connections and continuously polls the shared event queue to push messages to connected clients.
- QMT service: A singleton that manages the QMT connection, subscribes to account updates, and routes callbacks into a thread-safe queue.
- Event models: Standardized message structure with type, timestamp, and data fields.
- SDK: Provides a client with built-in WebSocket listening, event routing to user callbacks, and robust reconnection behavior.

Key responsibilities:
- Connection establishment and lifecycle management
- Efficient event delivery via non-blocking queue polling
- Robust error handling and reconnection
- Clear event schema for consumers

**Section sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:35-759](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L759)
- [models.py:78-92](file://src/qmt_bridge/app/schemas/models.py#L78-L92)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

## Architecture Overview
The event pipeline connects the QMT trading system to WebSocket clients through an asynchronous FastAPI endpoint and a thread-safe queue.

```mermaid
sequenceDiagram
participant C as "Client"
participant F as "FastAPI WS Endpoint"
participant S as "QMTService"
participant Q as "Thread-safe Queue"
participant T as "QMT/xtquant"
C->>F : "Connect ws : //host : port/api/v1/ws/events"
F->>F : "accept()"
loop "Polling Loop"
F->>Q : "get_nowait()"
alt "Event available"
Q-->>F : "event"
F->>C : "send_json(event)"
else "Queue empty"
F->>F : "asyncio.sleep(0.01)"
end
end
Note over T,F : "QMT callbacks enqueue events"
T-->>S : "on_stock_order/on_stock_trade/etc."
S->>Q : "queue.put(event)"
```

**Diagram sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)

## Detailed Component Analysis

### WebSocket Endpoint (/api/v1/ws/events)
- Establishes a WebSocket connection and enters a continuous loop.
- Uses queue.get_nowait() to avoid blocking when no events are present.
- On Empty, sleeps briefly (asyncio.sleep(0.01)) to yield control and reduce CPU usage.
- Sends each event to the client via send_json.
- Handles WebSocketDisconnect gracefully by logging and exiting the loop.

```mermaid
flowchart TD
Start(["WS Connect"]) --> Accept["Accept Connection"]
Accept --> Loop{"Loop"}
Loop --> TryGet["Try get_nowait() from queue"]
TryGet --> |Event| Send["send_json(event)"]
Send --> Loop
TryGet --> |Empty| Sleep["asyncio.sleep(0.01)"]
Sleep --> Loop
Loop --> |Disconnect| End(["Close"])
```

**Diagram sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

**Section sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

### QMT Service and Event Callbacks
- Singleton QMTService maintains the QMT connection and subscribes to account events.
- Callbacks convert raw QMT objects into standardized event dictionaries and push them into a thread-safe queue.
- Supports order updates, trade reports, asset changes, and error notifications.
- Includes reconnect logic with missed data synchronization after reconnection.

```mermaid
classDiagram
class QMTService {
+start()
+stop()
+submit_order(order)
+get_assets()
+get_positions()
+query_orders(cancelable_only)
+query_trades()
-_pushed_order_ids : Set
-_pushed_trade_keys : Set
-_reconnect_thread
-_reconnect_stop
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
- [qmt_handler.py:35-759](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L759)

**Section sources**
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)
- [qmt_handler.py:605-755](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L755)

### Event Message Structure and Types
All events follow a consistent schema:
- type: One of ORDER_UPDATE, TRADE_REPORT, ERROR, INFO (INFO used for reconnection status)
- timestamp: Float representing time.time() at event creation
- data: Dictionary containing event-specific fields

Event types and payloads:
- ORDER_UPDATE: Order status changes
  - Fields: order_id, status, stock_code, volume, strategy_name, order_remark
- TRADE_REPORT: Trade execution details
  - Fields: order_id, stock_code, traded_price, traded_volume, traded_time
- ASSET_UPDATE: Account asset changes
  - Fields: account_id, cash, market_value, total_asset
- ORDER_ERROR: Order submission errors
  - Fields: order_id, error_id, error_msg, strategy_name, order_remark
- CANCEL_ERROR: Cancel request errors
  - Fields: order_id, order_sysid, error_id, error_msg
- ERROR: Disconnection notification
  - Fields: message
- INFO: Reconnection status
  - Fields: message, attempts

Timestamp handling:
- Each event sets timestamp to time.time() at creation time in the callback or sync routine.
- Clients should treat timestamps as epoch seconds and can use them for ordering or deduplication if needed.

Error scenarios:
- Disconnection triggers an ERROR event with a message indicating reconnection is starting.
- After successful reconnection, an INFO event includes attempt count.
- Missed orders/trades during downtime are synchronized post-reconnect and pushed as standard events.

**Section sources**
- [models.py:78-92](file://src/qmt_bridge/app/schemas/models.py#L78-L92)
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)
- [qmt_handler.py:605-755](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L755)

### Client Implementation Examples
The SDK provides a robust client for subscribing to real-time events, handling disconnections, and implementing retry logic.

Key behaviors:
- listen_events establishes a long-lived WebSocket connection with heartbeat and handles text messages.
- Routes events to user-provided callbacks based on event.type.
- Implements exponential backoff-like retry delay on connection failures.
- Supports stopping the listener cleanly.

Example usage pattern:
- Configure QMTClientConfig with host/port and timeouts.
- Assign on_order_update and on_trade_report callbacks.
- Run listen_events in a background task.
- Handle cancellation and stop flags to exit gracefully.

Reference example:
- See the WebSocket example demonstrating subscription and graceful shutdown.

**Section sources**
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)

## Dependency Analysis
The WebSocket flow depends on:
- FastAPI router exposing the endpoint
- QMTService singleton providing the event queue and callbacks
- Thread-safe queue bridging synchronous QMT callbacks to asynchronous WebSocket sending
- SDK client consuming events asynchronously

```mermaid
graph LR
Router["FastAPI Router<br/>websocket_endpoint"] --> Queue["queue.Queue"]
QMTService["QMTService<br/>callbacks"] --> Queue
Queue --> Router
SDK["QMTClient.listen_events"] --> Router
```

**Diagram sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:35-759](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L759)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

**Section sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:35-759](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L759)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

## Performance Considerations
- Polling efficiency: The endpoint uses queue.get_nowait() to avoid blocking and asyncio.sleep(0.01) to yield control, balancing responsiveness and CPU usage. For very high-frequency events, consider upgrading to asyncio.Queue or an event-driven mechanism to reduce busy-polling overhead.
- Concurrency limits: The HTTP layer enforces MAX_CONCURRENT_REQUESTS to protect the underlying QMT terminal; while this does not directly limit WebSocket throughput, it prevents resource exhaustion that could indirectly affect event delivery.
- Memory management:
  - Ensure clients consume events promptly to prevent queue growth.
  - Avoid heavy processing inside event handlers; offload to background tasks if necessary.
  - Monitor queue size and implement backpressure strategies (e.g., drop oldest events or pause producers) under load.
- Timestamp precision: Using time.time() provides second-level granularity; if sub-second ordering is required, consider higher-resolution timestamps or sequence numbers.
- Reconnection impact: After reconnection, the service synchronizes missed orders and trades, which may cause bursts of events. Clients should handle rapid event ingestion gracefully.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- No events received:
  - Verify QMT connection status via health endpoint and logs.
  - Confirm that the account is subscribed and callbacks are registered.
  - Check that the client’s WebSocket connection is established and not closed prematurely.
- Frequent disconnects:
  - Inspect QMT connectivity and network stability.
  - Review reconnect logs and attempt counts in INFO events.
- High CPU usage:
  - Evaluate event rate and consumer speed; consider batching or throttling downstream processing.
  - If needed, replace queue.get_nowait() polling with asyncio-based queues for better scalability.
- Missing events after downtime:
  - Rely on reconnection sync; ensure clients process all events and do not assume gaps are acceptable.

**Section sources**
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [qmt_handler.py:605-755](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L755)

## Conclusion
The /api/v1/ws/events endpoint provides a straightforward and reliable mechanism for real-time event streaming from the QMT trading system to clients. By combining a thread-safe queue, efficient polling, and robust reconnection logic, the service ensures timely delivery of order updates, trade reports, asset changes, and error notifications. Clients should implement resilient listeners with proper error handling and backoff strategies to maintain stable operation under varying conditions.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### API Reference: WebSocket Events
- Endpoint: ws://host:port/api/v1/ws/events
- Protocol: WebSocket
- Messages: JSON objects with fields type, timestamp, data
- Event types:
  - ORDER_UPDATE: Order status changes
  - TRADE_REPORT: Trade execution details
  - ASSET_UPDATE: Account asset changes
  - ORDER_ERROR: Order submission errors
  - CANCEL_ERROR: Cancel request errors
  - ERROR: Disconnection notification
  - INFO: Reconnection status

**Section sources**
- [models.py:78-92](file://src/qmt_bridge/app/schemas/models.py#L78-L92)
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)
- [qmt_handler.py:605-755](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L755)