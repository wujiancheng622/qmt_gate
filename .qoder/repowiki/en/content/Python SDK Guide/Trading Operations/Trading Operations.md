# Trading Operations

<cite>
**Referenced Files in This Document**
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [client_usage.py](file://examples/client_usage.py)
- [reference.md](file://docs/api/reference.md)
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
This document explains trading operations in the QMT Gate SDK with a focus on order submission, cancellation, status queries, and trade history retrieval. It covers how to use OrderRequest objects for limit and market orders, buy/sell helper methods, error handling, retry logic, validation, risk management considerations, and concurrent processing patterns suitable for production trading systems.

## Project Structure
The trading flow spans four layers:
- Client SDK: exposes Pythonic async methods over HTTP and WebSocket.
- API Router: validates requests, enforces concurrency limits, and maps errors to HTTP codes.
- Service Layer: adapts to QMT/xtquant and manages connection lifecycle and callbacks.
- Data Models: shared request/response schemas used by both client and server.

```mermaid
graph TB
Client["QMTClient (SDK)"] --> Router["FastAPI Router"]
Router --> Service["QMTService (QMT/xtquant adapter)"]
Service --> QMT["QMT/xtquant Engine"]
Client <-- WS["WebSocket Events"]
```

**Diagram sources**
- [sdk.py:62-200](file://src/qmt_bridge/sdk.py#L62-L200)
- [api.py:105-265](file://src/qmt_bridge/app/routers/api.py#L105-L265)
- [qmt_handler.py:35-127](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L127)

**Section sources**
- [sdk.py:1-120](file://src/qmt_bridge/sdk.py#L1-L120)
- [api.py:1-120](file://src/qmt_bridge/app/routers/api.py#L1-L120)
- [qmt_handler.py:1-127](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L127)

## Core Components
- OrderRequest: defines stock_code, volume, price, direction, strategy_id, order_remark. Price=0 indicates market order; positive price indicates limit order. Direction uses BUY=23, SELL=24.
- QMTClient.submit_order(): posts OrderRequest to /orders and returns OrderResponse.
- QMTClient.buy()/sell(): convenience helpers that set direction and default remarks, then post to /orders.
- QMTClient.cancel_order(): deletes an order by order_id.
- QMTClient.get_orders(): queries orders with optional cancelable_only filter.
- QMTClient.get_trades(): queries trades.
- QMTService.submit_order(): maps OrderRequest to QMT order type based on price and calls xtquant order_stock.
- Router create_order/cancel_order/get_orders/get_trades: enforce TRADING_ENABLED flag, concurrency limits, timeouts, and error mapping.

**Section sources**
- [models.py:17-58](file://src/qmt_bridge/app/schemas/models.py#L17-L58)
- [sdk.py:169-200](file://src/qmt_bridge/sdk.py#L169-L200)
- [sdk.py:374-421](file://src/qmt_bridge/sdk.py#L374-L421)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [api.py:242-265](file://src/qmt_bridge/app/routers/api.py#L242-L265)

## Architecture Overview
End-to-end order submission sequence from SDK to QMT:

```mermaid
sequenceDiagram
participant App as "Your Strategy"
participant SDK as "QMTClient"
participant API as "FastAPI Router"
participant SVC as "QMTService"
participant QMT as "QMT/xtquant"
App->>SDK : submit_order(OrderRequest)
SDK->>API : POST /orders {OrderRequest}
API->>API : check TRADING_ENABLED, concurrency, timeout
API->>SVC : submit_order(order)
SVC->>SVC : map price to FIX_PRICE or MARKET_PEER_PRICE_FIRST
SVC->>QMT : order_stock(...)
QMT-->>SVC : order_id or error
SVC-->>API : order_id
API-->>SDK : 200 + OrderResponse
SDK-->>App : OrderResponse
```

**Diagram sources**
- [sdk.py:169-175](file://src/qmt_bridge/sdk.py#L169-L175)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)

## Detailed Component Analysis

### Order Submission with submit_order and OrderRequest
- OrderRequest fields:
  - stock_code: instrument identifier
  - volume: integer > 0
  - price: float; 0 means market order; positive value means limit order
  - direction: BUY=23 or SELL=24
  - strategy_id: optional tag for tracking
  - order_remark: optional note or signal ID
- QMTClient.submit_order serializes OrderRequest and POSTs to /orders. On non-200, raises RuntimeError with payload.
- Router create_order:
  - Enforces TRADING_ENABLED; otherwise returns 403.
  - Calls service via _call_api which applies concurrency limiting and timeouts.
  - Validates result; if order_id is invalid, returns 400.
- QMTService.submit_order:
  - Requires connected state; otherwise raises RuntimeError.
  - Determines price_type:
    - If price > 0: FIX_PRICE (limit order)
    - Else: MARKET_PEER_PRICE_FIRST (market order using best counterparty price)
  - Delegates to xtquant.order_stock with account, code, direction, volume, price_type, price, strategy_id, remark.

```mermaid
flowchart TD
Start(["submit_order"]) --> CheckPrice{"price > 0?"}
CheckPrice --> |Yes| Limit["Use FIX_PRICE (Limit Order)"]
CheckPrice --> |No| Market["Use MARKET_PEER_PRICE_FIRST (Market Order)"]
Limit --> CallQMT["Call QMT order_stock(...)"]
Market --> CallQMT
CallQMT --> Result{"order_id valid?"}
Result --> |Yes| ReturnOK["Return OrderResponse"]
Result --> |No| ReturnErr["Raise 400 Bad Request"]
```

**Diagram sources**
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)

**Section sources**
- [models.py:43-58](file://src/qmt_bridge/app/schemas/models.py#L43-L58)
- [sdk.py:169-175](file://src/qmt_bridge/sdk.py#L169-L175)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)

### Helper Methods buy() and sell()
- buy(code, volume, price=0, strategy_id="default", order_remark=""):
  - Sets direction=BUY (23) and defaults remark to "buy-{code}".
  - Posts directly to /orders and returns OrderResponse.
- sell(code, volume, price=0, strategy_id="default", order_remark=""):
  - Sets direction=SELL (24) and defaults remark to "sell-{code}".
  - Posts directly to /orders and returns OrderResponse.
- These are convenience wrappers around the same REST endpoint used by submit_order.

**Section sources**
- [sdk.py:374-421](file://src/qmt_bridge/sdk.py#L374-L421)
- [reference.md:14-58](file://docs/api/reference.md#L14-L58)

### Order Cancellation with cancel_order()
- QMTClient.cancel_order(order_id): DELETE /orders/{order_id}.
- Router cancel_order:
  - Calls service via _call_api.
  - If result is None or negative, returns 404 with detail indicating not found or cannot cancel.
- QMTService.cancel_order:
  - Requires connected state; otherwise raises RuntimeError.
  - Calls xtquant.cancel_order_stock with account and order_id.

```mermaid
sequenceDiagram
participant App as "Your Strategy"
participant SDK as "QMTClient"
participant API as "FastAPI Router"
participant SVC as "QMTService"
participant QMT as "QMT/xtquant"
App->>SDK : cancel_order(order_id)
SDK->>API : DELETE /orders/{order_id}
API->>SVC : cancel_order(order_id)
SVC->>QMT : cancel_order_stock(...)
QMT-->>SVC : result_code
SVC-->>API : result_code
API-->>SDK : 200 or 404
```

**Diagram sources**
- [sdk.py:177-183](file://src/qmt_bridge/sdk.py#L177-L183)
- [api.py:242-249](file://src/qmt_bridge/app/routers/api.py#L242-L249)
- [qmt_handler.py:302-307](file://src/qmt_bridge/app/services/qmt_handler.py#L302-L307)

**Section sources**
- [sdk.py:177-183](file://src/qmt_bridge/sdk.py#L177-L183)
- [api.py:242-249](file://src/qmt_bridge/app/routers/api.py#L242-L249)
- [qmt_handler.py:302-307](file://src/qmt_bridge/app/services/qmt_handler.py#L302-L307)

### Order Status Queries with get_orders()
- QMTClient.get_orders(cancelable_only=False): GET /orders with query param.
- Router get_orders: calls service.query_orders and wraps results into {"orders": [...]}.
- QMTService.query_orders:
  - Requires connected state; otherwise raises RuntimeError.
  - Returns list of dicts with order_id, stock_code, order_status, volumes, price, strategy_name, remark, direction, offset_flag, order_type, order_time.

**Section sources**
- [sdk.py:185-192](file://src/qmt_bridge/sdk.py#L185-L192)
- [api.py:252-257](file://src/qmt_bridge/app/routers/api.py#L252-L257)
- [qmt_handler.py:309-333](file://src/qmt_bridge/app/services/qmt_handler.py#L309-L333)

### Trade History Retrieval with get_trades()
- QMTClient.get_trades(): GET /trades.
- Router get_trades: calls service.query_trades and wraps results into {"trades": [...]}.
- QMTService.query_trades:
  - Requires connected state; otherwise raises RuntimeError.
  - Returns list of dicts with order_id, stock_code, traded_price/volume/time/amount, strategy_name, remark, direction, offset_flag.

**Section sources**
- [sdk.py:194-200](file://src/qmt_bridge/sdk.py#L194-L200)
- [api.py:260-265](file://src/qmt_bridge/app/routers/api.py#L260-L265)
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)

### Real-time Event Streaming (Orders and Trades)
- QMTService implements XtQuantTraderCallback:
  - on_stock_order: pushes ORDER_UPDATE events to queue.
  - on_stock_trade: pushes TRADE_REPORT events to queue.
  - on_order_error/on_cancel_error: push error events.
  - on_disconnected: triggers reconnect and notifies clients.
- Router websocket_endpoint polls qmt_service.queue and sends JSON events to WebSocket clients.
- QMTClient.listen_events connects to ws://.../ws/events and dispatches events to user callbacks on_order_update and on_trade_report.

```mermaid
sequenceDiagram
participant QMT as "QMT/xtquant"
participant SVC as "QMTService"
participant API as "WebSocket Endpoint"
participant Client as "QMTClient"
QMT-->>SVC : on_stock_order/on_stock_trade
SVC->>SVC : queue.put(event)
API->>SVC : queue.get_nowait()
API-->>Client : send_json(event)
Client->>Client : call on_order_update/on_trade_report(data)
```

**Diagram sources**
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

**Section sources**
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

## Dependency Analysis
Key dependencies and coupling:
- sdk.py depends on models.OrderRequest/OrderResponse and aiohttp for HTTP/WebSocket.
- api.py depends on models.OrderRequest and services.qmt_handler.QMTService.
- qmt_handler.py depends on xtquant constants and classes for trading and market data.
- All trading endpoints pass through router-level concurrency control and timeouts before reaching QMTService.

```mermaid
graph LR
SDK["sdk.py"] --> Models["models.py"]
SDK --> API["api.py"]
API --> Models
API --> Service["qmt_handler.py"]
Service --> XTQ["xtquant (external)"]
```

**Diagram sources**
- [sdk.py:14-24](file://src/qmt_bridge/sdk.py#L14-L24)
- [api.py:22-27](file://src/qmt_bridge/app/routers/api.py#L22-L27)
- [qmt_handler.py:14-25](file://src/qmt_bridge/app/services/qmt_handler.py#L14-L25)

**Section sources**
- [sdk.py:14-24](file://src/qmt_bridge/sdk.py#L14-L24)
- [api.py:22-27](file://src/qmt_bridge/app/routers/api.py#L22-L27)
- [qmt_handler.py:14-25](file://src/qmt_bridge/app/services/qmt_handler.py#L14-L25)

## Performance Considerations
- Concurrency protection:
  - Router uses a semaphore to limit concurrent QMT operations, returning 429 when exceeded to avoid overwhelming QMT.
  - Each QMT call runs in a thread pool with per-call timeout; API layer adds overall request timeout.
- Retry behavior:
  - SDK retries only on 5xx/network errors/timeouts with linear backoff; order POST paths disable automatic retries to prevent duplicate submissions.
- WebSocket event loop:
  - Uses heartbeat and graceful reconnection with exponential-like delays to reduce churn.
- Data transformations:
  - Service converts DataFrame-style outputs to JSON-friendly structures to minimize client-side overhead.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- Trading disabled:
  - If TRADING_ENABLED is False, order creation returns 403. Enable trading in configuration before submitting orders.
- Not connected:
  - QMTService checks connected state; if not connected, raises RuntimeError. The router maps this to 503. Ensure QMT service started and connected successfully.
- Invalid order parameters:
  - Router validates OrderRequest via Pydantic; invalid fields return 422. Validate stock_code, volume > 0, direction in {BUY, SELL}, and price >= 0.
- Cancel failures:
  - If order does not exist or cannot be cancelled, router returns 404. Use get_orders to verify cancellable status before attempting cancel.
- Network/server errors:
  - SDK retries on 5xx/network errors/timeouts. For persistent failures, inspect logs and ensure network stability and service health.

**Section sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [api.py:242-249](file://src/qmt_bridge/app/routers/api.py#L242-L249)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)

## Conclusion
The QMT Gate SDK provides a robust, layered approach to trading operations:
- Clear separation between client SDK, API routing, and QMT adaptation.
- Strong validation via Pydantic models and explicit enums for direction and status.
- Safe defaults for market vs limit orders via price semantics.
- Built-in retry and concurrency controls to protect downstream QMT systems.
- Real-time event streaming for order updates and trade reports.
For production systems, combine these features with application-level validation, idempotency strategies, and comprehensive monitoring.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Best Practices for Production Trading Systems
- Order validation:
  - Validate stock_code format, volume > 0, price >= 0, direction in {BUY, SELL}.
  - Use strategy_id and order_remark for traceability and audit.
- Risk management:
  - Pre-check available cash and positions before submitting orders.
  - Respect daily loss limits and position caps at the application layer.
  - Use limit orders where possible to control execution price; use market orders cautiously.
- Error handling and retries:
  - Catch network errors and handle 5xx retries with backoff.
  - Treat 4xx as client errors; do not retry without fixing inputs.
  - Log all order attempts and outcomes with correlation IDs.
- Concurrent processing:
  - Use asyncio.gather for independent reads (assets, positions, sectors).
  - Serialize writes (orders, cancels) to avoid race conditions and duplicate submissions.
  - Leverage router-level concurrency limits; add application-level throttling if necessary.
- Idempotency:
  - Avoid duplicate submits by tracking pending orders and deduplicating by strategy_id + stock_code + side + timestamp windows.
- Monitoring:
  - Track latency, error rates, and order fill ratios.
  - Alert on repeated failures or disconnections.

[No sources needed since this section provides general guidance]

### Examples and References
- Example usage of trading flows and WebSocket listening:
  - See examples demonstrating basic queries, market data, trading operations, and batch operations.
- API reference:
  - Endpoints, parameters, and response formats for trading and market data.

**Section sources**
- [client_usage.py:142-191](file://examples/client_usage.py#L142-L191)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)
- [reference.md:14-58](file://docs/api/reference.md#L14-L58)
- [sdk_guide.md:80-107](file://docs/guides/sdk_guide.md#L80-L107)