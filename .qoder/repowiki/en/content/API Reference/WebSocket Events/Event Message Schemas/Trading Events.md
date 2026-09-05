# Trading Events

<cite>
**Referenced Files in This Document**
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [reference.md](file://docs/api/reference.md)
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
This document describes the trading-related WebSocket events exposed by the QMT Bridge service. It focuses on order status updates, trade executions, and related error signals. You will find:
- Event structures for order submission confirmations, partial fills, full executions, and cancellations
- A lifecycle example using OrderStatus values (SUBMITTED, FILLED, PARTIALLY_FILLED, CANCELLED, REJECTED)
- Field definitions such as order_id, stock_code, price, volume, direction (BUY/SELL), and strategy_id
- Timing and sequence guarantees for trading operations
- Correlation guidance for tracking related events
- Error handling patterns for failed orders

## Project Structure
The event pipeline spans several layers:
- Service layer: receives QMT callbacks and enqueues events
- Router layer: exposes a WebSocket endpoint that pushes queued events to clients
- SDK layer: connects to the WebSocket and routes events to user callbacks
- Schemas: define enums and models used across the system

```mermaid
graph TB
subgraph "QMT / xtquant"
XT["QMT Engine"]
end
subgraph "Bridge Service"
SVC["QMTService<br/>Callbacks & Queue"]
WS["WebSocket Endpoint<br/>(FastAPI)"]
end
subgraph "Client"
SDK["QMTClient<br/>listen_events()"]
APP["Your Strategy App"]
end
XT --> |Callbacks| SVC
SVC --> |queue.put()| WS
WS --> |send_json()| SDK
SDK --> |on_order_update / on_trade_report| APP
```

**Diagram sources**
- [qmt_handler.py:489-581](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L581)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [sdk.py:423-470](file://src/qmt_bridge/sdk.py#L423-L470)

**Section sources**
- [qmt_handler.py:1-12](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L12)
- [api.py:1-13](file://src/qmt_bridge/app/routers/api.py#L1-L13)
- [sdk.py:1-12](file://src/qmt_bridge/sdk.py#L1-L12)

## Core Components
- QMTService: Implements QMT callbacks (order updates, trades, errors) and pushes them into an in-process queue.
- WebSocket Endpoint: Polls the queue and sends JSON messages to connected clients.
- QMTClient: Connects to the WebSocket, parses events, and invokes registered callbacks.
- Models and Enums: Define OrderStatus, Direction, EventType, and standard message shape.

Key responsibilities:
- Convert low-level QMT callback objects into standardized event payloads
- Ensure thread-safe delivery via a queue
- Provide client-side routing to user handlers

**Section sources**
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [sdk.py:62-81](file://src/qmt_bridge/sdk.py#L62-L81)
- [models.py:17-92](file://src/qmt_bridge/app/schemas/models.py#L17-L92)

## Architecture Overview
The event flow is asynchronous and decoupled:
- QMT callbacks run in their own threads and enqueue events
- The FastAPI WebSocket loop reads from the queue and forwards to clients
- The SDK listens and dispatches to application logic

```mermaid
sequenceDiagram
participant QMT as "QMT Engine"
participant SVC as "QMTService"
participant WS as "WebSocket Endpoint"
participant SDK as "QMTClient"
participant APP as "Your App"
QMT->>SVC : on_stock_order(order)
SVC->>SVC : build ORDER_UPDATE payload
SVC->>WS : queue.put(event)
WS->>SDK : send_json(event)
SDK->>APP : on_order_update(data)
QMT->>SVC : on_stock_trade(trade)
SVC->>SVC : build TRADE_REPORT payload
SVC->>WS : queue.put(event)
WS->>SDK : send_json(event)
SDK->>APP : on_trade_report(data)
```

**Diagram sources**
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [sdk.py:423-470](file://src/qmt_bridge/sdk.py#L423-L470)

## Detailed Component Analysis

### Event Types and Structures
All events follow a common envelope:
- type: one of ORDER_UPDATE, TRADE_REPORT, ERROR (and others like ASSET_UPDATE, INFO)
- timestamp: server time when the event was created
- data: event-specific payload

Order Update (ORDER_UPDATE)
- Fields:
  - order_id: string identifier of the order
  - status: order status string (e.g., SUBMITTED, PARTIALLY_FILLED, FILLED, CANCELLED, REJECTED)
  - stock_code: instrument code
  - volume: total order volume
  - strategy_name: optional strategy tag
  - order_remark: optional remark or signal ID

Trade Report (TRADE_REPORT)
- Fields:
  - order_id: associated order
  - stock_code: instrument code
  - traded_price: execution price
  - traded_volume: executed quantity
  - traded_time: execution timestamp

Error Events (ERROR, ORDER_ERROR, CANCEL_ERROR)
- Fields vary but include order_id, error_id, error_msg, and sometimes strategy_name/order_remark

Asset Update (ASSET_UPDATE)
- Fields: account_id, cash, market_value, total_asset

Info Events (INFO)
- Fields: message, attempts (for reconnection info)

These structures are produced by the service callbacks and consumed by the WebSocket endpoint and SDK.

**Section sources**
- [qmt_handler.py:489-581](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L581)
- [qmt_handler.py:536-558](file://src/qmt_bridge/app/services/qmt_handler.py#L536-L558)
- [qmt_handler.py:560-603](file://src/qmt_bridge/app/services/qmt_handler.py#L560-L603)
- [qmt_handler.py:682-685](file://src/qmt_bridge/app/services/qmt_handler.py#L682-L685)
- [models.py:78-92](file://src/qmt_bridge/app/schemas/models.py#L78-L92)

### Order Lifecycle Example Using OrderStatus
A typical order lifecycle may emit multiple ORDER_UPDATE events with different statuses. The following sequence illustrates how statuses evolve:

```mermaid
flowchart TD
Start([Order Submitted]) --> S1["ORDER_UPDATE<br/>status=SUBMITTED"]
S1 --> P{"Partial fill?"}
P --> |Yes| S2["ORDER_UPDATE<br/>status=PARTIALLY_FILLED"]
S2 --> T["TRADE_REPORT<br/>partial execution"]
T --> P2{"More fills?"}
P2 --> |Yes| S2
P2 --> |No| F{"Full fill?"}
F --> |Yes| S3["ORDER_UPDATE<br/>status=FILLED"]
F --> |No| C{"Cancelled?"}
C --> |Yes| S4["ORDER_UPDATE<br/>status=CANCELLED"]
C --> |No| R{"Rejected?"}
R --> |Yes| S5["ORDER_UPDATE<br/>status=REJECTED"]
R --> |No| End([End])
```

Notes:
- STATUS values align with the internal OrderStatus enum (SUBMITTED, FILLED, PARTIALLY_FILLED, CANCELLED, REJECTED).
- TRADE_REPORT events accompany each execution leg (partial or full).
- CANCELLED can occur at any time while the order is still open.
- REJECTED indicates immediate rejection by the broker/QMT.

**Diagram sources**
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [models.py:17-29](file://src/qmt_bridge/app/schemas/models.py#L17-L29)

**Section sources**
- [models.py:17-29](file://src/qmt_bridge/app/schemas/models.py#L17-L29)
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)

### Key Fields and Their Meanings
- order_id: Unique order identifier used to correlate ORDER_UPDATE and TRADE_REPORT events.
- stock_code: Instrument code (e.g., 600000.SH).
- price: For order requests; for events, use traded_price in TRADE_REPORT.
- volume: Total order volume in ORDER_UPDATE; traded_volume in TRADE_REPORT.
- direction: BUY or SELL (Direction.BUY = 23, Direction.SELL = 24).
- strategy_id: Optional strategy tag passed with the order request; may appear as strategy_name in events.

Where these fields originate:
- OrderRequest includes stock_code, volume, price, direction, strategy_id, order_remark.
- ORDER_UPDATE carries order_id, status, stock_code, volume, strategy_name, order_remark.
- TRADE_REPORT carries order_id, stock_code, traded_price, traded_volume, traded_time.

**Section sources**
- [models.py:31-52](file://src/qmt_bridge/app/schemas/models.py#L31-L52)
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)

### Event Timing and Sequence Guarantees
- Ordering within a single order:
  - ORDER_UPDATE events are emitted for each status change.
  - TRADE_REPORT events are emitted for each execution leg.
  - The service records pushed order_ids and trade keys to avoid duplicates after reconnects.
- Reconnect behavior:
  - On disconnect, an ERROR event is enqueued and a background reconnect loop starts.
  - After reconnection, missed orders and trades are queried and replayed if not previously pushed.
- WebSocket delivery:
  - The endpoint polls a thread-safe queue and sends events to clients.
  - There is no explicit per-event acknowledgment; clients should handle reconnections and deduplication based on order_id and trade keys.

Practical implications:
- Use order_id to correlate ORDER_UPDATE and TRADE_REPORT events.
- If you need strict ordering guarantees beyond what the queue provides, implement client-side sequencing keyed by order_id.
- For robustness, handle ERROR/INFO events and reconnect gracefully.

**Section sources**
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [sdk.py:423-470](file://src/qmt_bridge/sdk.py#L423-L470)

### Correlation IDs for Tracking Related Events
- Primary correlation key: order_id
  - Use it to group all ORDER_UPDATE and TRADE_REPORT events for a single order.
- Secondary key for trades: order_id + traded_time
  - Used internally to deduplicate trade reports after reconnects.
- Optional tags: strategy_name and order_remark
  - Useful for grouping by strategy or signal in your application.

Recommendation:
- Maintain a local state machine per order_id to track transitions and reconcile with incoming events.
- When processing TRADE_REPORT, ensure the corresponding order exists locally before updating positions.

**Section sources**
- [qmt_handler.py:496-521](file://src/qmt_bridge/app/services/qmt_handler.py#L496-L521)
- [qmt_handler.py:711-749](file://src/qmt_bridge/app/services/qmt_handler.py#L711-L749)

### Error Handling Patterns for Failed Orders
- Immediate failures during submission:
  - HTTP 400 returned by the REST API when order submission fails.
  - ORDER_ERROR event may be emitted later by QMT if the order is rejected downstream.
- Cancel failures:
  - CANCEL_ERROR event is emitted when cancel requests are rejected.
- Connection issues:
  - ERROR event with a message indicating disconnection and auto-reconnect.
  - INFO event with reconnection success details.

Client handling:
- On ORDER_ERROR or CANCEL_ERROR, log error_id and error_msg, and update local order state accordingly.
- On ERROR/INFO, implement reconnection and resume event listening.

**Section sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [api.py:242-249](file://src/qmt_bridge/app/routers/api.py#L242-L249)
- [qmt_handler.py:560-603](file://src/qmt_bridge/app/services/qmt_handler.py#L560-L603)
- [qmt_handler.py:605-615](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L615)
- [qmt_handler.py:682-685](file://src/qmt_bridge/app/services/qmt_handler.py#L682-L685)

### Position Changes
- Positions are not pushed as real-time events in this implementation.
- Clients should query positions via the REST API when needed.
- Trade executions and order status changes can be used to infer position updates locally.

**Section sources**
- [api.py:136-141](file://src/qmt_bridge/app/routers/api.py#L136-L141)
- [sdk.py:161-167](file://src/qmt_bridge/sdk.py#L161-L167)

## Dependency Analysis
The event system depends on:
- QMTService callbacks producing events
- A shared queue bridging callback threads and the async WebSocket loop
- FastAPI WebSocket endpoint pushing events to clients
- SDK connecting and routing events to application handlers

```mermaid
graph LR
CB["QMTService Callbacks"] --> Q["Thread-Safe Queue"]
Q --> EP["WebSocket Endpoint"]
EP --> CL["QMTClient.listen_events()"]
CL --> HB["_handle_event()"]
HB --> H1["on_order_update"]
HB --> H2["on_trade_report"]
```

**Diagram sources**
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [sdk.py:423-470](file://src/qmt_bridge/sdk.py#L423-L470)

**Section sources**
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [sdk.py:423-470](file://src/qmt_bridge/sdk.py#L423-L470)

## Performance Considerations
- Queue polling: The WebSocket endpoint uses non-blocking get_nowait with a short sleep to avoid busy-waiting.
- Reconnect deduplication: Prevents duplicate events after reconnects by tracking pushed order_ids and trade keys.
- Concurrency protection: HTTP endpoints limit concurrent calls to protect the underlying QMT engine.
- Client-side backoff: The SDK implements retry delays for connection failures.

Optimization opportunities:
- Replace the synchronous queue with an asyncio.Queue for higher throughput.
- Batch events for high-frequency scenarios.
- Add heartbeat/ping-pong to detect dead connections earlier.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- No events received:
  - Verify WebSocket URL and that the service is running.
  - Check for ERROR/INFO events indicating disconnection or reconnection.
- Duplicate events:
  - Ensure client-side deduplication using order_id and trade keys.
- Order not appearing:
  - Confirm order submission succeeded via REST response and check ORDER_UPDATE events.
  - Query orders/trades via REST APIs to reconcile state.
- Frequent disconnects:
  - Inspect network stability and server logs.
  - Implement robust reconnection with exponential backoff.

Operational tips:
- Log order_id and error_id for traceability.
- Use strategy_name and order_remark to group events by strategy or signal.
- Periodically query positions and trades to reconcile drift.

**Section sources**
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)
- [sdk.py:423-470](file://src/qmt_bridge/sdk.py#L423-L470)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)

## Conclusion
The QMT Bridge exposes a clear, structured set of trading events over WebSocket:
- ORDER_UPDATE for order lifecycle changes
- TRADE_REPORT for execution details
- ERROR/CANCEL_ERROR for failure notifications
- ASSET_UPDATE and INFO for auxiliary signals

Use order_id to correlate events, implement client-side state machines, and handle reconnections gracefully. For position snapshots, rely on the REST API while inferring incremental changes from events.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### WebSocket URL and Usage
- WebSocket URL: ws://<host>:port/api/v1/ws/events
- SDK method: listen_events()
- Callbacks: on_order_update, on_trade_report

**Section sources**
- [reference.md:216-223](file://docs/api/reference.md#L216-L223)
- [sdk.py:423-470](file://src/qmt_bridge/sdk.py#L423-L470)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)

### Enum Reference
- OrderStatus: SUBMITTED, FILLED, PARTIALLY_FILLED, CANCELLED, REJECTED, UNKNOWN
- Direction: BUY (23), SELL (24)

**Section sources**
- [models.py:17-40](file://src/qmt_bridge/app/schemas/models.py#L17-L40)
- [reference.md:128-145](file://docs/api/reference.md#L128-L145)