# Trading Operations

<cite>
**Referenced Files in This Document**
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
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
This document explains the trading operations layer that wraps xtquant/QMT functionality to provide a stable, secure, and easy-to-use interface for order submission, cancellation, position queries, and asset management. It focuses on:
- Order submission via submit_order(), including price type handling (FIX_PRICE vs MARKET_PEER_PRICE_FIRST), validation, and error propagation.
- Order cancellation via cancel_order().
- Position queries via get_positions() and asset management via get_assets().
- The OrderRequest model structure, direction enums, and volume constraints.
- Examples of limit orders, market orders, batch operations, and error handling patterns.
- Relationship with QMT terminal state, thread safety considerations, and connection requirements.

## Project Structure
The trading operations span four layers:
- API Router: exposes HTTP endpoints, enforces concurrency limits, timeouts, and maps errors to HTTP status codes.
- Service Layer: adapts xtquant calls, manages QMT connection lifecycle, handles callbacks, and implements core trading logic.
- Data Models: defines request/response schemas and enums used across layers.
- Client SDK: provides an async Python client to call the REST API and listen to WebSocket events.

```mermaid
graph TB
Client["Client SDK<br/>QMTClient"] --> API["FastAPI Router<br/>/orders, /positions, /assets"]
API --> Service["QMTService<br/>xtquant adapter"]
Service --> QMT["XtQuantTrader<br/>QMT Terminal"]
Service --> Queue["Event Queue<br/>WebSocket push"]
Client <-- WS["WebSocket Events<br/>/ws/events"]
```

