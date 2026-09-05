# Trade History

<cite>
**Referenced Files in This Document**
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [reference.md](file://docs/api/reference.md)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [verify_suite.py](file://tests/integration/verify_suite.py)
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
This document provides detailed API documentation for the trade history retrieval endpoint GET /api/v1/trades. It explains how completed trades are returned, the relationship between orders and trades in the trading lifecycle, response field definitions, pagination and filtering options, integration patterns with order management APIs, practical analysis workflows (performance reporting and reconciliation), and error handling including connection status requirements.

## Project Structure
The trade history feature spans three layers:
- API Router: exposes HTTP endpoints and enforces timeouts and concurrency limits
- Service Layer: interacts with QMT to query executed trades and maps them to JSON-friendly structures
- SDK: client-side convenience methods to call the REST endpoints

```mermaid
graph TB
Client["Client App"] --> Router["FastAPI Router<br/>GET /trades"]
Router --> Handler["QMTService<br/>query_trades()"]
Handler --> QMT["xtquant trader<br/>query_stock_trades(account)"]
Handler --> Queue["Event Queue<br/>(for WebSocket)"]
Router --> Response["JSON { trades: [...] }"]
```

**Diagram sources**
- [api.py:260-265](file://src/qmt_bridge/app/routers/api.py#L260-L265)
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)

**Section sources**
- [api.py:1-101](file://src/qmt_bridge/app/routers/api.py#L1-L101)
- [qmt_handler.py:1-13](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L13)

## Core Components
- Endpoint: GET /api/v1/trades returns a JSON object with a trades array containing completed trade records.
- Service method: qmt_service.query_trades() queries executed trades from QMT and converts them into a list of dictionaries suitable for JSON serialization.
- SDK method: client.get_trades() wraps the HTTP call and returns the raw data dictionary.

Key responsibilities:
- Router layer: request validation, concurrency control, timeout wrapping, and consistent error mapping.
- Service layer: connection checks, querying QMT, transforming results, and ensuring safe serialization.
- SDK layer: retry logic, URL construction, and typed helpers.

**Section sources**
- [api.py:260-265](file://src/qmt_bridge/app/routers/api.py#L260-L265)
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)
- [sdk.py:194-200](file://src/qmt_bridge/sdk.py#L194-L200)

## Architecture Overview
The GET /api/v1/trades flow:
1. Client sends GET /api/v1/trades.
2. FastAPI router invokes _call_api(qmt_service.query_trades).
3. qmt_service checks connection and calls xtquant trader to fetch today’s executed trades.
4. Results are transformed into a list of trade records and returned as {"trades": [...]}.
5. Errors are mapped to appropriate HTTP status codes (e.g., 503 if unavailable, 504 on timeout).

```mermaid
sequenceDiagram
participant C as "Client"
participant R as "Router (/trades)"
participant S as "QMTService"
participant X as "xtquant trader"
C->>R : GET /api/v1/trades
R->>S : query_trades()
S->>S : check connected
S->>X : query_stock_trades(account)
X-->>S : trades list or None
S-->>R : [{"order_id","stock_code",...}, ...]
R-->>C : 200 OK { "trades" : [...] }
```

**Diagram sources**
- [api.py:260-265](file://src/qmt_bridge/app/routers/api.py#L260-L265)
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)

## Detailed Component Analysis

### Endpoint: GET /api/v1/trades
- Path: /api/v1/trades
- Method: GET
- Purpose: Retrieve completed trades for the configured account.
- Request parameters: None.
- Response structure:
  - trades: array of trade records
    - order_id: string (original order identifier)
    - stock_code: string (security code)
    - traded_price: number (execution price)
    - traded_volume: integer (executed quantity)
    - traded_time: string (timestamp of execution)
    - traded_amount: number (total value of executed portion)
    - strategy_name: string (strategy that placed the order)
    - order_remark: string (custom remark attached to the order)
    - direction: integer (23=Buy, 24=Sell)
    - offset_flag: integer (position opening/closing flag)
- Notes:
  - No built-in pagination or filtering parameters are exposed by this endpoint.
  - The service returns all executed trades for the current day via QMT; clients should filter locally if needed.

**Section sources**
- [api.py:260-265](file://src/qmt_bridge/app/routers/api.py#L260-L265)
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)
- [reference.md:56-58](file://docs/api/reference.md#L56-L58)

### Relationship Between Orders and Trades
- Order lifecycle: An order is submitted and progresses through states such as SUBMITTED, PARTIALLY_FILLED, FILLED, CANCELLED, REJECTED.
- Trade generation: Each time an order is filled (fully or partially), one or more trade records are created reflecting the executed volume, price, and amount at specific times.
- Linkage: A trade record contains order_id to associate it with the originating order. Clients can join trades to orders using order_id to reconstruct execution details against original intent.

Practical implications:
- Use GET /api/v1/orders to retrieve order state and metadata.
- Use GET /api/v1/trades to retrieve execution details.
- Join by order_id to analyze fill rates, slippage, and latency.

**Section sources**
- [models.py:17-29](file://src/qmt_bridge/app/schemas/models.py#L17-L29)
- [qmt_handler.py:309-333](file://src/qmt_bridge/app/services/qmt_handler.py#L309-L333)
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)

### Data Format and Field Definitions
Trade record fields (as returned by the service):
- order_id: string — links the trade to its parent order
- stock_code: string — security identifier
- traded_price: number — execution price
- traded_volume: integer — number of shares/contracts executed
- traded_time: string — timestamp of execution
- traded_amount: number — monetary value of the executed portion
- strategy_name: string — strategy that originated the order
- order_remark: string — user-defined remark for traceability
- direction: integer — 23 for Buy, 24 for Sell
- offset_flag: integer — indicates position opening or closing behavior

These fields are derived from QMT trade objects and converted to JSON-compatible types by the service layer.

**Section sources**
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)

### Pagination and Filtering Options
- Current implementation: No query parameters for pagination or filtering are supported on GET /api/v1/trades.
- Recommended client-side approach:
  - Fetch all trades and apply local filters (by date range, stock_code, strategy_name, direction).
  - Implement client-side pagination if datasets are large.
  - Combine with GET /api/v1/orders to narrow down by order_id or order_status before fetching trades.

**Section sources**
- [api.py:260-265](file://src/qmt_bridge/app/routers/api.py#L260-L265)
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)

### Integration Patterns with Order Management APIs
Common workflow:
1. Submit orders via POST /api/v1/orders and track order_id.
2. Poll or listen to events (WebSocket) for ORDER_UPDATE and TRADE_REPORT to detect state changes and executions.
3. Query orders via GET /api/v1/orders to get latest order statuses and metadata.
4. Query trades via GET /api/v1/trades to obtain execution details.
5. Join orders and trades by order_id to compute metrics like fill rate, average execution price, and slippage.

SDK usage:
- Use client.submit_order(), client.get_orders(), and client.get_trades() to orchestrate these flows programmatically.

**Section sources**
- [reference.md:16-58](file://docs/api/reference.md#L16-L58)
- [sdk.py:169-200](file://src/qmt_bridge/sdk.py#L169-L200)

### Practical Examples

#### Trade History Analysis
- Compute daily PnL per strategy by grouping trades by strategy_name and summing traded_amount.
- Analyze fill quality by comparing order price vs traded_price to estimate slippage.
- Identify top traded securities by aggregating traded_volume across stock_code.

Implementation tip:
- Fetch trades via client.get_trades() and perform aggregation in your application layer.

**Section sources**
- [sdk.py:194-200](file://src/qmt_bridge/sdk.py#L194-L200)
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)

#### Performance Reporting
- Build end-of-day reports summarizing:
  - Total traded_volume and traded_amount per stock_code
  - Average traded_price per strategy_name
  - Number of trades per direction (BUY/SELL)
- Use order metadata (from GET /api/v1/orders) to enrich reports with strategy context.

**Section sources**
- [reference.md:51-58](file://docs/api/reference.md#L51-L58)
- [qmt_handler.py:309-357](file://src/qmt_bridge/app/services/qmt_handler.py#L309-L357)

#### Reconciliation Workflows
- Reconcile internal order logs with broker trades:
  - Match by order_id and traded_time to ensure completeness.
  - Flag discrepancies where order status differs from trade records.
- Use WebSocket events (ORDER_UPDATE, TRADE_REPORT) for near-real-time reconciliation and alerting.

**Section sources**
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [reference.md:216-222](file://docs/api/reference.md#L216-L222)

## Dependency Analysis
The trade history endpoint depends on:
- Router layer for request handling and error mapping
- Service layer for connection checks and QMT interaction
- Configuration for timeouts and concurrency limits
- SDK for client-side invocation

```mermaid
graph LR
Router["/trades (router)"] --> Service["query_trades (service)"]
Service --> Config["settings (timeouts, etc.)"]
Service --> QMT["xtquant trader"]
SDK["client.get_trades()"] --> Router
```

**Diagram sources**
- [api.py:260-265](file://src/qmt_bridge/app/routers/api.py#L260-L265)
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)
- [config.py:107-113](file://src/qmt_bridge/app/core/config.py#L107-L113)
- [sdk.py:194-200](file://src/qmt_bridge/sdk.py#L194-L200)

**Section sources**
- [api.py:55-101](file://src/qmt_bridge/app/routers/api.py#L55-L101)
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)
- [config.py:107-113](file://src/qmt_bridge/app/core/config.py#L107-L113)
- [sdk.py:194-200](file://src/qmt_bridge/sdk.py#L194-L200)

## Performance Considerations
- Concurrency limit: Requests are limited by a semaphore to protect the underlying QMT terminal. Excess requests may receive 429 Too Many Requests.
- Timeouts:
  - Single QMT operation timeout protects long-running calls.
  - Overall API request timeout wraps the entire handler.
- Data size: Since there is no server-side pagination, large trade sets may increase payload size. Apply client-side filtering and pagination.

Operational tips:
- Tune MAX_CONCURRENT_REQUESTS and timeouts via configuration if necessary.
- Pre-filter on the client side using known order_ids or stock_codes when possible.

**Section sources**
- [api.py:31-52](file://src/qmt_bridge/app/routers/api.py#L31-L52)
- [api.py:55-101](file://src/qmt_bridge/app/routers/api.py#L55-L101)
- [config.py:107-113](file://src/qmt_bridge/app/core/config.py#L107-L113)

## Troubleshooting Guide
Common issues and resolutions:
- Connection unavailable: If QMT is not connected, the service raises a runtime error which is mapped to HTTP 503 with a descriptive message. Ensure the service has started and connected successfully.
- Timeout errors: Both single operation and overall API request timeouts return HTTP 504. Increase timeouts via configuration if needed.
- Empty trades: If no trades exist for the day, the response will be {"trades": []}. Verify trading activity and account settings.
- Rate limiting: Excessive concurrent requests result in HTTP 429. Implement backoff and reduce concurrency.

Connection status requirements:
- The service must be connected to QMT before querying trades. On disconnect, the service attempts automatic reconnection and notifies via WebSocket. Until reconnected, trade queries will fail with 503.

Error handling summary:
- 400 Bad Request: Parameter or business validation failure
- 403 Forbidden: Trading disabled via configuration
- 404 Not Found: Resource not found (e.g., cancel order)
- 422 Unprocessable Entity: Schema validation failure
- 429 Too Many Requests: Concurrency limit exceeded
- 500 Internal Server Error: Unexpected server error
- 503 Service Unavailable: QMT not connected or unavailable
- 504 Gateway Timeout: Operation or request timeout

**Section sources**
- [api.py:75-101](file://src/qmt_bridge/app/routers/api.py#L75-L101)
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)
- [reference.md:225-240](file://docs/api/reference.md#L225-L240)

## Conclusion
The GET /api/v1/trades endpoint provides a straightforward way to retrieve completed trades for the configured account. While it does not support server-side pagination or filtering, clients can implement robust analysis, performance reporting, and reconciliation workflows by combining order and trade data and applying client-side processing. Proper error handling and awareness of connection status ensure reliable operations in production environments.

## Appendices

### Example Workflow: End-to-End Trade Retrieval
```mermaid
flowchart TD
Start(["Start"]) --> Connect["Ensure QMT connected"]
Connect --> FetchOrders["GET /api/v1/orders"]
FetchOrders --> FetchTrades["GET /api/v1/trades"]
FetchTrades --> JoinData["Join orders and trades by order_id"]
JoinData --> Analyze["Compute metrics (PnL, slippage, fill rate)"]
Analyze --> Report["Generate report/alerts"]
Report --> End(["End"])
```

[No sources needed since this diagram shows conceptual workflow, not actual code structure]