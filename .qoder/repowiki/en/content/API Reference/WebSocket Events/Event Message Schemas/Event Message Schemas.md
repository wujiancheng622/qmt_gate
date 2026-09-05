# Event Message Schemas

<cite>
**Referenced Files in This Document**
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [reference.md](file://docs/api/reference.md)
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
This document specifies the WebSocket event message schemas and data structures used by the QMT Bridge to stream order status updates, trade reports, asset changes, and error notifications to clients. It defines the JSON structure for each event type, field semantics, validation rules, timestamp format, sequencing guidance, correlation strategies, retry behavior, and acknowledgment patterns. It also covers schema versioning considerations and backward compatibility.

## Project Structure
The event system spans three layers:
- Service layer: builds events from QMT callbacks and pushes them into a thread-safe queue.
- Transport layer: exposes a WebSocket endpoint that reads from the queue and sends messages to connected clients.
- Client SDK: connects to the WebSocket, receives events, and routes them to user-defined handlers.

```mermaid
graph TB
subgraph "Service Layer"
QMT["QMTService<br/>Callbacks"]
Queue["Thread-safe Queue"]
end
subgraph "Transport Layer"
WS["WebSocket Endpoint<br/>(FastAPI)"]
end
subgraph "Client SDK"
SDK["QMTClient<br/>Event Listener"]
end
QMT --> Queue
Queue --> WS
WS --> SDK
```

**Diagram sources**
- [qmt_handler.py:489-615](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L615)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

**Section sources**
- [qmt_handler.py:489-615](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L615)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

## Core Components
- Event envelope: every WebSocket message is a JSON object with fields type, timestamp, and data.
- Event types: ORDER_UPDATE, TRADE_REPORT, ASSET_UPDATE, ORDER_ERROR, CANCEL_ERROR, ERROR (connection-level), INFO (reconnect).
- Data payloads: vary per event type; see detailed sections below.
- Timestamps: Unix epoch seconds as floating-point numbers generated at event creation time.
- Sequencing: events are pushed into a single queue and consumed sequentially by the WebSocket loop; this preserves ordering per connection.
- Correlation: use order_id to correlate order updates and trades; for trades, combine order_id with traded_time to form a unique key when needed.

**Section sources**
- [models.py:78-91](file://src/qmt_bridge/app/schemas/models.py#L78-L91)
- [qmt_handler.py:489-615](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L615)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)

## Architecture Overview
The end-to-end flow for trading events:

```mermaid
sequenceDiagram
participant QMT as "QMT Terminal"
participant SVC as "QMTService"
participant Q as "Queue"
participant API as "WebSocket Endpoint"
participant CLI as "Client SDK"
QMT->>SVC : on_stock_order(order)
SVC->>Q : push ORDER_UPDATE
QMT->>SVC : on_stock_trade(trade)
SVC->>Q : push TRADE_REPORT
API->>Q : get_nowait()
Q-->>API : next event
API->>CLI : send_json(event)
CLI->>CLI : route to handler by event.type
```

**Diagram sources**
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

## Detailed Component Analysis

### Event Envelope Schema
All events share a common envelope:
- type: string enum indicating the event category.
- timestamp: float representing Unix epoch seconds at event creation time.
- data: object whose shape depends on the event type.

Validation notes:
- The envelope is validated by the Pydantic model used by the service layer; clients should expect these three top-level keys.
- Unknown or future event types may be added; clients should ignore unknown types gracefully.

**Section sources**
- [models.py:78-91](file://src/qmt_bridge/app/schemas/models.py#L78-L91)

### Order Status Update (ORDER_UPDATE)
Purpose: Notify clients of order lifecycle changes such as submission, partial fills, full fills, cancellations, rejections, or unknown states.

Fields in data:
- order_id: string identifier of the order.
- status: string describing current order status.
- stock_code: string ticker code.
- volume: integer total order quantity.
- strategy_name: optional string strategy tag.
- order_remark: optional string remark or signal ID.

Validation rules:
- order_id must be present and non-empty.
- status values are derived from underlying order status; consumers should treat unknown values as opaque strings.
- volume must be a positive integer.

Sequencing and correlation:
- Multiple ORDER_UPDATE events can arrive for the same order_id; process them in arrival order.
- Use order_id to correlate subsequent TRADE_REPORT events.

Example payload shape:
{
  "type": "ORDER_UPDATE",
  "timestamp": <float>,
  "data": {
    "order_id": "<string>",
    "status": "<string>",
    "stock_code": "<string>",
    "volume": <int>,
    "strategy_name": "<string>",
    "order_remark": "<string>"
  }
}

**Section sources**
- [qmt_handler.py:489-512](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L512)
- [qmt_handler.py:699-727](file://src/qmt_bridge/app/services/qmt_handler.py#L699-L727)

### Trade Report (TRADE_REPORT)
Purpose: Provide execution details for filled portions of orders.

Fields in data:
- order_id: string identifier of the originating order.
- stock_code: string ticker code.
- traded_price: number price at which the trade executed.
- traded_volume: integer quantity executed.
- traded_time: string timestamp of the trade.

Validation rules:
- All fields must be present.
- traded_volume must be greater than zero.
- traded_price must be a valid numeric value.

Sequencing and correlation:
- Trades are correlated to orders via order_id.
- For deduplication across reconnects, the service uses a composite key of order_id and traded_time.

Example payload shape:
{
  "type": "TRADE_REPORT",
  "timestamp": <float>,
  "data": {
    "order_id": "<string>",
    "stock_code": "<string>",
    "traded_price": <number>,
    "traded_volume": <int>,
    "traded_time": "<string>"
  }
}

**Section sources**
- [qmt_handler.py:514-534](file://src/qmt_bridge/app/services/qmt_handler.py#L514-L534)
- [qmt_handler.py:729-749](file://src/qmt_bridge/app/services/qmt_handler.py#L729-L749)

### Asset Change (ASSET_UPDATE)
Purpose: Signal changes in account assets due to order freezes, executions, or other balance-affecting operations.

Fields in data:
- account_id: string account identifier.
- cash: number available cash balance.
- market_value: number market value of holdings.
- total_asset: number total asset value.

Validation rules:
- All fields must be present.
- Numeric fields must be non-negative where applicable.

Example payload shape:
{
  "type": "ASSET_UPDATE",
  "timestamp": <float>,
  "data": {
    "account_id": "<string>",
    "cash": <number>,
    "market_value": <number>,
    "total_asset": <number>
  }
}

**Section sources**
- [qmt_handler.py:536-558](file://src/qmt_bridge/app/services/qmt_handler.py#L536-L558)

### Error Notifications
There are several error-related event types:

- ORDER_ERROR: Triggered when an order submission is rejected by the broker/QMT (e.g., insufficient funds, invalid symbol, price limits).
  - Fields: order_id, error_id, error_msg, strategy_name, order_remark.
  - Validation: order_id and error_msg must be present; error_id is numeric.

- CANCEL_ERROR: Triggered when a cancel request is rejected (e.g., order already filled or not found).
  - Fields: order_id, order_sysid, error_id, error_msg.
  - Validation: order_id and error_msg must be present; error_id is numeric.

- ERROR (connection-level): Indicates a disconnection from QMT and automatic reconnection attempt.
  - Fields: message describing the state.

- INFO (reconnect): Indicates successful reconnection after a disconnect.
  - Fields: message and attempts count.

Example shapes:
{
  "type": "ORDER_ERROR",
  "timestamp": <float>,
  "data": {
    "order_id": "<string>",
    "error_id": <int>,
    "error_msg": "<string>",
    "strategy_name": "<string>",
    "order_remark": "<string>"
  }
}

{
  "type": "CANCEL_ERROR",
  "timestamp": <float>,
  "data": {
    "order_id": "<string>",
    "order_sysid": "<string>",
    "error_id": <int>,
    "error_msg": "<string>"
  }
}

{
  "type": "ERROR",
  "timestamp": <float>,
  "data": {
    "message": "<string>"
  }
}

{
  "type": "INFO",
  "timestamp": <float>,
  "data": {
    "message": "<string>",
    "attempts": <int>
  }
}

**Section sources**
- [qmt_handler.py:560-615](file://src/qmt_bridge/app/services/qmt_handler.py#L560-L615)

### Timestamp Format
- All events include a timestamp field as a floating-point number representing Unix epoch seconds at the moment the event was created.
- Consumers should treat timestamps as approximate and rely on event ordering for sequence within a session.

**Section sources**
- [qmt_handler.py:500-503](file://src/qmt_bridge/app/services/qmt_handler.py#L500-L503)
- [qmt_handler.py:523-526](file://src/qmt_bridge/app/services/qmt_handler.py#L523-L526)
- [qmt_handler.py:548-551](file://src/qmt_bridge/app/services/qmt_handler.py#L548-L551)

### Event Sequencing and Ordering
- Events are produced by QMT callbacks and enqueued in a thread-safe queue.
- The WebSocket endpoint consumes events one-by-one using a non-blocking poll loop and sends them immediately to the client.
- This design ensures strict per-connection ordering of events as they are received from the server.

**Section sources**
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)

### Correlation IDs
- Primary correlation key for order-related events is order_id.
- For trade deduplication during reconnects, the service constructs a composite key from order_id and traded_time.
- Clients can use order_id to group related ORDER_UPDATE and TRADE_REPORT events.

**Section sources**
- [qmt_handler.py:517-521](file://src/qmt_bridge/app/services/qmt_handler.py#L517-L521)
- [qmt_handler.py:732-736](file://src/qmt_bridge/app/services/qmt_handler.py#L732-L736)

### Retry Mechanisms and Reconnection
- If QMT disconnects, the service emits an ERROR event and starts a background reconnection loop that periodically attempts to reconnect.
- On successful reconnection, an INFO event is emitted with the number of attempts.
- After reconnect, the service queries missed orders and trades and replays any not previously pushed, ensuring no loss of critical updates.

```mermaid
flowchart TD
Start(["Disconnect Detected"]) --> EmitErr["Emit ERROR event"]
EmitErr --> ReconnectLoop["Start reconnect loop"]
ReconnectLoop --> TryConnect{"Connect success?"}
TryConnect --> |No| Wait["Wait interval"] --> ReconnectLoop
TryConnect --> |Yes| SyncMissed["Query missed orders/trades"]
SyncMissed --> EmitInfo["Emit INFO event with attempts"]
EmitInfo --> End(["Resume normal streaming"])
```

**Diagram sources**
- [qmt_handler.py:605-689](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L689)
- [qmt_handler.py:699-754](file://src/qmt_bridge/app/services/qmt_handler.py#L699-L754)

**Section sources**
- [qmt_handler.py:605-689](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L689)
- [qmt_handler.py:699-754](file://src/qmt_bridge/app/services/qmt_handler.py#L699-L754)

### Message Acknowledgment Pattern
- The current WebSocket implementation does not require explicit acknowledgments from clients.
- Reliability is achieved through:
  - Strict ordering per connection.
  - Deduplication keys for trades during reconnect.
  - Replay of missed orders and trades after reconnection.
- Clients should handle transient network errors by reconnecting; the server will resume streaming and replay missed events where possible.

**Section sources**
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [qmt_handler.py:699-754](file://src/qmt_bridge/app/services/qmt_handler.py#L699-L754)

### Schema Versioning and Backward Compatibility
- The envelope includes a type field that allows adding new event categories without breaking existing clients.
- New fields may be added to data objects; clients should ignore unknown fields.
- Existing fields are preserved; removal or renaming requires careful deprecation planning.
- Recommended practice:
  - Treat type as stable and well-documented.
  - Add new fields with default values where applicable.
  - Avoid removing fields until all known clients have migrated.

[No sources needed since this section provides general guidance]

## Dependency Analysis
The event pipeline depends on:
- QMT callback interface to produce events.
- A thread-safe queue to decouple producers and consumer.
- FastAPI WebSocket endpoint to consume and forward events.
- Client SDK to connect and route events to handlers.

```mermaid
graph LR
Callbacks["QMT Callbacks"] --> Queue["Queue"]
Queue --> WS["WebSocket Endpoint"]
WS --> SDK["Client SDK"]
```

**Diagram sources**
- [qmt_handler.py:489-615](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L615)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

**Section sources**
- [qmt_handler.py:489-615](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L615)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

## Performance Considerations
- The WebSocket loop polls the queue with a small sleep to avoid busy-waiting while keeping latency low.
- High-throughput scenarios may benefit from switching to an async queue or more event-driven architecture.
- Reconnection logic runs in a background daemon thread and does not block event streaming.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and diagnostics:
- No events received:
  - Verify WebSocket connection to ws://host:port/api/v1/ws/events.
  - Check for ERROR/INFO events indicating connectivity issues.
- Duplicate trades after reconnect:
  - Ensure your client deduplicates using order_id + traded_time.
- Missing orders after reconnect:
  - Confirm the server’s sync mechanism has replayed missed orders; check INFO events for attempt counts.
- Frequent disconnects:
  - Inspect logs for QMT connection failures and adjust timeouts if necessary.

**Section sources**
- [qmt_handler.py:605-689](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L689)
- [qmt_handler.py:699-754](file://src/qmt_bridge/app/services/qmt_handler.py#L699-L754)

## Conclusion
The QMT Bridge streams standardized WebSocket events for order updates, trade reports, asset changes, and errors. Each event follows a consistent envelope with type, timestamp, and data. The system ensures ordering, supports reconnection with replay, and provides correlation via order_id. Clients should implement robust handling for unknown fields and future event types to maintain backward compatibility.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### WebSocket Endpoint Reference
- URL: ws://<host>:<port>/api/v1/ws/events
- Events: ORDER_UPDATE, TRADE_REPORT, ASSET_UPDATE, ORDER_ERROR, CANCEL_ERROR, ERROR, INFO

**Section sources**
- [reference.md:216-223](file://docs/api/reference.md#L216-L223)

### Client Event Routing
The SDK routes events to user-provided callbacks based on event type:
- ORDER_UPDATE -> on_order_update(data)
- TRADE_REPORT -> on_trade_report(data)
- Other types are ignored by default but can be extended.

**Section sources**
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)