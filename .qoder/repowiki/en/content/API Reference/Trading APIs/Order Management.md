# Order Management

<cite>
**Referenced Files in This Document**
- [main.py](file://src/qmt_bridge/main.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [reference.md](file://docs/api/reference.md)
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
This document provides detailed API documentation for order management endpoints exposed by the QMT Bridge service. It covers:
- POST /api/v1/orders: Submit orders with a validated request schema
- DELETE /api/v1/orders/{order_id}: Cancel orders with robust error handling
- GET /api/v1/orders: Query orders with optional filtering for cancelable-only
It also explains authentication via TRADING_ENABLED, error codes, rate limiting behavior, and practical workflows such as buy/sell operations, order monitoring, and batch patterns.

## Project Structure
The order management functionality is implemented across the FastAPI router, Pydantic models, configuration, and the QMT adapter layer. The application mounts all business routes under /api/v1 at startup.

```mermaid
graph TB
Client["Client"] --> Router["FastAPI Router<br/>/api/v1/*"]
Router --> Service["QMTService<br/>Order Operations"]
Service --> QMT["xtquant/QMT"]
Router --> Config["Settings<br/>TRADING_ENABLED, Timeouts, Limits"]
```

**Diagram sources**
- [main.py:62-67](file://src/qmt_bridge/main.py#L62-L67)
- [api.py:105-257](file://src/qmt_bridge/app/routers/api.py#L105-L257)
- [qmt_handler.py:102-333](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L333)
- [config.py:103-117](file://src/qmt_bridge/app/core/config.py#L103-L117)

**Section sources**
- [main.py:62-67](file://src/qmt_bridge/main.py#L62-L67)

## Core Components
- OrderRequest: Request model for order submission with required fields stock_code, volume, direction, and optional price, strategy_id, order_remark.
- OrderResponse: Response model for successful order submission containing order_id.
- Direction: Enum mapping to trading directions (BUY=23, SELL=24).
- Settings: Centralized configuration including TRADING_ENABLED, timeouts, and concurrency limits.

Key behaviors:
- Trading gate: POST /api/v1/orders checks TRADING_ENABLED; if disabled, returns 403.
- Concurrency control: A global semaphore enforces MAX_CONCURRENT_REQUESTS; excess requests receive 429 Too Many Requests.
- Timeout protection: Per-operation and per-API timeouts are enforced; failures return appropriate HTTP codes.

**Section sources**
- [models.py:31-57](file://src/qmt_bridge/app/schemas/models.py#L31-L57)
- [config.py:103-117](file://src/qmt_bridge/app/core/config.py#L103-L117)
- [api.py:31-52](file://src/qmt_bridge/app/routers/api.py#L31-L52)
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)

## Architecture Overview
End-to-end flow for order operations:

```mermaid
sequenceDiagram
participant C as "Client"
participant R as "FastAPI Router"
participant S as "QMTService"
participant X as "xtquant/QMT"
Note over C,R : POST /api/v1/orders
C->>R : OrderRequest {stock_code, volume, direction, ...}
R->>R : Check TRADING_ENABLED
alt Trading disabled
R-->>C : 403 Forbidden
else Trading enabled
R->>S : submit_order(order)
S->>X : order_stock(...)
X-->>S : order_id or -1/None
alt Success
S-->>R : order_id
R-->>C : 200 OK {order_id}
else Failure
R-->>C : 400 Bad Request
end
end
```

**Diagram sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)
- [config.py:103-106](file://src/qmt_bridge/app/core/config.py#L103-L106)

```mermaid
sequenceDiagram
participant C as "Client"
participant R as "FastAPI Router"
participant S as "QMTService"
participant X as "xtquant/QMT"
Note over C,R : DELETE /api/v1/orders/{order_id}
C->>R : DELETE /orders/{order_id}
R->>S : cancel_order(order_id)
S->>X : cancel_order_stock(account, order_id)
X-->>S : result_code
alt Success
S-->>R : result_code >= 0
R-->>C : 200 OK {status : "cancelled", order_id, result_code}
else Not found or cannot cancel
R-->>C : 404 Not Found
end
```

**Diagram sources**
- [api.py:242-249](file://src/qmt_bridge/app/routers/api.py#L242-L249)
- [qmt_handler.py:302-307](file://src/qmt_bridge/app/services/qmt_handler.py#L302-L307)

```mermaid
sequenceDiagram
participant C as "Client"
participant R as "FastAPI Router"
participant S as "QMTService"
participant X as "xtquant/QMT"
Note over C,R : GET /api/v1/orders?cancelable_only={bool}
C->>R : GET /orders?cancelable_only=true|false
R->>S : query_orders(cancelable_only)
S->>X : query_stock_orders(account, cancelable_only)
X-->>S : list of orders
S-->>R : normalized orders
R-->>C : 200 OK {orders : [...]}
```

**Diagram sources**
- [api.py:252-257](file://src/qmt_bridge/app/routers/api.py#L252-L257)
- [qmt_handler.py:309-333](file://src/qmt_bridge/app/services/qmt_handler.py#L309-L333)

## Detailed Component Analysis

### POST /api/v1/orders — Submit Order
- Purpose: Place a new order (buy or sell).
- Authentication/Authorization: Requires TRADING_ENABLED=True; otherwise returns 403.
- Request Schema (OrderRequest):
  - Required:
    - stock_code: string (e.g., "600000.SH")
    - volume: integer > 0
    - direction: integer enum (23=Buy, 24=Sell)
  - Optional:
    - price: float (0 means market price)
    - strategy_id: string (default "default")
    - order_remark: string (default "")
- Response Schema (OrderResponse):
  - order_id: string
  - message: string (default success message)
- Error Handling:
  - 403 Forbidden when TRADING_ENABLED=False
  - 400 Bad Request when order submission fails (order_id == -1 or None)
  - 429 Too Many Requests when concurrent limit exceeded
  - 504 Gateway Timeout on operation/API timeout
  - 503 Service Unavailable if QMT not connected/unavailable
  - 500 Internal Server Error for unexpected errors
- Rate Limiting:
  - Enforced via MAX_CONCURRENT_REQUESTS; exceeding this returns 429 immediately without queuing.

Practical examples:
- Buy order:
  - direction=23, stock_code="600000.SH", volume=100, price=0 (market buy)
- Sell order:
  - direction=24, stock_code="000001.SZ", volume=200, price=15.5 (limit sell)

**Section sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [models.py:43-57](file://src/qmt_bridge/app/schemas/models.py#L43-L57)
- [config.py:103-106](file://src/qmt_bridge/app/core/config.py#L103-L106)
- [api.py:31-52](file://src/qmt_bridge/app/routers/api.py#L31-L52)
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)

### DELETE /api/v1/orders/{order_id} — Cancel Order
- Purpose: Cancel an existing order by its order_id.
- Path Parameter:
  - order_id: string
- Response:
  - On success: {"status": "cancelled", "order_id": "...", "result_code": <int>}
- Error Handling:
  - 404 Not Found when order does not exist or cannot be cancelled
  - Other errors follow shared timeout/connection handling (504, 503, 500)

Practical example:
- Cancel order:
  - DELETE /api/v1/orders/123456

**Section sources**
- [api.py:242-249](file://src/qmt_bridge/app/routers/api.py#L242-L249)
- [qmt_handler.py:302-307](file://src/qmt_bridge/app/services/qmt_handler.py#L302-L307)

### GET /api/v1/orders — Query Orders
- Purpose: Retrieve orders for the configured account.
- Query Parameters:
  - cancelable_only: boolean (default False). When True, only orders that can be cancelled are returned.
- Response:
  - {"orders": [...]} where each item includes order details such as order_id, stock_code, order_status, volumes, prices, timestamps, etc.
- Error Handling:
  - Follows shared timeout/connection handling (504, 503, 500)

Practical example:
- Get all orders:
  - GET /api/v1/orders
- Get only cancelable orders:
  - GET /api/v1/orders?cancelable_only=true

**Section sources**
- [api.py:252-257](file://src/qmt_bridge/app/routers/api.py#L252-L257)
- [qmt_handler.py:309-333](file://src/qmt_bridge/app/services/qmt_handler.py#L309-L333)

### Data Models and Enums
- OrderRequest fields and constraints ensure safe and valid order submissions.
- Direction enum maps to broker conventions (BUY=23, SELL=24).
- OrderStatus enum standardizes order lifecycle states for consumers.

```mermaid
classDiagram
class OrderRequest {
+string stock_code
+int volume
+float price
+string strategy_id
+string order_remark
+Direction direction
}
class OrderResponse {
+string order_id
+string message
}
class Direction {
<<enum>>
BUY = 23
SELL = 24
}
OrderRequest --> Direction : "uses"
```

**Diagram sources**
- [models.py:31-57](file://src/qmt_bridge/app/schemas/models.py#L31-L57)

**Section sources**
- [models.py:17-57](file://src/qmt_bridge/app/schemas/models.py#L17-L57)

## Dependency Analysis
Order management depends on:
- Router layer for HTTP routing and validation
- QMTService for actual trading operations
- Configuration for safety gates and runtime limits
- xtquant/QMT for execution and queries

```mermaid
graph LR
Router["Router<br/>/api/v1/orders*"] --> Handler["QMTService<br/>submit/cancel/query"]
Handler --> XTQ["xtquant/QMT"]
Router --> CFG["Settings<br/>TRADING_ENABLED, Timeouts, Limits"]
```

**Diagram sources**
- [api.py:105-257](file://src/qmt_bridge/app/routers/api.py#L105-L257)
- [qmt_handler.py:102-333](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L333)
- [config.py:103-117](file://src/qmt_bridge/app/core/config.py#L103-L117)

**Section sources**
- [api.py:105-257](file://src/qmt_bridge/app/routers/api.py#L105-L257)
- [qmt_handler.py:102-333](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L333)
- [config.py:103-117](file://src/qmt_bridge/app/core/config.py#L103-L117)

## Performance Considerations
- Concurrency limit: MAX_CONCURRENT_REQUESTS protects the Windows VM and QMT terminal. Excess requests get 429 quickly to avoid server-side queue buildup.
- Timeouts:
  - QMT_OPERATION_TIMEOUT caps individual QMT calls
  - API_REQUEST_TIMEOUT caps entire API call duration
- Batch patterns:
  - For high-volume scenarios, prefer batching market data via POST /api/v1/market_data/batch rather than many single requests.
- Monitoring:
  - Use WebSocket events (ORDER_UPDATE, TRADE_REPORT) for real-time status updates instead of polling.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- 403 Forbidden on order submission:
  - Ensure TRADING_ENABLED=True in environment configuration.
- 400 Bad Request on order submission:
  - Indicates failure from QMT; check order parameters and account state.
- 404 Not Found on cancel:
  - Order may not exist or already filled/cancelled; verify order_id and status.
- 429 Too Many Requests:
  - Reduce request rate or increase MAX_CONCURRENT_REQUESTS cautiously.
- 503 Service Unavailable:
  - QMT connection not established; check service health and logs.
- 504 Gateway Timeout:
  - Operation took too long; consider reducing load or increasing timeouts.

Operational tips:
- Health check: GET /health to confirm QMT connectivity.
- Traceability: Inspect response headers X-Trace-Id and X-Response-Time-ms for debugging.

**Section sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [api.py:242-249](file://src/qmt_bridge/app/routers/api.py#L242-L249)
- [api.py:31-52](file://src/qmt_bridge/app/routers/api.py#L31-L52)
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

## Conclusion
The order management APIs provide a secure, rate-limited, and time-bounded interface to place, cancel, and query orders through QMT. By enforcing TRADING_ENABLED, applying strict concurrency limits, and using standardized schemas, clients can implement reliable trading workflows with clear error semantics and operational observability.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Practical Workflows

- Buy/Sell Operations
  - Prepare OrderRequest with stock_code, volume, direction, and optional price.
  - Submit via POST /api/v1/orders.
  - Monitor status via WebSocket ORDER_UPDATE or poll GET /api/v1/orders.

- Order Status Monitoring
  - Subscribe to ws://<host>:8001/api/v1/ws/events for real-time updates.
  - Alternatively, poll GET /api/v1/orders with cancelable_only as needed.

- Batch Order Management Patterns
  - While there is no dedicated batch order endpoint, coordinate multiple sequential POST /api/v1/orders calls with backoff and respect 429 responses.
  - For market data, use POST /api/v1/market_data/batch to reduce overhead.

**Section sources**
- [reference.md:14-73](file://docs/api/reference.md#L14-L73)
- [reference.md:160-212](file://docs/api/reference.md#L160-L212)
- [api.py:290-329](file://src/qmt_bridge/app/routers/api.py#L290-L329)