**Diagram sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:35-127](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L127)
- [sdk.py:169-183](file://src/qmt_bridge/sdk.py#L169-L183)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

**Section sources**
- [api.py:1-101](file://src/qmt_bridge/app/routers/api.py#L1-L101)
- [qmt_handler.py:1-75](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L75)
- [models.py:1-92](file://src/qmt_bridge/app/schemas/models.py#L1-L92)
- [sdk.py:1-183](file://src/qmt_bridge/sdk.py#L1-L183)

## Core Components
- OrderRequest and Direction: define order fields, direction enum values, and validation rules.
- QMTService: singleton managing XtQuantTrader, connection state, order submission/cancellation, positions/assets, and event callbacks.
- FastAPI Router: endpoints for orders, positions, assets, trades; concurrency limiting and timeout protection; error mapping.
- QMTClient SDK: async methods to submit orders, cancel orders, query positions/assets, and listen to real-time events.

Key responsibilities:
- Price type selection based on order.price.
- Validation via Pydantic models.
- Error propagation from xtquant through service to API to SDK.
- Thread-safe event queue bridging callback threads to WebSocket clients.

**Section sources**
- [models.py:17-52](file://src/qmt_bridge/app/schemas/models.py#L17-L52)
- [qmt_handler.py:102-166](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L166)
- [api.py:105-141](file://src/qmt_bridge/app/routers/api.py#L105-L141)
- [sdk.py:153-183](file://src/qmt_bridge/sdk.py#L153-L183)

## Architecture Overview
End-to-end flow for order submission:
- Client SDK constructs an OrderRequest and calls submit_order().
- SDK sends POST /orders to the API router.
- Router checks TRADING_ENABLED, applies concurrency limits and timeouts, then calls qmt_service.submit_order().
- Service selects price type based on order.price and calls xtquant.order_stock().
- Responses are returned to SDK; errors are mapped to HTTP status codes and raised as exceptions in SDK.

```mermaid
sequenceDiagram
participant C as "Client SDK"
participant R as "FastAPI Router"
participant S as "QMTService"
participant X as "XtQuantTrader"
C->>R : POST /orders {OrderRequest}
R->>R : Check TRADING_ENABLED, acquire semaphore
R->>S : submit_order(order)
S->>S : Select price_type by order.price
S->>X : order_stock(account, code, direction, volume, price_type, price, strategy_id, remark)
X-->>S : return order_id or -1
S-->>R : order_id
R-->>C : 200 OK {OrderResponse}
```

**Diagram sources**
- [sdk.py:169-175](file://src/qmt_bridge/sdk.py#L169-L175)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)

**Section sources**
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)

## Detailed Component Analysis

### Order Submission: submit_order()
- Price type handling:
  - If order.price > 0, use FIX_PRICE (limit order).
  - If order.price == 0, use MARKET_PEER_PRICE_FIRST (market order using best counterparty price).
- Validation:
  - OrderRequest enforces stock_code, volume > 0, price default 0.0, direction required, optional strategy_id and order_remark.
- Error propagation:
  - If QMT not connected, service raises RuntimeError which is mapped to HTTP 503 by the router.
  - If order submission returns -1 or None, router raises HTTP 400.
  - SDK raises RuntimeError when status != 200.

```mermaid
flowchart TD
Start(["submit_order(entry)"]) --> CheckConnected{"QMT connected?"}
CheckConnected --> |No| RaiseConnErr["Raise 'QMT not connected'"]
CheckConnected --> |Yes| DecidePrice{"order.price > 0?"}
DecidePrice --> |Yes| UseFix["price_type = FIX_PRICE"]
DecidePrice --> |No| UseMarket["price_type = MARKET_PEER_PRICE_FIRST"]
UseFix --> CallXT["order_stock(...)"]
UseMarket --> CallXT
CallXT --> Result{"order_id valid?"}
Result --> |Yes| ReturnOK["Return order_id"]
Result --> |No| RaiseFail["Raise 'Order submission failed'"]
```

**Diagram sources**
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [sdk.py:169-175](file://src/qmt_bridge/sdk.py#L169-L175)

**Section sources**
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)
- [models.py:43-52](file://src/qmt_bridge/app/schemas/models.py#L43-L52)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [sdk.py:169-175](file://src/qmt_bridge/sdk.py#L169-L175)

### Order Cancellation: cancel_order()
- Endpoint: DELETE /orders/{order_id}.
- Service method cancels via xtquant.cancel_order_stock(account, order_id).
- Router validates result; if None or negative, returns HTTP 404.
- SDK method cancel_order() raises RuntimeError on non-200 responses.

```mermaid
sequenceDiagram
participant C as "Client SDK"
participant R as "FastAPI Router"
participant S as "QMTService"
participant X as "XtQuantTrader"
C->>R : DELETE /orders/{order_id}
R->>S : cancel_order(order_id)
S->>X : cancel_order_stock(account, order_id)
X-->>S : result code
S-->>R : result code
R-->>C : 200 OK or 404
```

**Diagram sources**
- [api.py:242-249](file://src/qmt_bridge/app/routers/api.py#L242-L249)
- [qmt_handler.py:302-307](file://src/qmt_bridge/app/services/qmt_handler.py#L302-L307)
- [sdk.py:177-183](file://src/qmt_bridge/sdk.py#L177-L183)

**Section sources**
- [api.py:242-249](file://src/qmt_bridge/app/routers/api.py#L242-L249)
- [qmt_handler.py:302-307](file://src/qmt_bridge/app/services/qmt_handler.py#L302-L307)
- [sdk.py:177-183](file://src/qmt_bridge/sdk.py#L177-L183)

### Position Queries: get_positions()
- Endpoint: GET /positions.
- Service calls xtquant.query_stock_positions(account) and transforms results into a list of dictionaries with account_id, stock_code, volume, can_use_volume, open_price, market_value.
- SDK returns a list of Position objects constructed from response data.

```mermaid
sequenceDiagram
participant C as "Client SDK"
participant R as "FastAPI Router"
participant S as "QMTService"
participant X as "XtQuantTrader"
C->>R : GET /positions
R->>S : get_positions()
S->>X : query_stock_positions(account)
X-->>S : positions list
S-->>R : transformed positions
R-->>C : {"positions" : [...]}
C->>C : Build List[Position]
```

**Diagram sources**
- [api.py:136-141](file://src/qmt_bridge/app/routers/api.py#L136-L141)
- [qmt_handler.py:142-166](file://src/qmt_bridge/app/services/qmt_handler.py#L142-L166)
- [sdk.py:161-167](file://src/qmt_bridge/sdk.py#L161-L167)

**Section sources**
- [api.py:136-141](file://src/qmt_bridge/app/routers/api.py#L136-L141)
- [qmt_handler.py:142-166](file://src/qmt_bridge/app/services/qmt_handler.py#L142-L166)
- [sdk.py:161-167](file://src/qmt_bridge/sdk.py#L161-L167)

### Asset Management: get_assets()
- Endpoint: GET /assets.
- Service calls xtquant.query_stock_asset(account); if None, raises RuntimeError.
- Router maps asset object to JSON with cash, market_value, total_asset.
- SDK returns AssetResponse with typed fields.

```mermaid
sequenceDiagram
participant C as "Client SDK"
participant R as "FastAPI Router"
participant S as "QMTService"
participant X as "XtQuantTrader"
C->>R : GET /assets
R->>S : get_assets()
S->>X : query_stock_asset(account)
X-->>S : asset object
S-->>R : asset object
R-->>C : {"cash", "market_value", "total_asset"}
C->>C : Build AssetResponse
```

**Diagram sources**
- [api.py:120-134](file://src/qmt_bridge/app/routers/api.py#L120-L134)
- [qmt_handler.py:129-140](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L140)
- [sdk.py:153-159](file://src/qmt_bridge/sdk.py#L153-L159)

**Section sources**
- [api.py:120-134](file://src/qmt_bridge/app/routers/api.py#L120-L134)
- [qmt_handler.py:129-140](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L140)
- [sdk.py:153-159](file://src/qmt_bridge/sdk.py#L153-L159)

### OrderRequest Model, Direction Enum, Volume Constraints
- OrderRequest fields:
  - stock_code: string, required.
  - volume: integer, must be greater than 0.
  - price: float, default 0.0 (0 means market price).
  - strategy_id: string, default "default".
  - order_remark: string, default "".
  - direction: Direction enum, required.
- Direction enum:
  - BUY = 23
  - SELL = 24
- These constraints ensure safe and consistent order payloads across SDK and API.

**Section sources**
- [models.py:31-52](file://src/qmt_bridge/app/schemas/models.py#L31-L52)

### Examples: Limit Orders, Market Orders, Batch Operations, Error Handling
- Limit order example:
  - Construct OrderRequest with price > 0 and direction.BUY or direction.SELL; call submit_order().
  - See usage pattern in examples.
- Market order example:
  - Construct OrderRequest with price = 0; submit_order() will use MARKET_PEER_PRICE_FIRST.
- Batch operations:
  - Use asyncio.gather to concurrently call get_assets(), get_positions(), get_orders(), get_sectors() for efficient multi-query workflows.
- Error handling patterns:
  - SDK raises RuntimeError on non-200 responses; handle with try/except around async calls.
  - Router maps connection/unavailable errors to HTTP 503; order submission failures to HTTP 400; timeouts to HTTP 504.

**Section sources**
- [client_usage.py:142-191](file://examples/client_usage.py#L142-L191)
- [client_usage.py:273-300](file://examples/client_usage.py#L273-L300)
- [sdk.py:169-183](file://src/qmt_bridge/sdk.py#L169-L183)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)

### Relationship with QMT Terminal State, Thread Safety, and Connection Requirements
- Connection lifecycle:
  - QMTService initializes XtQuantTrader with session_id and subscribes to the account upon successful connect.
  - On disconnect, it sets connected=False, pushes an ERROR event, and starts a background reconnect thread.
- Reconnect mechanism:
  - Background thread periodically attempts to create a new XtQuantTrader, register callbacks, start, and connect.
  - On success, replaces old trader, sets connected=True, notifies clients, and syncs missed orders/trades using query_stock_orders/query_stock_trades with deduplication via pushed order IDs and trade keys.
- Thread safety:
  - Callbacks run in QMT callback threads; they push events into a thread-safe queue.Queue consumed by WebSocket endpoint.
  - This decouples callback threads from async WebSocket sending, preventing race conditions.
- Concurrency and timeouts:
  - Router uses an asyncio.Semaphore to limit concurrent requests to protect QMT terminal.
  - Each QMT call runs in a thread pool via asyncio.to_thread with per-operation timeout; overall API request also has a timeout wrapper.
- Configuration:
  - ACCOUNT_ID and MINI_QMT_PATH are required; TRADING_ENABLED gates order submission at the API layer.
  - Timeouts and retry settings are configurable via environment variables.

```mermaid
stateDiagram-v2
[*] --> Disconnected
Disconnected --> Connecting : "start()"
Connecting --> Connected : "connect() == 0"
Connected --> Disconnected : "on_disconnected()"
Disconnected --> Connecting : "_reconnect_loop()"
Connected --> Connected : "normal operation"
```

**Diagram sources**
- [qmt_handler.py:76-100](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L100)
- [qmt_handler.py:605-689](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L689)

**Section sources**
- [qmt_handler.py:35-75](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L75)
- [qmt_handler.py:605-755](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L755)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

## Dependency Analysis
- SDK depends on models.OrderRequest and models.OrderResponse for request/response typing.
- Router depends on models.OrderRequest and services.qmt_handler.qmt_service for business logic.
- Service depends on xtquant constants and APIs for trading and market data.
- Config centralizes environment-driven settings used by router and service.

```mermaid
graph LR
SDK["SDK<br/>sdk.py"] --> Models["Models<br/>models.py"]
Router["Router<br/>api.py"] --> Models
Router --> Service["Service<br/>qmt_handler.py"]
Service --> XTQ["xtquant"]
Router --> Config["Config<br/>config.py"]
```

**Diagram sources**
- [sdk.py:23-24](file://src/qmt_bridge/sdk.py#L23-L24)
- [api.py:25-27](file://src/qmt_bridge/app/routers/api.py#L25-L27)
- [qmt_handler.py:20-25](file://src/qmt_bridge/app/services/qmt_handler.py#L20-L25)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

**Section sources**
- [sdk.py:23-24](file://src/qmt_bridge/sdk.py#L23-L24)
- [api.py:25-27](file://src/qmt_bridge/app/routers/api.py#L25-L27)
- [qmt_handler.py:20-25](file://src/qmt_bridge/app/services/qmt_handler.py#L20-L25)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

## Performance Considerations
- Concurrency control:
  - Semaphore limits concurrent requests to protect QMT terminal and avoid overload.
- Timeout protection:
  - Per-operation timeout prevents hanging calls; API-level timeout caps end-to-end latency.
- Event queue:
  - Using queue.Queue ensures thread-safe delivery of events from callback threads to WebSocket consumers.
- Data transformation:
  - Market data conversion from DataFrame-style to JSON-friendly structures avoids serialization issues and improves client consumption.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- QMT not connected:
  - Service raises RuntimeError; router maps to HTTP 503. Ensure QMT service started and connected successfully; check logs for connection status.
- Order submission failure:
  - Router returns HTTP 400 if order_id is invalid; verify TRADING_ENABLED and order parameters; inspect order_remark and strategy_id.
- Too many concurrent requests:
  - Router returns HTTP 429; reduce request rate or increase MAX_CONCURRENT_REQUESTS cautiously.
- Operation timeout:
  - Router returns HTTP 504; adjust QMT_OPERATION_TIMEOUT or investigate slow QMT responses.
- WebSocket disconnections:
  - Service emits ERROR events and triggers reconnection; ensure client handles reconnection and resubscribes as needed.

**Section sources**
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [qmt_handler.py:605-755](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L755)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

## Conclusion
The trading operations layer provides a robust abstraction over xtquant/QMT with clear separation of concerns:
- API Router enforces safety, concurrency, and timeouts.
- Service Layer encapsulates QMT interactions and maintains connection state.
- Models standardize payloads and enums.
- SDK offers a convenient async interface for clients.
Price type handling, validation, and error propagation are well-defined, enabling reliable limit and market orders, cancellations, positions, and assets queries. Thread safety and reconnection mechanisms ensure resilience under network disruptions.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Example Usage Patterns
- Limit order:
  - Set price > 0 and direction.BUY/SELL; submit_order() uses FIX_PRICE.
- Market order:
  - Set price = 0; submit_order() uses MARKET_PEER_PRICE_FIRST.
- Batch operations:
  - Use asyncio.gather to call multiple endpoints concurrently for efficiency.
- Error handling:
  - Wrap SDK calls in try/except; handle RuntimeError for non-200 responses; log and retry with backoff if appropriate.

**Section sources**
- [client_usage.py:142-191](file://examples/client_usage.py#L142-L191)
- [client_usage.py:273-300](file://examples/client_usage.py#L273-L300)
- [sdk.py:169-183](file://src/qmt_bridge/sdk.py#L169-L183)