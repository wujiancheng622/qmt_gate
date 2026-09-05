# Trade Queries

<cite>
**Referenced Files in This Document**
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [client_usage.py](file://examples/client_usage.py)
- [reference.md](file://docs/api/reference.md)
- [sdk_guide.md](file://docs/guides/sdk_guide.md)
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
This document explains the trade query functionality exposed by the QMT Gate SDK and its underlying bridge service. It focuses on retrieving trade history and execution reports via the get_trades() method, interpreting trade response fields (fill prices, volumes, timestamps, order linkage), and integrating trade data into portfolio systems. It also covers error handling, data consistency considerations, and practical guidance for pagination strategies, filtering options, efficient retrieval patterns, reconciliation, audit trails, and compliance reporting.

## Project Structure
The trade query path spans four layers:
- SDK client layer exposes a simple Python API to callers.
- HTTP router maps REST endpoints to service calls with concurrency and timeout protection.
- Service layer wraps the underlying QMT/xtquant trading interface and normalizes responses.
- Configuration centralizes timeouts, retries, and operational settings.

```mermaid
graph TB
Client["QMTClient.get_trades()"] --> Router["GET /trades"]
Router --> Service["query_trades()"]
Service --> QMT["XtQuantTrader.query_stock_trades()"]
QMT -- "trade records" --> Service
Service -- "normalized list" --> Router
Router -- "JSON { trades: [...] }" --> Client
```

**Diagram sources**
- [sdk.py:194-200](file://src/qmt_bridge/sdk.py#L194-L200)
- [api.py:260-265](file://src/qmt_bridge/app/routers/api.py#L260-L265)
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)

**Section sources**
- [sdk.py:194-200](file://src/qmt_bridge/sdk.py#L194-L200)
- [api.py:260-265](file://src/qmt_bridge/app/routers/api.py#L260-L265)
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)

## Core Components
- QMTClient.get_trades(): Async method that calls GET /trades and returns the raw JSON payload.
- Router GET /trades: Validates request, applies concurrency limits and timeouts, delegates to service.
- QMTService.query_trades(): Calls the underlying QMT trade query and returns a normalized list of trade records.
- Models and enums: Provide shared contracts for orders and events; trade responses are returned as dictionaries aligned with QMT fields.

Key responsibilities:
- SDK: URL construction, retry logic, and exception mapping for non-200 responses.
- Router: Concurrency control, timeout enforcement, and consistent error mapping.
- Service: Connection checks, data normalization, and safe access to QMT objects.

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:194-200](file://src/qmt_bridge/sdk.py#L194-L200)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [api.py:260-265](file://src/qmt_bridge/app/routers/api.py#L260-L265)
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)

## Architecture Overview
End-to-end flow for trade queries:

```mermaid
sequenceDiagram
participant App as "Caller"
participant SDK as "QMTClient"
participant HTTP as "FastAPI Router"
participant SVC as "QMTService"
participant QMT as "XtQuantTrader"
App->>SDK : get_trades()
SDK->>HTTP : GET /trades
HTTP->>HTTP : concurrency limit + timeout
HTTP->>SVC : query_trades()
SVC->>QMT : query_stock_trades(account)
QMT-->>SVC : trade records
SVC-->>HTTP : normalized list
HTTP-->>SDK : { trades : [...] }
SDK-->>App : Dict payload
```

**Diagram sources**
- [sdk.py:194-200](file://src/qmt_bridge/sdk.py#L194-L200)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [api.py:260-265](file://src/qmt_bridge/app/routers/api.py#L260-L265)
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)

## Detailed Component Analysis

### Trade Query Flow
- SDK method get_trades() performs an HTTP GET to /trades with built-in retry for server errors and timeouts.
- The router enforces a global semaphore to protect the backend and wraps calls with operation and API timeouts.
- The service validates connection state, calls the QMT trade query, and returns a list of trade records mapped to stable field names.

```mermaid
flowchart TD
Start(["get_trades()"]) --> Call["HTTP GET /trades"]
Call --> Retry{"Server error?"}
Retry --> |Yes| Backoff["Retry with backoff"]
Backoff --> Call
Retry --> |No| Parse["Parse JSON payload"]
Parse --> Return["Return { trades: [...] }"]
```

**Diagram sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:194-200](file://src/qmt_bridge/sdk.py#L194-L200)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:194-200](file://src/qmt_bridge/sdk.py#L194-L200)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)

### Trade Data Model and Fields
The current implementation returns trade records as dictionaries with the following fields:
- order_id: string identifier linking the trade to its originating order
- stock_code: instrument code
- traded_price: fill price
- traded_volume: quantity filled
- traded_time: timestamp of the fill
- traded_amount: monetary value of the fill
- strategy_name: strategy tag associated with the order
- order_remark: custom remark attached to the order
- direction: buy/sell direction
- offset_flag: position adjustment flag

These fields originate from the underlying QMT trade object and are normalized in the service layer before being sent over HTTP.

Interpretation guidance:
- Fill price and volume: Use traded_price and traded_volume to compute realized PnL per leg.
- Timestamps: traded_time indicates when the exchange accepted the fill; pair with order timestamps for latency analysis.
- Commission details: Not included in the trade record; calculate externally using broker fee schedules or obtain from separate statements if available.
- Order linkage: order_id enables joining trades with orders to reconstruct full lifecycle.

**Section sources**
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)

### Real-time Trade Reports via WebSocket
In addition to historical queries, real-time trade reports are pushed through WebSocket events:
- Event type TRADE_REPORT includes order_id, stock_code, traded_price, traded_volume, and traded_time.
- These events complement batch queries and enable low-latency updates for monitoring and risk systems.

```mermaid
sequenceDiagram
participant QMT as "XtQuantTrader"
participant SVC as "QMTService"
participant WS as "WebSocket Endpoint"
participant Client as "Client"
QMT->>SVC : on_stock_trade(trade)
SVC->>SVC : build event + dedup keys
SVC->>WS : push event to queue
WS-->>Client : {"type" : "TRADE_REPORT","data" : {...}}
```

**Diagram sources**
- [qmt_handler.py:514-534](file://src/qmt_bridge/app/services/qmt_handler.py#L514-L534)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)

**Section sources**
- [qmt_handler.py:514-534](file://src/qmt_bridge/app/services/qmt_handler.py#L514-L534)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)

### Error Handling and Consistency
- SDK-level retry: Automatic retry on 5xx and network errors with linear backoff; 4xx errors are not retried.
- Router-level protections: Global concurrency limit prevents overload; operation and API timeouts return 504; connection/unavailable states return 503; other runtime errors map to 500.
- Service-level validation: Ensures QMT is connected and trade query results are available; raises clear errors otherwise.
- Data consistency: For large histories, rely on time-bounded queries and idempotent processing; use order_id and traded_time to deduplicate across polling cycles.

Operational notes:
- Configure timeouts and retries via environment variables for robustness under load.
- Monitor 429 responses indicating rate limiting; implement client-side backoff.

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:194-200](file://src/qmt_bridge/sdk.py#L194-L200)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [config.py:107-154](file://src/qmt_bridge/app/core/config.py#L107-L154)

### Pagination Strategies for Large Trade Histories
Current behavior:
- The endpoint returns all trades for the account without explicit pagination parameters.

Recommended strategies:
- Time-windowed polling: Periodically query recent windows (e.g., last hour/day) and merge with local store using order_id and traded_time to avoid duplicates.
- Offset-based pagination (future enhancement): Add start/end indices or cursor tokens to support server-side paging.
- Change-only sync: Maintain a watermark (latest traded_time or order_id) and only fetch newer records.

Implementation tips:
- Combine with WebSocket TRADE_REPORT events to minimize gaps between polls.
- Batch merges and index by order_id for O(1) deduplication.

[No sources needed since this section provides general guidance]

### Filtering Options and Efficient Retrieval Patterns
Current behavior:
- No filter parameters are exposed on GET /trades.

Recommended approaches:
- Client-side filtering: Filter by stock_code, date range, direction, or strategy_name after retrieval.
- Server-side filters (future enhancement): Add query params such as stock_code, start_time, end_time, cancelable_only-like flags for trades.
- Efficient patterns:
  - Use time-bounded queries to reduce payload size.
  - Cache recent trades locally and apply incremental updates.
  - Use WebSocket events for real-time deltas and reconcile with periodic full snapshots.

[No sources needed since this section provides general guidance]

### Integration with Portfolio Management Systems
Common workflows:
- Reconciliation: Join trades with orders via order_id; match fills against expected quantities and prices; flag discrepancies.
- Position updates: Apply traded_volume and direction to update holdings; track cost basis using open_price from positions and realized gains from trades.
- Risk metrics: Compute exposure, turnover, slippage, and fill quality using traded_price vs reference prices.

Data integration steps:
- Ingest both WebSocket events and polled trade snapshots.
- Deduplicate using order_id + traded_time.
- Persist normalized records with timestamps for auditability.

[No sources needed since this section provides general guidance]

### Performance Metrics Calculation
Useful metrics derived from trade data:
- Fill quality: Difference between executed price and decision price (slippage).
- Turnover: Sum of traded_volume weighted by price.
- Latency: Gap between order submission time and first fill traded_time.
- Hit ratio: Ratio of filled orders to submitted orders within a window.

Calculation approach:
- Align trades with orders by order_id.
- Use market data (K-line/Tick) around order times to derive reference prices.
- Aggregate metrics by strategy, symbol, and time bucket.

[No sources needed since this section provides general guidance]

### Trade Reconciliation, Audit Trails, and Compliance Reporting
Reconciliation:
- Match each trade to its originating order; verify quantities, prices, and timestamps.
- Cross-check with broker statements and internal ledgers.

Audit trail:
- Store immutable logs of requests, responses, and events with trace identifiers.
- Preserve original payloads for dispute resolution.

Compliance reporting:
- Export trade records with required fields for regulatory submissions.
- Ensure data integrity via checksums and versioning.

[No sources needed since this section provides general guidance]

## Dependency Analysis
Trade query dependencies across layers:

```mermaid
graph LR
SDK["sdk.py<br/>QMTClient.get_trades()"] --> API["api.py<br/>GET /trades"]
API --> SVC["qmt_handler.py<br/>query_trades()"]
SVC --> QMT["XtQuantTrader.query_stock_trades()"]
API --> CFG["config.py<br/>timeouts & limits"]
```

**Diagram sources**
- [sdk.py:194-200](file://src/qmt_bridge/sdk.py#L194-L200)
- [api.py:260-265](file://src/qmt_bridge/app/routers/api.py#L260-L265)
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)
- [config.py:107-154](file://src/qmt_bridge/app/core/config.py#L107-L154)

**Section sources**
- [sdk.py:194-200](file://src/qmt_bridge/sdk.py#L194-L200)
- [api.py:260-265](file://src/qmt_bridge/app/routers/api.py#L260-L265)
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)
- [config.py:107-154](file://src/qmt_bridge/app/core/config.py#L107-L154)

## Performance Considerations
- Concurrency control: The router uses a semaphore to cap concurrent requests, protecting the QMT backend.
- Timeouts: Operation and API timeouts prevent long-running calls from blocking resources.
- Network retries: SDK retries transient failures with exponential backoff to improve resilience.
- Payload size: For large histories, prefer time-windowed queries and client-side filtering to reduce bandwidth and processing overhead.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- 503 Service Unavailable: Indicates QMT not connected or query unavailable; check connection status and restart service if necessary.
- 504 Gateway Timeout: Operation exceeded configured timeout; increase QMT_OPERATION_TIMEOUT or API_REQUEST_TIMEOUT.
- 429 Too Many Requests: Exceeded concurrency limit; reduce request rate or adjust MAX_CONCURRENT_REQUESTS.
- Empty trades list: Expected during non-trading hours or for accounts with no activity; verify time windows and account context.

Diagnostics:
- Inspect SDK retry logs and router logs for error details.
- Validate environment configuration for timeouts and account settings.

**Section sources**
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [config.py:107-154](file://src/qmt_bridge/app/core/config.py#L107-L154)

## Conclusion
The QMT Gate SDK provides a straightforward get_trades() method backed by a robust bridge service that normalizes QMT trade data and exposes it via a protected HTTP endpoint. While the current implementation returns all trades without pagination or filters, clients can implement efficient retrieval patterns using time-windowed polling, WebSocket events, and client-side filtering. Proper error handling, timeouts, and retries ensure reliability. For production-grade operations, adopt reconciliation, audit logging, and compliance reporting practices to maintain data integrity and meet regulatory requirements.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### API Reference Summary for Trades
- Endpoint: GET /trades
- SDK method: client.get_trades()
- Response: { trades: [...] } where each item contains order_id, stock_code, traded_price, traded_volume, traded_time, traded_amount, strategy_name, order_remark, direction, offset_flag

**Section sources**
- [reference.md:56-59](file://docs/api/reference.md#L56-L59)
- [qmt_handler.py:335-357](file://src/qmt_bridge/app/services/qmt_handler.py#L335-L357)

### Example Usage
- Demonstrates basic querying and event listening; trade queries can be integrated alongside asset and position checks.

**Section sources**
- [client_usage.py:102-107](file://examples/client_usage.py#L102-L107)
- [sdk_guide.md:102-107](file://docs/guides/sdk_guide.md#L102-L107)

### Integration Tests
- Verifies /trades endpoint returns a list under trades key.

**Section sources**
- [verify_suite.py:212-221](file://tests/integration/verify_suite.py#L212-L221)