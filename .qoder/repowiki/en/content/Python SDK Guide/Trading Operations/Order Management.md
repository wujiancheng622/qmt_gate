# Order Management

<cite>
**Referenced Files in This Document**
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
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
This document explains order management operations in the QMT Gate SDK with a focus on:
- Cancelling orders via cancel_order(order_id) and handling responses
- Querying orders via get_orders(cancelable_only) for filtering cancellable orders
- Order lifecycle, status transitions, and client-server state synchronization
- Batch operations, monitoring patterns, and integration with real-time event streams
- Validation, idempotency considerations, and best practices for concurrent orders
- Handling partial fills, order modifications, and lifecycle events

The system is composed of an HTTP/WS API server (FastAPI), a service layer that adapts to QMT/xtquant, and a Python SDK used by clients.

## Project Structure
Order-related functionality spans three layers:
- SDK layer: exposes cancel_order(), get_orders(), submit_order(), listen_events()
- API layer: defines REST endpoints /orders (POST, GET, DELETE) and WebSocket /ws/events
- Service layer: implements cancel_order(), query_orders(), and callbacks for ORDER_UPDATE and TRADE_REPORT

```mermaid
graph TB
Client["Client App"] --> SDK["QMTClient (SDK)"]
SDK --> API["FastAPI Router (/orders, /ws/events)"]
API --> Service["QMTService (xtquant adapter)"]
Service --> QMT["QMT Terminal / xtquant"]
Service --> WSQueue["Event Queue"]
WSQueue --> API_WS["WebSocket Endpoint"]
API_WS --> Client
```

