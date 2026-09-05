# Trading APIs

<cite>
**Referenced Files in This Document**
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [reference.md](file://docs/api/reference.md)
- [client_usage.py](file://examples/client_usage.py)
- [README.md](file://README.md)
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
This document provides detailed API documentation for trading operations exposed by the QMT Bridge service. It focuses on order submission, cancellation, order querying, and trade history retrieval. It also covers request/response schemas, error handling, authentication considerations, and rate limiting behavior based on the implementation. Practical workflows such as buy/sell operations, order status monitoring, and batch order management are included to help you integrate effectively.

## Project Structure
The trading endpoints are implemented in a FastAPI application with clear separation:
- Routers define HTTP endpoints and handle request/response mapping
- Schemas define validated request/response models
- Services encapsulate QMT/xtquant interactions
- Configuration centralizes runtime settings including timeouts and concurrency limits

```mermaid
graph TB
Client["Client"] --> Router["FastAPI Router<br/>/orders, /trades"]
Router --> Service["QMTService<br/>submit_order, cancel_order, query_orders, query_trades"]
Service --> QMT["QMT/xtquant"]
Router -.-> Config["Settings<br/>TRADING_ENABLED, timeouts, concurrency"]
```

**Diagram sources**
- [api.py:105-265](file://src/qmt_bridge/app/routers/api.py#L105-L265)
- [qmt_handler.py:102-357](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L357)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

**Section sources**
- [api.py:1-101](file://src/qmt_bridge/app/routers/api.py#L1-L101)
- [models.py:1-92](file://src/qmt_bridge/app/schemas/models.py#L1-L92)
- [qmt_handler.py:1-759](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L759)
- [config.py:1-180](file://src/qmt_bridge/app/core/config.py#L1-L180)
- [reference.md:1-240](file://docs/api/reference.md#L1-L240)
- [README.md:1-78](file://README.md#L1-L78)

## Core Components
- OrderRequest schema defines the fields required for order submission, including stock_code, volume, price, direction, strategy_id, and order_remark.
- OrderResponse schema defines the response after successful order submission.
- Direction enum maps to buy/sell values used by the underlying QMT interface.
- QMTService implements submit_order, cancel_order, query_orders, and query_trades, wrapping QMT calls and returning JSON-friendly structures.
- Router endpoints enforce trading enablement via configuration and apply concurrency and timeout controls.

Key behaviors:
- POST /orders validates TRADING_ENABLED before submitting orders.
- DELETE /orders/{order_id} returns 404 when an order cannot be found or cancelled.
- GET /orders supports filtering by cancelable_only.
- GET /trades returns trade history.

**Section sources**
- [models.py:17-58](file://src/qmt_bridge/app/schemas/models.py#L17-L58)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)
- [qmt_handler.py:302-357](file://src/qmt_bridge/app/services/qmt_handler.py#L302-L357)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [api.py:242-265](file://src/qmt_bridge/app/routers/api.py#L242-L265)

## Architecture Overview
The trading flow is layered:
- Clients send HTTP requests to FastAPI routers
- Routers validate inputs, check configuration (e.g., TRADING_ENABLED), and call services
- Services interact with QMT/xtquant and return structured data
- Errors are mapped to appropriate HTTP status codes

```mermaid
sequenceDiagram
participant C as "Client"
participant R as "Router (/orders)"
participant S as "QMTService"
participant Q as "QMT/xtquant"
C->>R : POST /orders {OrderRequest}
R->>R : Check TRADING_ENABLED
alt Trading disabled
R-->>C : 403 Forbidden
else Trading enabled
R->>S : submit_order(OrderRequest)
S->>Q : order_stock(...)
Q-->>S : order_id or -1
alt Success
S-->>R : order_id
R-->>C : 200 OK {OrderResponse}
else Failure
R-->>C : 400 Bad Request
end
end
```

**Diagram sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)
- [config.py:103-106](file://src/qmt_bridge/app/core/config.py#L103-L106)

## Detailed Component Analysis

### POST /api/v1/orders — Submit Order
- Path: /orders (relative to base /api/v1)
- Method: POST
- Request body: OrderRequest
  - stock_code: string, e.g., "600000.SH"
  - volume: integer, greater than 0
  - price: float; 0 indicates market price
  - direction: integer; 23 = Buy, 24 = Sell
  - strategy_id: string; optional identifier
  - order_remark: string; optional remark
- Response: OrderResponse
  - order_id: string
  - message: string; default success message
- Error handling:
  - 403 Forbidden if TRADING_ENABLED is False
  - 400 Bad Request if order submission fails (order_id is -1 or None)
  - 429 Too Many Requests if concurrent limit exceeded
  - 504 Gateway Timeout if QMT operation or API request times out
  - 503 Service Unavailable if QMT connection is not available
  - 500 Internal Server Error for unhandled exceptions

Notes:
- Price type logic: positive price uses fixed price; zero price uses market peer price first.
- Concurrency control uses a semaphore with a short wait window; exceeding it returns 429 immediately.

Practical example workflow:
- Prepare OrderRequest with stock_code, volume, price, and direction
- Call POST /orders
- Handle responses and errors accordingly

**Section sources**
- [models.py:43-58](file://src/qmt_bridge/app/schemas/models.py#L43-L58)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [config.py:103-106](file://src/qmt_bridge/app/core/config.py#L103-L106)

### DELETE /api/v1/orders/{order_id} — Cancel Order
- Path: /orders/{order_id}
- Method: DELETE
- Path parameter: order_id (string)
- Response:
  - status: "cancelled"
  - order_id: string
  - result_code: integer from QMT
- Error handling:
  - 404 Not Found if order does not exist or cannot be cancelled
  - Other errors follow global timeout/concurrency rules

Workflow:
- Retrieve order_id from order queries or WebSocket events
- Send DELETE request with order_id
- Handle 404 if cancellation fails

**Section sources**
- [api.py:242-249](file://src/qmt_bridge/app/routers/api.py#L242-L249)
- [qmt_handler.py:302-307](file://src/qmt_bridge/app/services/qmt_handler.py#L302-L307)

### GET /api/v1/orders — Query Orders
- Path: /orders
- Method: GET
- Query parameters:
  - cancelable_only: boolean; default False; filters to orders that can be cancelled
- Response:
  - orders: array of order objects with fields like order_id, stock_code, order_status, order_volume, price, traded_volume, strategy_name, order_remark, direction, offset_flag, order_type, order_time

Use cases:
- Monitor open orders
- Filter cancellable orders for batch cancellation

**Section sources**
- [api.py:252-257](file://src/qmt_bridge/app/routers/api.py#L252-L257)
- [qmt_handler.py:309-333](file://src/qmt_bridge/app/services/qmt_handler.py#L309-L333)

### GET /api/v1/trades — Query Trades
- Path: /trades
- Method: GET
- Response:
  - trades: array of trade objects with fields like order_id, stock_code, traded_price, traded_volume, traded_time, traded_amount, strategy_name, order_remark, direction, offset_flag

Use cases:
- Reconcile executed trades
- Build performance reports

**Section sources**
- [api.py:260-265](file://src/qmt_bridge/app/routers/api.py#L260-L265)
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)

### Authentication and Security
- The service operates in an internal trust mode without built-in authentication. Ensure deployment only on controlled private networks.
- Trading safety is enforced via TRADING_ENABLED configuration; when False, order submission is blocked at the router layer.

**Section sources**
- [reference.md:5-7](file://docs/api/reference.md#L5-L7)
- [config.py:103-106](file://src/qmt_bridge/app/core/config.py#L103-L106)
- [README.md:73-78](file://README.md#L73-L78)

### Rate Limiting and Concurrency
- Concurrency is limited by a semaphore configured via MAX_CONCURRENT_REQUESTS.
- If the semaphore cannot be acquired within a short timeout, the endpoint returns 429 Too Many Requests.
- Global API request timeout and per-operation timeout protect against hanging calls.

Operational guidance:
- Tune MAX_CONCURRENT_REQUESTS based on environment capacity
- Implement client-side retry with exponential backoff on 429
- Respect timeouts to avoid resource exhaustion

**Section sources**
- [api.py:31-52](file://src/qmt_bridge/app/routers/api.py#L31-L52)
- [api.py:55-101](file://src/qmt_bridge/app/routers/api.py#L55-L101)
- [config.py:136-137](file://src/qmt_bridge/app/core/config.py#L136-L137)

### Practical Workflows

#### Buy/Sell Operations
- Construct OrderRequest with direction set to BUY (23) or SELL (24)
- For market orders, set price to 0; otherwise specify a limit price
- Submit via POST /orders and handle order_id in response
- Use WebSocket events or poll GET /orders to monitor status changes

**Section sources**
- [models.py:31-52](file://src/qmt_bridge/app/schemas/models.py#L31-L52)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [client_usage.py:142-183](file://examples/client_usage.py#L142-L183)

#### Order Status Monitoring
- Poll GET /orders periodically or use WebSocket events for real-time updates
- Filter by cancelable_only to identify actionable orders
- Map order_status values to human-readable states

**Section sources**
- [api.py:252-257](file://src/qmt_bridge/app/routers/api.py#L252-L257)
- [qmt_handler.py:309-333](file://src/qmt_bridge/app/services/qmt_handler.py#L309-L333)
- [reference.md:136-144](file://docs/api/reference.md#L136-L144)

#### Batch Order Management
- Retrieve all orders using GET /orders
- Identify orders eligible for cancellation
- Issue multiple DELETE /orders/{order_id} requests concurrently with caution due to concurrency limits
- Track results and handle 404 for non-cancellable orders

**Section sources**
- [api.py:242-249](file://src/qmt_bridge/app/routers/api.py#L242-L249)
- [api.py:252-257](file://src/qmt_bridge/app/routers/api.py#L252-L257)
- [client_usage.py:165-183](file://examples/client_usage.py#L165-L183)

## Dependency Analysis
Trading endpoints depend on:
- Pydantic models for validation
- QMTService for QMT integration
- Settings for runtime configuration
- FastAPI for routing and error mapping

```mermaid
classDiagram
class OrderRequest {
+string stock_code
+int volume
+float price
+Direction direction
+string strategy_id
+string order_remark
}
class OrderResponse {
+string order_id
+string message
}
class QMTService {
+submit_order(order) int
+cancel_order(order_id) int
+query_orders(cancelable_only) list
+query_trades() list
}
class Router {
+POST /orders
+DELETE /orders/{order_id}
+GET /orders
+GET /trades
}
Router --> OrderRequest : "validates"
Router --> OrderResponse : "returns"
Router --> QMTService : "calls"
```

**Diagram sources**
- [models.py:43-58](file://src/qmt_bridge/app/schemas/models.py#L43-L58)
- [qmt_handler.py:102-357](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L357)
- [api.py:105-265](file://src/qmt_bridge/app/routers/api.py#L105-L265)

**Section sources**
- [models.py:1-92](file://src/qmt_bridge/app/schemas/models.py#L1-L92)
- [qmt_handler.py:1-759](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L759)
- [api.py:1-377](file://src/qmt_bridge/app/routers/api.py#L1-L377)

## Performance Considerations
- Concurrency limit protects the Windows VM and QMT terminal from overload; tune MAX_CONCURRENT_REQUESTS appropriately.
- Short semaphore wait window avoids long queues; clients should implement retry/backoff on 429.
- Timeouts prevent blocking:
  - QMT_OPERATION_TIMEOUT caps individual QMT calls
  - API_REQUEST_TIMEOUT caps entire request processing
- Market data endpoints may trigger downloads for minute-level bars; consider pre-downloading via dedicated endpoints to reduce latency.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- 403 Forbidden on order submission: Ensure TRADING_ENABLED is True in configuration.
- 404 Not Found on cancellation: Verify order_id exists and is still cancellable.
- 429 Too Many Requests: Reduce client concurrency or increase MAX_CONCURRENT_REQUESTS; implement backoff.
- 504 Gateway Timeout: Increase QMT_OPERATION_TIMEOUT or API_REQUEST_TIMEOUT; investigate QMT responsiveness.
- 503 Service Unavailable: QMT connection not established; check service startup and reconnection logs.

Operational tips:
- Monitor WebSocket events for ORDER_UPDATE and TRADE_REPORT to detect failures early.
- Use GET /orders and GET /trades to reconcile state after disruptions.
- Review server logs for RuntimeError messages indicating connectivity issues.

**Section sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [api.py:242-249](file://src/qmt_bridge/app/routers/api.py#L242-L249)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [qmt_handler.py:605-654](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L654)

## Conclusion
The QMT Bridge exposes robust trading endpoints with clear schemas, strong error handling, and protective concurrency/timeouts. By following the documented workflows and tuning configuration for your environment, you can reliably implement buy/sell operations, monitor order status, and manage batches of orders while maintaining system stability.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Request/Response Schema Reference
- OrderRequest fields: stock_code, volume, price, direction, strategy_id, order_remark
- OrderResponse fields: order_id, message
- Direction values: 23 (Buy), 24 (Sell)
- OrderStatus values: SUBMITTED, FILLED, PARTIALLY_FILLED, CANCELLED, REJECTED, UNKNOWN

**Section sources**
- [models.py:17-58](file://src/qmt_bridge/app/schemas/models.py#L17-L58)
- [reference.md:128-144](file://docs/api/reference.md#L128-L144)

### Example Usage Patterns
- Basic trading: create OrderRequest and submit via POST /orders
- Monitoring: poll GET /orders or listen to WebSocket events
- Batch management: retrieve orders, filter cancellable ones, issue DELETE requests

**Section sources**
- [client_usage.py:142-183](file://examples/client_usage.py#L142-L183)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)