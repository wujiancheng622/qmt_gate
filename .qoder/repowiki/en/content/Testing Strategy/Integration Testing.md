# Integration Testing

<cite>
**Referenced Files in This Document**
- [verify_suite.py](file://tests/integration/verify_suite.py)
- [conftest.py](file://tests/conftest.py)
- [test_production_contract.py](file://tests/test_production_contract.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [main.py](file://src/qmt_bridge/main.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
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
This document provides detailed integration testing guidance for the QMT Gate project. It explains how to structure and execute end-to-end tests that verify API endpoints, WebSocket event flows, trading operations (order submission, cancellation, status updates), market data retrieval, batch operations, and error handling. It also covers environment setup, test data management, and simulating QMT terminal behavior to create realistic integration scenarios.

The suite includes:
- A Python unittest-based integration suite that calls the running FastAPI service over HTTP and validates responses.
- A pytest-based production-contract test suite that verifies routing, error mapping, SDK contracts, and service behavior without connecting to a live QMT terminal.

## Project Structure
The testing surface is organized under tests with two primary layers:
- Integration tests against a running service instance.
- Production-contract tests that validate internal contracts and routing behavior using mocks and minimal dependencies.

```mermaid
graph TB
subgraph "Tests"
A["integration/verify_suite.py"]
B["test_production_contract.py"]
C["conftest.py"]
end
subgraph "Service"
D["main.py"]
E["app/routers/api.py"]
F["app/services/qmt_handler.py"]
G["app/schemas/models.py"]
H["app/core/config.py"]
I["sdk.py"]
end
A --> E
A --> F
B --> E
B --> F
B --> G
B --> I
C --> H
D --> E
D --> F
```

**Diagram sources**
- [verify_suite.py:1-338](file://tests/integration/verify_suite.py#L1-L338)
- [test_production_contract.py:1-206](file://tests/test_production_contract.py#L1-L206)
- [conftest.py:1-14](file://tests/conftest.py#L1-L14)
- [main.py:1-121](file://src/qmt_bridge/main.py#L1-L121)
- [api.py:1-377](file://src/qmt_bridge/app/routers/api.py#L1-L377)
- [qmt_handler.py:1-759](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L759)
- [models.py:1-92](file://src/qmt_bridge/app/schemas/models.py#L1-L92)
- [config.py:1-180](file://src/qmt_bridge/app/core/config.py#L1-L180)
- [sdk.py:1-476](file://src/qmt_bridge/sdk.py#L1-L476)

**Section sources**
- [README.md:1-78](file://README.md#L1-L78)

## Core Components
- Integration test suite:
  - Verifies REST endpoints for assets, positions, tick, K-line, sectors, instruments, financials, dividends, orders, trades, and whole quote subscription.
  - Includes an optional live order submission/cancellation flow guarded by an environment flag to prevent accidental real trading.
- Production-contract tests:
  - Validate order price type mapping, disconnected state handling, calendar parameter validation, SDK request/response contracts, and retry behavior for non-order POST endpoints.
- Service runtime:
  - FastAPI app with lifespan-managed QMT connection, middleware for tracing/timing, health endpoint, and route-level concurrency limits and timeouts.
- Service layer:
  - QMT adapter wrapping xtquant calls, converting complex data structures to JSON-friendly formats, and managing callbacks into a queue consumed by WebSocket.
- SDK:
  - Async client with retry logic, helper methods for common operations, and WebSocket event listener.

**Section sources**
- [verify_suite.py:18-338](file://tests/integration/verify_suite.py#L18-L338)
- [test_production_contract.py:21-206](file://tests/test_production_contract.py#L21-L206)
- [main.py:30-103](file://src/qmt_bridge/main.py#L30-L103)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [qmt_handler.py:35-127](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L127)
- [sdk.py:62-137](file://src/qmt_bridge/sdk.py#L62-L137)

## Architecture Overview
End-to-end integration tests exercise the full stack:
- Test clients call FastAPI endpoints under /api/v1.
- Routes enforce concurrency limits, timeouts, and map errors to appropriate HTTP statuses.
- Service layer interacts with xtquant/QMT and returns structured results or raises exceptions.
- WebSocket endpoint streams events from QMT callbacks through a thread-safe queue.

```mermaid
sequenceDiagram
participant T as "Test Client"
participant S as "FastAPI App"
participant R as "Routes (/api/v1)"
participant L as "QMT Service Layer"
participant X as "xtquant/QMT"
T->>S : HTTP GET /assets
S->>R : Route handler
R->>R : Concurrency limit + timeout wrapper
R->>L : get_assets()
L->>X : query_stock_asset()
X-->>L : Asset object
L-->>R : Asset object
R-->>T : JSON {cash, market_value, total_asset}
```

**Diagram sources**
- [api.py:120-134](file://src/qmt_bridge/app/routers/api.py#L120-L134)
- [qmt_handler.py:129-140](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L140)
- [main.py:62-67](file://src/qmt_bridge/main.py#L62-L67)

## Detailed Component Analysis

### Integration Test Suite: verify_suite.py
Purpose:
- Execute end-to-end checks against a running service instance.
- Validate response schemas and business fields for assets, positions, tick, K-line, sectors, instruments, financials, dividends, orders, trades, and whole quote subscription.
- Provide an opt-in live order flow protected by an environment variable to avoid unintended real trading.

Key execution patterns:
- Base URL and headers are centralized; tests use requests to call endpoints under /api/v1.
- Each test measures duration and logs results with pass/fail details.
- Optional live order submission uses a very low limit price to avoid execution, then cancels the order via DELETE.

Coverage highlights:
- Account assets and positions retrieval.
- Market data: single stock tick and K-line (1m, 1d).
- Sector lists, sector stocks, instrument info.
- Financial data and dividend factors.
- Whole quote subscription endpoint.
- Order submission and cancellation (conditional on environment flag).

Environment gating:
- Live order tests require setting an environment variable to enable real order submission and cancellation.

```mermaid
flowchart TD
Start(["Start Test Suite"]) --> CheckServer["Check server reachability"]
CheckServer --> Assets["GET /assets"]
Assets --> Positions["GET /positions"]
Positions --> Tick["GET /tick?stock_code=..."]
Tick --> Kline1m["GET /market_data?period=1m"]
Kline1m --> Kline1d["GET /market_data?period=1d"]
Kline1d --> Sectors["GET /sectors"]
Sectors --> Trades["GET /trades"]
Trades --> SectorStocks["GET /sector_stocks"]
SectorStocks --> Instrument["GET /instrument"]
Instrument --> Financial["GET /financial"]
Financial --> Dividends["GET /dividends"]
Dividends --> Subscribe["POST /subscribe/whole_quote"]
Subscribe --> End(["End"])
```

**Diagram sources**
- [verify_suite.py:38-334](file://tests/integration/verify_suite.py#L38-L334)

**Section sources**
- [verify_suite.py:18-338](file://tests/integration/verify_suite.py#L18-L338)

### Production-Contract Tests: test_production_contract.py
Purpose:
- Validate internal contracts and routing behavior without requiring a live QMT connection.
- Ensure correct mapping of order price types, error handling for disconnected states, calendar parameter validation, SDK request/response contracts, and retry behavior.

Key validations:
- Order submission uses documented price type mapping based on price value.
- Disconnected service raises RuntimeError which routes to HTTP 503.
- Calendar endpoint rejects invalid parameters with HTTP 422.
- SDK calendar and order remark contract assertions.
- Non-order POST endpoints do not retry on server errors beyond configured attempts.
- Trading calendar passes through underlying xtdata calls.

```mermaid
sequenceDiagram
participant P as "pytest"
participant R as "Route /orders"
participant S as "QMTService"
participant T as "FakeTrader"
P->>R : POST /orders (OrderRequest)
R->>S : submit_order(OrderRequest)
S->>T : order_stock(..., price_type, ...)
T-->>S : order_id
S-->>R : order_id
R-->>P : 200 {order_id}
```

**Diagram sources**
- [test_production_contract.py:38-58](file://tests/test_production_contract.py#L38-L58)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)

**Section sources**
- [test_production_contract.py:1-206](file://tests/test_production_contract.py#L1-L206)

### API Endpoints and Error Handling
Endpoints exercised by integration tests:
- GET /assets: Returns cash, market_value, total_asset.
- GET /positions: Returns list of positions.
- GET /tick: Returns latest tick for a stock code.
- GET /market_data: Returns bars for specified period and count.
- GET /sectors: Returns sector list.
- GET /sector_stocks: Returns stocks in a sector.
- GET /instrument: Returns instrument detail.
- GET /financial: Returns financial tables.
- GET /dividends: Returns dividend factors.
- POST /subscribe/whole_quote: Subscribes to whole quote markets.
- POST /orders: Submits an order (guarded by TRADING_ENABLED).
- DELETE /orders/{order_id}: Cancels an order.
- GET /orders: Queries orders.
- GET /trades: Queries trades.

Error handling patterns:
- Concurrency limit returns 429 when too many concurrent requests.
- QMT operation timeout returns 504.
- Disconnected or unavailable QMT returns 503.
- Invalid parameters return 422.
- Order submission failures return 400.
- Canceling non-existent orders returns 404.

```mermaid
flowchart TD
Req["Incoming Request"] --> Limit{"Concurrency limit?"}
Limit --> |No| Timeout{"Operation timeout?"}
Limit --> |Yes| TooMany["429 Too Many Requests"]
Timeout --> |Yes| OpTimeout["504 Operation Timeout"]
Timeout --> |No| CallSvc["Call QMT Service"]
CallSvc --> Conn{"Connected?"}
Conn --> |No| NotConn["503 Not Connected"]
Conn --> |Yes| Exec["Execute QMT Call"]
Exec --> Result{"Success?"}
Result --> |No| Err["500 Internal Server Error"]
Result --> |Yes| Resp["Return JSON Response"]
```

**Diagram sources**
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)

**Section sources**
- [api.py:105-377](file://src/qmt_bridge/app/routers/api.py#L105-L377)

### WebSocket Connection Handling and Real-Time Events
WebSocket endpoint:
- Accepts connections at /api/v1/ws/events.
- Polls a thread-safe queue populated by QMT callbacks (order updates, trade reports, asset updates, errors).
- Sends JSON events to connected clients; disconnects are handled gracefully.

Integration considerations:
- Verify that after submitting an order, subsequent ORDER_UPDATE or TRADE_REPORT events appear on the WebSocket stream.
- For reconnection scenarios, ensure ERROR/INFO events indicate disconnection and recovery.

```mermaid
sequenceDiagram
participant WS as "Client WebSocket"
participant R as "WebSocket Route"
participant Q as "QMT Service Queue"
participant CB as "QMT Callbacks"
WS->>R : Connect /ws/events
R->>Q : get_nowait()
loop Event Loop
Q-->>R : Event (ORDER_UPDATE/TRADE_REPORT/ERROR/INFO)
R-->>WS : send_json(event)
end
CB->>Q : put(event)
```

**Diagram sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)

**Section sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)

### Trading Operations: Order Submission, Cancellation, Status Updates
Order submission:
- Requires TRADING_ENABLED to be true; otherwise, route returns 403.
- Validates OrderRequest schema and maps price to price type.
- Returns order_id on success.

Cancellation:
- DELETE /orders/{order_id} returns cancellation result or 404 if not found.

Status updates:
- ORDER_UPDATE events pushed via WebSocket include order_id, status, stock_code, volume, strategy_name, order_remark.
- Query endpoints can poll current order/trade state.

```mermaid
sequenceDiagram
participant T as "Test"
participant R as "POST /orders"
participant S as "QMTService"
participant W as "WebSocket"
T->>R : Submit order (limit price low)
R->>S : submit_order()
S-->>R : order_id
R-->>T : 200 {order_id}
Note over S,W : QMT callback pushes ORDER_UPDATE
W-->>T : EVENT {type : ORDER_UPDATE, data : {...}}
T->>R : DELETE /orders/{order_id}
R-->>T : 200 {status : cancelled}
```

**Diagram sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [api.py:242-249](file://src/qmt_bridge/app/routers/api.py#L242-L249)
- [qmt_handler.py:489-512](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L512)

**Section sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [api.py:242-249](file://src/qmt_bridge/app/routers/api.py#L242-L249)
- [qmt_handler.py:489-512](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L512)

### Market Data Integration Testing
Endpoints:
- GET /tick: Latest tick for a stock code.
- GET /market_data: Bars for a stock code with period and count.
- POST /market_data/batch: Batch market data across multiple stocks and fields.
- POST /data/download: Trigger explicit history download.

Validation strategies:
- Assert presence of expected fields (e.g., time, open, high, low, close, volume).
- For minute-level data, ensure historical download is triggered automatically or explicitly before querying.
- For batch queries, verify per-stock arrays and field completeness.

```mermaid
flowchart TD
Start(["Market Data Test"]) --> SingleTick["GET /tick"]
SingleTick --> SingleKline["GET /market_data"]
SingleKline --> Batch["POST /market_data/batch"]
Batch --> Download["POST /data/download"]
Download --> End(["Done"])
```

**Diagram sources**
- [api.py:144-166](file://src/qmt_bridge/app/routers/api.py#L144-L166)
- [api.py:315-349](file://src/qmt_bridge/app/routers/api.py#L315-L349)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

**Section sources**
- [api.py:144-166](file://src/qmt_bridge/app/routers/api.py#L144-L166)
- [api.py:315-349](file://src/qmt_bridge/app/routers/api.py#L315-L349)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

### Batch Operations Validation
Batch endpoint:
- POST /market_data/batch accepts stock_list, field_list, period, start_time, end_time, count, dividend_type, fill_data.
- Service downloads history for each stock and converts DataFrame-style results to JSON-friendly structures.

Testing approach:
- Provide multiple stock codes and verify per-stock bar arrays.
- Validate field presence and numeric types.
- Confirm empty results when no data is available.

**Section sources**
- [api.py:298-329](file://src/qmt_bridge/app/routers/api.py#L298-L329)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

### Error Handling Verification
Patterns verified by tests:
- Disconnected service raises RuntimeError mapped to 503.
- Invalid calendar parameters raise 422.
- Order submission disabled returns 403.
- Order submission failure returns 400.
- Cancel non-existent order returns 404.
- Operation/API timeouts return 504.

SDK retry behavior:
- Non-order POST endpoints retry on 5xx/network errors with linear backoff.
- Order POST does not retry to avoid duplicate submissions.

**Section sources**
- [test_production_contract.py:61-121](file://tests/test_production_contract.py#L61-L121)
- [api.py:75-101](file://src/qmt_bridge/app/routers/api.py#L75-L101)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)

## Dependency Analysis
Component relationships relevant to testing:
- Integration tests depend on a running FastAPI service exposing /api/v1 endpoints.
- Production-contract tests depend on route handlers and service layer abstractions, using mocks to isolate behavior.
- Configuration drives timeouts, trading enablement, and logging behavior.
- SDK mirrors API contracts and adds retry and WebSocket support.

```mermaid
graph LR
IT["Integration Tests"] --> API["FastAPI Routes"]
PC["Production-Contract Tests"] --> API
API --> SVC["QMT Service Layer"]
SVC --> XT["xtquant/QMT"]
CFG["Config"] --> API
CFG --> SVC
SDK["SDK"] --> API
```

**Diagram sources**
- [verify_suite.py:1-338](file://tests/integration/verify_suite.py#L1-L338)
- [test_production_contract.py:1-206](file://tests/test_production_contract.py#L1-L206)
- [api.py:1-377](file://src/qmt_bridge/app/routers/api.py#L1-L377)
- [qmt_handler.py:1-759](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L759)
- [config.py:1-180](file://src/qmt_bridge/app/core/config.py#L1-L180)
- [sdk.py:1-476](file://src/qmt_bridge/sdk.py#L1-L476)

**Section sources**
- [config.py:53-180](file://src/qmt_bridge/app/core/config.py#L53-L180)

## Performance Considerations
- Concurrency limiting protects QMT and Windows VM from overload; tests should account for 429 responses under load.
- Timeouts are enforced at operation and API levels; integration tests should handle 504 responses and consider increasing timeouts for slow environments.
- Batch market data may trigger downloads; prefer pre-warming data in CI to reduce latency.
- WebSocket polling uses a small sleep; ensure test consumers handle backpressure appropriately.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- Server unreachable:
  - Ensure the FastAPI service is running and reachable at the configured host/port.
  - Use the health endpoint to check connectivity and QMT connection status.
- QMT not connected:
  - If services report 503, verify ACCOUNT_ID and MINI_QMT_PATH configuration and that QMT terminal is accessible.
- Order submission disabled:
  - Set TRADING_ENABLED=true only in controlled environments; otherwise, expect 403.
- Missing market data:
  - For minute-level periods, ensure historical data is downloaded; use the download endpoint or rely on automatic download triggers.
- WebSocket events not received:
  - Confirm QMT callbacks are pushing events into the queue and that the client maintains a persistent connection.

**Section sources**
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [api.py:75-101](file://src/qmt_bridge/app/routers/api.py#L75-L101)
- [config.py:53-180](file://src/qmt_bridge/app/core/config.py#L53-L180)

## Conclusion
The QMT Gate integration testing strategy combines:
- End-to-end HTTP tests validating all major endpoints and response schemas.
- Conditional live trading tests gated by environment variables to prevent accidental real orders.
- Production-contract tests ensuring robust error handling, parameter validation, and SDK contracts without requiring a live QMT connection.
- WebSocket event verification to confirm real-time order/trade reporting.

Adopt these practices to maintain confidence in API stability, data integrity, and trading workflows while protecting production systems from unintended side effects.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Environment Setup for Tests
- Integration tests:
  - Run the FastAPI service locally or on a VM.
  - Configure ACCOUNT_ID, MINI_QMT_PATH, PORT, and other settings via environment variables or .env.
  - Optionally set QMT_LIVE_ORDER_TEST=1 to enable live order submission/cancellation tests.
- Production-contract tests:
  - No live QMT required; relies on mocks and minimal imports.
  - Uses conftest to set safe defaults and paths for xtquant imports during test runs.

**Section sources**
- [conftest.py:1-14](file://tests/conftest.py#L1-L14)
- [verify_suite.py:145-148](file://tests/integration/verify_suite.py#L145-L148)
- [config.py:53-180](file://src/qmt_bridge/app/core/config.py#L53-L180)

### Managing Test Data
- Use known stock codes (e.g., well-known A-share codes) for consistent results.
- Pre-download historical data for minute-level periods to avoid long waits during tests.
- For batch operations, provide small stock lists to keep tests fast and deterministic.

[No sources needed since this section provides general guidance]

### Simulating QMT Terminal Behavior
- For realistic scenarios, run the service against a real QMT terminal in a controlled environment.
- Use low-limit prices for order submission to avoid execution and then cancel orders.
- Monitor WebSocket events to simulate real-time order/trade flows.

**Section sources**
- [verify_suite.py:149-198](file://tests/integration/verify_suite.py#L149-L198)
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)