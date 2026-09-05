# Order Submission

<cite>
**Referenced Files in This Document**
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [client_usage.py](file://examples/client_usage.py)
- [README.md](file://README.md)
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

## Introduction
This document explains order submission in the QMT Gate SDK with a focus on the submit_order() method, its OrderRequest parameters, and the simplified buy() and sell() helpers. It covers order types, validation rules, risk controls, retry behavior, concurrent processing patterns, and troubleshooting guidance for production trading systems.

## Project Structure
The order submission path spans four layers:
- SDK client layer: exposes Python methods like submit_order(), buy(), sell()
- HTTP API layer: FastAPI router validates requests and enforces safety gates
- Service adapter layer: maps SDK models to QMT/xtquant calls
- QMT backend: executes orders via xtquant

```mermaid
graph TB
Client["Python SDK<br/>QMTClient"] --> Router["FastAPI Router<br/>/orders"]
Router --> Handler["QMTService<br/>submit_order()"]
Handler --> Backend["xtquant / QMT"]
```

**Diagram sources**
- [sdk.py:169-175](file://src/qmt_bridge/sdk.py#L169-L175)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)

**Section sources**
- [README.md:1-10](file://README.md#L1-L10)
- [sdk.py:1-25](file://src/qmt_bridge/sdk.py#L1-L25)

## Core Components
- OrderRequest model defines the contract for order submissions.
- QMTClient.submit_order() posts an OrderRequest to the service.
- QMTClient.buy()/sell() are convenience wrappers that set direction and defaults.
- QMTService.submit_order() translates price logic and calls the underlying trader.
- FastAPI router enforces TRADING_ENABLED and concurrency/timeouts.

Key responsibilities:
- Validation: Pydantic schema + router checks
- Risk control: TRADING_ENABLED flag, timeouts, concurrency limits
- Execution: mapping to QMT constants and order execution
- Reliability: retries for network/server errors, WebSocket event tracking

**Section sources**
- [models.py:43-57](file://src/qmt_bridge/app/schemas/models.py#L43-L57)
- [sdk.py:169-175](file://src/qmt_bridge/sdk.py#L169-L175)
- [sdk.py:374-421](file://src/qmt_bridge/sdk.py#L374-L421)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)

## Architecture Overview
End-to-end order flow from SDK to QMT:

```mermaid
sequenceDiagram
participant App as "Your Strategy"
participant SDK as "QMTClient"
participant API as "FastAPI /orders"
participant Svc as "QMTService"
participant QMT as "xtquant/QMT"
App->>SDK : submit_order(OrderRequest)
SDK->>API : POST /orders (JSON)
API->>API : check TRADING_ENABLED
API->>Svc : call submit_order(order)
Svc->>QMT : order_stock(...)
QMT-->>Svc : order_id or error
Svc-->>API : order_id
API-->>SDK : 200 {order_id}
SDK-->>App : OrderResponse
```

**Diagram sources**
- [sdk.py:169-175](file://src/qmt_bridge/sdk.py#L169-L175)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)

## Detailed Component Analysis

### OrderRequest and Direction
OrderRequest fields used by order submission:
- stock_code: instrument identifier string
- volume: positive integer
- price: float; 0 means market price at best counterparty price
- strategy_id: string tag for attribution
- order_remark: free-form remark
- direction: enum with BUY=23, SELL=24

Direction values align with QMT conventions:
- 23 = Buy
- 24 = Sell

Price type mapping is handled by the service layer based on price value.

**Section sources**
- [models.py:31-51](file://src/qmt_bridge/app/schemas/models.py#L31-L51)

### submit_order() Method
Behavior:
- Serializes OrderRequest to JSON and POSTs to /orders
- Uses built-in retry helper for transient server/network failures
- Returns OrderResponse with order_id

Retry policy:
- Non-order POST endpoints retry up to configured max_retries on 5xx or network errors
- Order POST endpoints do not auto-retry to avoid duplicate orders; they rely on idempotency and upstream handling

Error handling:
- Non-200 responses raise RuntimeError with payload details

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:169-175](file://src/qmt_bridge/sdk.py#L169-L175)

### buy() and sell() Helpers
Simplified interfaces:
- buy(code, volume, price=0, strategy_id="default", order_remark="")
  - Sets direction=23 (Buy)
  - Defaults order_remark to "buy-{code}" if empty
- sell(code, volume, price=0, strategy_id="default", order_remark="")
  - Sets direction=24 (Sell)
  - Defaults order_remark to "sell-{code}" if empty

Both post directly to /orders using the same retry helper and return OrderResponse.

Use these when you want concise syntax without constructing OrderRequest manually.

**Section sources**
- [sdk.py:374-421](file://src/qmt_bridge/sdk.py#L374-L421)

### Price Type and Order Types
How price determines order type:
- If price > 0: limit order (FIX_PRICE)
- If price == 0: market order using best counterparty price first (MARKET_PEER_PRICE_FIRST)

This mapping occurs in the service layer before calling the underlying trader.

Practical implications:
- Use price=0 for market orders
- Use explicit price for limit orders
- Avoid passing ambiguous numeric price types directly; rely on the service’s mapping

**Section sources**
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)

### Server-Side Safety and Concurrency Controls
Trading gate:
- The router checks TRADING_ENABLED; if disabled, returns 403 regardless of request content

Concurrency and timeouts:
- A global semaphore limits concurrent requests to protect the Windows VM and QMT terminal
- Each QMT call runs in a thread pool with per-operation timeout
- The whole API request has an overall timeout

These controls help prevent overload and ensure predictable latency under load.

**Section sources**
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [config.py:107-154](file://src/qmt_bridge/app/core/config.py#L107-L154)

### Data Flow and Event Tracking
After submission:
- QMT callbacks push ORDER_UPDATE and TRADE_REPORT events into a queue
- WebSocket endpoint streams events to clients
- Reconnection logic syncs missed orders/trades after reconnect

This enables real-time monitoring and reconciliation of order states.

**Section sources**
- [qmt_handler.py:489-581](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L581)
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

## Dependency Analysis
Order submission depends on:
- SDK models for validation
- Router for safety gates and error mapping
- Service adapter for QMT integration
- Configuration for timeouts and flags

```mermaid
graph LR
Models["schemas/models.py"] --> Router["routers/api.py"]
Router --> Handler["services/qmt_handler.py"]
Config["core/config.py"] --> Router
Config --> Handler
SDK["sdk.py"] --> Router
```

**Diagram sources**
- [models.py:43-57](file://src/qmt_bridge/app/schemas/models.py#L43-L57)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)
- [config.py:107-154](file://src/qmt_bridge/app/core/config.py#L107-L154)
- [sdk.py:169-175](file://src/qmt_bridge/sdk.py#L169-L175)

**Section sources**
- [models.py:43-57](file://src/qmt_bridge/app/schemas/models.py#L43-L57)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)
- [config.py:107-154](file://src/qmt_bridge/app/core/config.py#L107-L154)
- [sdk.py:169-175](file://src/qmt_bridge/sdk.py#L169-L175)

## Performance Considerations
- Avoid sending duplicate orders: the SDK does not auto-retry order POST requests to prevent duplicates. Implement idempotency at the application level if needed.
- Use reasonable volumes and prices: large volumes or extreme prices may be rejected by the exchange or broker. Validate against instrument specs and available liquidity.
- Respect timeouts and concurrency limits: tune MAX_CONCURRENT_REQUESTS, QMT_OPERATION_TIMEOUT, and API_REQUEST_TIMEOUT according to your environment.
- Prefer batch operations where possible for data queries; keep order submissions single and deliberate.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide

Common failures and remedies:
- Trading disabled:
  - Symptom: 403 Forbidden on order submission
  - Cause: TRADING_ENABLED=False
  - Action: Enable trading only in controlled environments; verify configuration

- Not connected or unavailable:
  - Symptom: 503 Service Unavailable
  - Cause: QMT service not connected or query unavailable
  - Action: Ensure QMT service started and connected; check logs for connection status

- Order submission failed:
  - Symptom: 400 Bad Request
  - Cause: Underlying order returned failure code or None
  - Action: Check order parameters (stock_code, volume, price, direction); review QMT error events via WebSocket

- Too many concurrent requests:
  - Symptom: 429 Too Many Requests
  - Cause: Exceeded MAX_CONCURRENT_REQUESTS
  - Action: Reduce concurrency or increase limit; implement backoff in caller

- Timeouts:
  - Symptom: 504 Gateway Timeout
  - Cause: Operation or API exceeded configured timeouts
  - Action: Increase QMT_OPERATION_TIMEOUT or API_REQUEST_TIMEOUT; investigate slow QMT responses

- Network or server errors:
  - Symptom: Retryable errors on non-order endpoints
  - Behavior: SDK retries on 5xx and network errors with linear backoff
  - Action: Inspect logs; adjust retry settings if necessary

- Order state reconciliation:
  - Use WebSocket events ORDER_UPDATE and TRADE_REPORT to track order lifecycle
  - After reconnection, missed events are synced automatically

**Section sources**
- [api.py:31-118](file://src/qmt_bridge/app/routers/api.py#L31-L118)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [qmt_handler.py:489-581](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L581)
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)

## Best Practices for Production

Order validation and risk management:
- Validate stock_code against instrument info before ordering
- Enforce minimum lot sizes and price bands based on instrument details
- Cap maximum order size per symbol and per day
- Require strategy_id and meaningful order_remark for auditability
- Always run with TRADING_ENABLED off in non-production environments

Retry and idempotency:
- Do not rely on automatic retries for order POST; design callers to be idempotent
- Track order_id and use it to deduplicate retries at the application layer
- On failure, log full context and consider canceling stale orders

Concurrent processing:
- Limit concurrent order submissions to protect QMT stability
- Use queues to serialize order placement when multiple strategies trade the same symbol
- Monitor WebSocket events to detect and react to partial fills or cancellations

Operational hygiene:
- Keep logs structured and enable file logging for audit trails
- Set appropriate timeouts and concurrency limits via configuration
- Regularly test connectivity and order flows in a sandbox

[No sources needed since this section provides general guidance]

## Practical Examples

Using OrderRequest with submit_order():
- Construct OrderRequest with stock_code, volume, price, direction, strategy_id, order_remark
- Call submit_order() and handle OrderResponse or exceptions

Using buy() and sell() helpers:
- Provide code, volume, optional price, strategy_id, and order_remark
- Direction is set automatically (buy=23, sell=24)

Reference usage patterns can be found in the example script.

**Section sources**
- [client_usage.py:142-163](file://examples/client_usage.py#L142-L163)
- [sdk.py:374-421](file://src/qmt_bridge/sdk.py#L374-L421)

## Conclusion
The QMT Gate SDK provides a clear, safe, and robust order submission pipeline. OrderRequest defines the contract, the SDK offers both explicit and helper methods, and the server enforces critical safety and performance controls. By following the validation, risk, and operational guidelines above, production systems can submit orders reliably while maintaining visibility through real-time events and strong error handling.

[No sources needed since this section summarizes without analyzing specific files]