**Diagram sources**
- [sdk.py:169-192](file://src/qmt_bridge/sdk.py#L169-L192)
- [api.py:105-257](file://src/qmt_bridge/app/routers/api.py#L105-L257)
- [qmt_handler.py:102-333](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L333)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

**Section sources**
- [sdk.py:169-192](file://src/qmt_bridge/sdk.py#L169-L192)
- [api.py:105-257](file://src/qmt_bridge/app/routers/api.py#L105-L257)
- [qmt_handler.py:102-333](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L333)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

## Core Components
- QMTClient (SDK): Provides cancel_order(order_id), get_orders(cancelable_only=False), submit_order(), and listen_events() for real-time updates. It includes retry logic for HTTP requests and a WebSocket listener that routes ORDER_UPDATE and TRADE_REPORT events to user callbacks.
- FastAPI Router: Exposes /orders (POST create, GET list, DELETE cancel), /trades, and /ws/events. Enforces concurrency limits and timeouts, and maps errors to HTTP status codes.
- QMTService: Adapts to xtquant for order submission, cancellation, and queries. Implements callbacks for order/trade updates, asset changes, and errors. Includes reconnect logic and missed data sync.

Key responsibilities:
- Order cancellation: SDK -> DELETE /orders/{order_id} -> QMTService.cancel_order()
- Order listing: SDK -> GET /orders?cancelable_only=... -> QMTService.query_orders()
- Real-time events: QMTService callbacks -> queue -> WebSocket -> SDK listener -> user callbacks

**Section sources**
- [sdk.py:177-192](file://src/qmt_bridge/sdk.py#L177-L192)
- [api.py:242-257](file://src/qmt_bridge/app/routers/api.py#L242-L257)
- [qmt_handler.py:302-333](file://src/qmt_bridge/app/services/qmt_handler.py#L302-L333)
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)

## Architecture Overview
End-to-end flow for order operations and real-time synchronization:

```mermaid
sequenceDiagram
participant C as "Client"
participant S as "QMTClient (SDK)"
participant R as "FastAPI Router"
participant Q as "QMTService"
participant X as "xtquant/QMT"
participant W as "WebSocket"
Note over C,W : Order Cancellation Flow
C->>S : cancel_order(order_id)
S->>R : DELETE /orders/{order_id}
R->>Q : cancel_order(order_id)
Q->>X : cancel_order_stock(...)
X-->>Q : result code
Q-->>R : result
R-->>S : {status, order_id, result_code}
S-->>C : response dict
Note over C,W : Order Listing Flow
C->>S : get_orders(cancelable_only)
S->>R : GET /orders?cancelable_only=...
R->>Q : query_orders(cancelable_only)
Q->>X : query_stock_orders(...)
X-->>Q : orders[]
Q-->>R : orders[]
R-->>S : {orders : [...]}
S-->>C : dict
Note over C,W : Real-time Events
X-->>Q : on_stock_order/on_stock_trade
Q-->>W : push ORDER_UPDATE/TRADE_REPORT
W-->>S : stream events
S-->>C : invoke on_order_update/on_trade_report
```

**Diagram sources**
- [sdk.py:177-192](file://src/qmt_bridge/sdk.py#L177-L192)
- [api.py:242-257](file://src/qmt_bridge/app/routers/api.py#L242-L257)
- [qmt_handler.py:302-333](file://src/qmt_bridge/app/services/qmt_handler.py#L302-L333)
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

## Detailed Component Analysis

### Cancel Order: cancel_order(order_id)
- SDK method: cancel_order(order_id) sends DELETE /orders/{order_id} with built-in retry for server errors.
- API endpoint: DELETE /orders/{order_id} calls qmt_service.cancel_order(order_id). On success, returns a status object including order_id and result_code; on failure, raises HTTP 404 if not found or cannot be cancelled.
- Service method: cancel_order(order_id) checks connection and delegates to xtquant cancel_order_stock(account, int(order_id)). Returns a numeric result code.

Response handling:
- SDK raises RuntimeError on non-200 responses from the server.
- API returns structured JSON on success or appropriate HTTP error on failure.

Idempotency considerations:
- The SDK retries only on 5xx network/server errors; 4xx business errors are not retried.
- Repeated cancel requests may return “not found” or already-cancelled states; callers should treat these as terminal outcomes.

Best practices:
- Always check the returned result_code and handle negative values as failures.
- Use get_orders(cancelable_only=True) before attempting cancellation to ensure the order is still cancellable.

**Section sources**
- [sdk.py:177-183](file://src/qmt_bridge/sdk.py#L177-L183)
- [api.py:242-249](file://src/qmt_bridge/app/routers/api.py#L242-L249)
- [qmt_handler.py:302-307](file://src/qmt_bridge/app/services/qmt_handler.py#L302-L307)

### Query Orders: get_orders(cancelable_only)
- SDK method: get_orders(cancelable_only=False) passes the parameter as a string to the server.
- API endpoint: GET /orders?cancelable_only=... forwards to qmt_service.query_orders(cancelable_only).
- Service method: query_orders(cancelable_only) calls xtquant query_stock_orders(account, cancelable_only) and returns a list of order dicts suitable for JSON serialization.

Filtering behavior:
- When cancelable_only=True, only orders that can be cancelled are returned.
- When False, all orders are returned.

Usage tips:
- Combine with real-time events to maintain a local view of orders.
- Use this endpoint to reconcile state after reconnection or downtime.

**Section sources**
- [sdk.py:185-192](file://src/qmt_bridge/sdk.py#L185-L192)
- [api.py:252-257](file://src/qmt_bridge/app/routers/api.py#L252-L257)
- [qmt_handler.py:309-333](file://src/qmt_bridge/app/services/qmt_handler.py#L309-L333)

### Order Lifecycle and Status Transitions
Order lifecycle is driven by QMT callbacks and reflected in both polling APIs and real-time events:
- Submission: submit_order() -> QMTService.submit_order() -> xtquant order_stock()
- Updates: on_stock_order() emits ORDER_UPDATE events with order_id, status, stock_code, volume, strategy_name, order_remark
- Trades: on_stock_trade() emits TRADE_REPORT events with order_id, stock_code, traded_price, traded_volume, traded_time
- Errors: on_order_error() emits ORDER_ERROR; on_cancel_error() emits CANCEL_ERROR

Status mapping:
- The SDK and API expose raw order_status values from QMT. Clients should map these to human-readable states based on their domain conventions.
- The models define conceptual statuses such as SUBMITTED, FILLED, PARTIALLY_FILLED, CANCELLED, REJECTED, UNKNOWN for documentation purposes.

State synchronization:
- Real-time events provide immediate updates via WebSocket.
- Polling get_orders() provides authoritative snapshots and is useful for reconciliation.
- After reconnection, QMTService._sync_missed_orders() queries full-day orders and trades, deduplicates using pushed sets, and pushes missed events to the queue.

```mermaid
flowchart TD
Start([Order Submitted]) --> Pending["Pending/Submitted"]
Pending --> Partial{"Partial Fill?"}
Partial --> |Yes| PartialFilled["Partially Filled"]
Partial --> |No| Filled["Filled"]
PartialFilled --> Filled
Filled --> End([Completed])
Pending --> Cancelled["Cancelled"]
PartialFilled --> Cancelled
Cancelled --> End
Pending --> Rejected["Rejected"]
Rejected --> End
```

**Diagram sources**
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [qmt_handler.py:560-603](file://src/qmt_bridge/app/services/qmt_handler.py#L560-L603)
- [qmt_handler.py:699-754](file://src/qmt_bridge/app/services/qmt_handler.py#L699-L754)

**Section sources**
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [qmt_handler.py:560-603](file://src/qmt_bridge/app/services/qmt_handler.py#L560-L603)
- [qmt_handler.py:699-754](file://src/qmt_bridge/app/services/qmt_handler.py#L699-L754)
- [models.py:17-29](file://src/qmt_bridge/app/schemas/models.py#L17-L29)

### Real-Time Event Stream Integration
- WebSocket endpoint: /ws/events continuously polls the service’s queue and sends events to connected clients.
- SDK listener: listen_events() connects to ws://{host}:{port}/api/v1/ws/events, parses messages, and invokes registered callbacks for ORDER_UPDATE and TRADE_REPORT.
- Callbacks: on_order_update(data) and on_trade_report(data) can be synchronous or asynchronous functions.

Monitoring patterns:
- Run listen_events() in a background task while performing other operations.
- Maintain a local order book keyed by order_id; update it on ORDER_UPDATE and record fills on TRADE_REPORT.
- Periodically reconcile with get_orders() to catch missed events or drift.

Batch operations:
- For batch order submissions, use submit_order() multiple times concurrently via asyncio.gather().
- For batch order queries, use get_orders() once and filter locally, or call get_orders(cancelable_only=True) to narrow results.

**Section sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)

### Order Validation and Idempotency
Validation:
- OrderRequest fields are validated by Pydantic: stock_code required, volume > 0, price defaults to market when zero, direction must be BUY or SELL.
- Trading safety: create_order enforces TRADING_ENABLED flag; if disabled, returns 403.

Idempotency:
- The SDK does not implement request-level idempotency keys; repeated POST /orders may create duplicate orders.
- Recommended approach:
  - Generate stable order identifiers at the application level (e.g., strategy_id + sequence number) and include them in order_remark for traceability.
  - Treat duplicate submissions as business errors and avoid re-submitting identical intent within a short window.
  - Use get_orders() to detect duplicates and cancel unintended ones promptly.

Cancellation idempotency:
- Multiple cancel requests for the same order may return “not found” or already-cancelled; callers should treat these as successful terminal states.

**Section sources**
- [models.py:43-57](file://src/qmt_bridge/app/schemas/models.py#L43-L57)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)

### Best Practices for Managing Multiple Concurrent Orders
- Concurrency control:
  - Server-side: _request_semaphore limits concurrent QMT operations to protect the Windows VM and QMT terminal.
  - Client-side: Use asyncio.Semaphore or bounded gather() to limit outbound order submissions.
- Timeouts and retries:
  - Configure SDK timeout and max_retries appropriately; server enforces per-operation and API timeouts.
- Monitoring:
  - Subscribe to WebSocket events and reconcile periodically with get_orders().
  - Log order_id, strategy_id, and order_remark for auditability.
- Error handling:
  - Handle 4xx as client/business errors (no retry); handle 5xx with retry/backoff.
  - Watch for ORDER_ERROR and CANCEL_ERROR events to react to rejections.

**Section sources**
- [api.py:31-52](file://src/qmt_bridge/app/routers/api.py#L31-L52)
- [config.py:107-117](file://src/qmt_bridge/app/core/config.py#L107-L117)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)

### Handling Partial Fills and Order Modifications
Partial fills:
- Monitor TRADE_REPORT events to track incremental fills.
- Update local state with traded_volume and remaining volume derived from order_volume minus cumulative fills.
- If needed, adjust pending orders by cancelling and resubmitting with updated volumes/prices.

Order modifications:
- The SDK/API do not expose direct modify endpoints; typical pattern is cancel + resubmit.
- Ensure cancellation succeeds before resubmission; use get_orders(cancelable_only=True) to verify eligibility.

Reconciliation:
- After reconnection, rely on _sync_missed_orders() to backfill missed events.
- Use get_orders() to align local state with server state.

**Section sources**
- [qmt_handler.py:514-534](file://src/qmt_bridge/app/services/qmt_handler.py#L514-L534)
- [qmt_handler.py:699-754](file://src/qmt_bridge/app/services/qmt_handler.py#L699-L754)
- [sdk.py:185-192](file://src/qmt_bridge/sdk.py#L185-L192)

## Dependency Analysis
Order management depends on:
- SDK methods calling HTTP endpoints
- API router delegating to QMTService
- QMTService interacting with xtquant and emitting events
- WebSocket endpoint streaming events to clients

```mermaid
graph LR
SDK["QMTClient"] --> API_Router["FastAPI Router"]
API_Router --> QMT_Service["QMTService"]
QMT_Service --> XTQ["xtquant/QMT"]
QMT_Service --> WS_Queue["Event Queue"]
WS_Queue --> WS_Endpoint["/ws/events"]
WS_Endpoint --> SDK
```

**Diagram sources**
- [sdk.py:169-192](file://src/qmt_bridge/sdk.py#L169-L192)
- [api.py:105-257](file://src/qmt_bridge/app/routers/api.py#L105-L257)
- [qmt_handler.py:102-333](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L333)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

**Section sources**
- [sdk.py:169-192](file://src/qmt_bridge/sdk.py#L169-L192)
- [api.py:105-257](file://src/qmt_bridge/app/routers/api.py#L105-L257)
- [qmt_handler.py:102-333](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L333)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

## Performance Considerations
- Concurrency limits: The server uses a semaphore to cap concurrent QMT operations, preventing overload.
- Timeouts: Per-operation and API-level timeouts protect against hangs; configure according to environment.
- Retry strategy: SDK retries only on server errors; avoid retry loops on business errors.
- WebSocket throughput: Current implementation polls a thread-safe queue; consider upgrading to async queues for high-volume scenarios.
- Batch operations: Prefer batching where possible (e.g., market data) and minimize redundant order queries.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- Trading disabled: Creating orders returns 403 when TRADING_ENABLED is False. Enable trading in configuration to proceed.
- Not connected: QMTService raises runtime errors when not connected; wait for connection or allow auto-reconnect to recover.
- Order not found or cannot be cancelled: DELETE /orders/{order_id} returns 404; verify order exists and is still cancellable via get_orders(cancelable_only=True).
- WebSocket disconnects: SDK listener handles disconnects and retries; ensure callbacks are robust and fast.
- Missed events after reconnect: QMTService._sync_missed_orders() backfills missed orders and trades; reconcile local state accordingly.

Operational checks:
- Health endpoint: Verify service availability via /health.
- Logs: Inspect service logs for connection and error details.

**Section sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [api.py:242-249](file://src/qmt_bridge/app/routers/api.py#L242-L249)
- [qmt_handler.py:605-689](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L689)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

## Conclusion
The QMT Gate SDK provides a robust set of order management capabilities:
- Reliable order cancellation and querying with clear response handling
- Real-time event-driven updates for order status and trades
- Strong safeguards through validation, timeouts, and concurrency limits
- Practical patterns for batch operations, monitoring, and reconciliation

Adopt the recommended practices for validation, idempotency, and state synchronization to manage multiple concurrent orders safely and efficiently.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### API Reference Summary
- POST /orders: Submit order; returns OrderResponse with order_id
- GET /orders?cancelable_only={true|false}: List orders; filters cancellable orders when true
- DELETE /orders/{order_id}: Cancel order; returns status, order_id, result_code
- GET /trades: List recent trades
- WebSocket /ws/events: Stream ORDER_UPDATE and TRADE_REPORT events

**Section sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [api.py:242-257](file://src/qmt_bridge/app/routers/api.py#L242-L257)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

### Example Usage Paths
- Basic order operations and WebSocket listening are demonstrated in the example script.

**Section sources**
- [client_usage.py:142-191](file://examples/client_usage.py#L142-L191)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)