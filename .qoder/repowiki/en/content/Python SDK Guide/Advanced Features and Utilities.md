# Advanced Features and Utilities

<cite>
**Referenced Files in This Document**
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [client_usage.py](file://examples/client_usage.py)
- [sdk_guide.md](file://docs/guides/sdk_guide.md)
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
This document explains advanced SDK features and utility methods for the QMT Bridge system, focusing on account management, specialized data access, bulk data download utilities, complex workflows, error handling strategies, performance optimization techniques, configuration tuning, logging integration, and debugging approaches. It is intended for developers integrating with the QMT Bridge service via its Python SDK or HTTP/WebSocket APIs.

## Project Structure
The project exposes a FastAPI-based service that wraps QMT/xtquant capabilities and provides an asynchronous Python SDK for clients. Key layers:
- SDK client layer: high-level async methods over HTTP and WebSocket
- API router layer: REST endpoints and WebSocket event stream
- Service layer: adapter to QMT/xtquant
- Configuration and models: environment-driven settings and shared Pydantic schemas

```mermaid
graph TB
Client["Client App"] --> SDK["QMTClient (SDK)"]
SDK --> API["FastAPI Router (/api/v1/*)"]
API --> Service["QMTService (adapter)"]
Service --> QMT["QMT / xtquant"]
Service --> Queue["Event Queue"]
Queue --> WS["WebSocket /ws/events"]
SDK -.-> WS
```

**Diagram sources**
- [sdk.py:62-137](file://src/qmt_bridge/sdk.py#L62-L137)
- [api.py:105-349](file://src/qmt_bridge/app/routers/api.py#L105-L349)
- [qmt_handler.py:35-167](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L167)

**Section sources**
- [sdk.py:1-137](file://src/qmt_bridge/sdk.py#L1-L137)
- [api.py:1-101](file://src/qmt_bridge/app/routers/api.py#L1-L101)
- [qmt_handler.py:1-75](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L75)

## Core Components
- QMTClient: Async HTTP client with retry logic, URL building, and WebSocket event listener. Provides methods for assets, positions, orders, market data, calendar, dividends, whole quote subscription, and history data downloads.
- QMTService: Singleton adapter to QMT/xtquant; handles connection lifecycle, trading operations, market data retrieval, financial/dividend data, and event callbacks.
- API Router: Exposes REST endpoints and WebSocket stream; enforces concurrency limits, timeouts, and maps errors to HTTP status codes.
- Models: Shared Pydantic models for requests/responses and enums for direction/order status.
- Config: Centralized environment-driven configuration with validation and logging setup.

**Section sources**
- [sdk.py:37-137](file://src/qmt_bridge/sdk.py#L37-L137)
- [qmt_handler.py:35-167](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L167)
- [api.py:105-349](file://src/qmt_bridge/app/routers/api.py#L105-L349)
- [models.py:17-92](file://src/qmt_bridge/app/schemas/models.py#L17-L92)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

## Architecture Overview
The SDK communicates with the FastAPI service over HTTP and optionally subscribes to real-time events via WebSocket. The service coordinates with QMT/xtquant through a singleton service instance, applying concurrency control and timeouts.

```mermaid
sequenceDiagram
participant C as "Client"
participant S as "QMTClient"
participant R as "FastAPI Router"
participant H as "QMTService"
participant X as "QMT/xtquant"
C->>S : get_assets()
S->>R : GET /assets
R->>H : get_assets()
H->>X : query_stock_asset(account)
X-->>H : Asset object
H-->>R : Asset dict
R-->>S : JSON response
S-->>C : AssetResponse
Note over S,R : Retry on 5xx/network errors with linear backoff
```

**Diagram sources**
- [sdk.py:153-159](file://src/qmt_bridge/sdk.py#L153-L159)
- [api.py:120-134](file://src/qmt_bridge/app/routers/api.py#L120-L134)
- [qmt_handler.py:129-140](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L140)

## Detailed Component Analysis

### Account Management Operations
- get_assets(): Returns portfolio valuation including cash, market value, and total asset. Maps underlying asset object to a clean JSON structure.
- get_positions(): Returns current holdings as a list of position objects with stock code, volume, usable volume, open price, and market value.

Implementation notes:
- SDK method calls map to /assets and /positions endpoints.
- Router applies concurrency limiting and timeout protection, then delegates to QMTService.
- QMTService validates connection state and queries QMT/xtquant.

```mermaid
flowchart TD
Start(["get_assets/get_positions"]) --> CallHTTP["HTTP GET /assets or /positions"]
CallHTTP --> Router["Router _call_api()"]
Router --> Limit["Semaphore + Timeout"]
Limit --> Service["QMTService.get_assets/get_positions"]
Service --> QMT["xtquant query"]
QMT --> Response["JSON response"]
Response --> End(["Return to SDK"])
```

**Diagram sources**
- [sdk.py:153-167](file://src/qmt_bridge/sdk.py#L153-L167)
- [api.py:120-141](file://src/qmt_bridge/app/routers/api.py#L120-L141)
- [qmt_handler.py:129-167](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L167)

**Section sources**
- [sdk.py:153-167](file://src/qmt_bridge/sdk.py#L153-L167)
- [api.py:120-141](file://src/qmt_bridge/app/routers/api.py#L120-L141)
- [qmt_handler.py:129-167](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L167)

### Specialized Data Access Methods
- get_trading_calendar(market, start_time, end_time): Retrieves official trading calendar dates for SH/SZ markets, validating inputs and returning a list of YYYYMMDD strings.
- get_dividends(stock_code): Fetches dividend/split factors for a given stock, converting underlying DataFrame into a JSON-friendly structure.
- subscribe_whole_quote(market_list): Subscribes to full market tick streams for specified markets.

Implementation notes:
- SDK validates parameters and forwards to corresponding endpoints.
- Router enforces parameter validation and delegates to service.
- Service uses xtdata functions to retrieve calendar, dividends, and subscribe to quotes.

```mermaid
sequenceDiagram
participant C as "Client"
participant S as "QMTClient"
participant R as "FastAPI Router"
participant H as "QMTService"
participant X as "xtdata"
C->>S : get_trading_calendar("SH", "20240101", "20241231")
S->>R : GET /trading_calendar?market=SH&start_time=...&end_time=...
R->>H : get_trading_calendar(...)
H->>X : get_trading_calendar(...)
X-->>H : List of dates
H-->>R : Dates
R-->>S : {"calendar" : [...]}
S-->>C : List[str]
```

**Diagram sources**
- [sdk.py:291-333](file://src/qmt_bridge/sdk.py#L291-L333)
- [api.py:192-239](file://src/qmt_bridge/app/routers/api.py#L192-L239)
- [qmt_handler.py:284-300](file://src/qmt_bridge/app/services/qmt_handler.py#L284-L300)

**Section sources**
- [sdk.py:291-351](file://src/qmt_bridge/sdk.py#L291-L351)
- [api.py:192-281](file://src/qmt_bridge/app/routers/api.py#L192-L281)
- [qmt_handler.py:284-403](file://src/qmt_bridge/app/services/qmt_handler.py#L284-L403)

### Data Download Utilities
- download_history_data(stock_code, period, start_time, end_time): Explicitly triggers historical data download for a stock and period range. Useful to pre-warm caches before batch queries.

Behavior:
- SDK POSTs to /data/download with parameters.
- Router invokes service’s market data retrieval with download enabled.
- Service calls xtdata.download_history_data internally.

```mermaid
flowchart TD
A["download_history_data()"] --> B["POST /data/download"]
B --> C["Router _call_api()"]
C --> D["QMTService.get_market_data(download=True)"]
D --> E["xtdata.download_history_data(...)"]
E --> F["Return {status: 'download_initiated'}"]
```

**Diagram sources**
- [sdk.py:365-372](file://src/qmt_bridge/sdk.py#L365-L372)
- [api.py:332-349](file://src/qmt_bridge/app/routers/api.py#L332-L349)
- [qmt_handler.py:168-208](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L208)

**Section sources**
- [sdk.py:365-372](file://src/qmt_bridge/sdk.py#L365-L372)
- [api.py:332-349](file://src/qmt_bridge/app/routers/api.py#L332-L349)
- [qmt_handler.py:168-208](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L208)

### Complex Workflows Combining Multiple SDK Methods
Typical production workflow:
- Pre-download historical data for required periods to avoid cold-start latency.
- Query assets and positions to compute portfolio valuation and risk metrics.
- Retrieve trading calendar to align strategy execution windows.
- Subscribe to whole quote if needed for broad market monitoring.
- Use batch market data to efficiently fetch multi-stock histories.
- Monitor WebSocket events for order updates and trade reports.

Example references:
- Batch operations and concurrent queries are demonstrated in examples.
- WebSocket event listening shows how to handle ORDER_UPDATE and TRADE_REPORT.

**Section sources**
- [client_usage.py:273-300](file://examples/client_usage.py#L273-L300)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)
- [sdk_guide.md:188-248](file://docs/guides/sdk_guide.md#L188-L248)

### Error Handling Strategies for Production Environments
- HTTP retries: SDK automatically retries on 5xx and network errors with linear backoff; order submission posts do not auto-retry to prevent duplicates.
- Concurrency control: Router limits concurrent requests to protect backend and returns 429 when exceeded.
- Timeouts: Per-operation and per-request timeouts enforced by router; mapped to 504 on timeout.
- Connection state: Service checks QMT connectivity; raises runtime errors mapped to 503 when unavailable.
- WebSocket resilience: Client reconnects with exponential-like delay and logs errors.

Best practices:
- Wrap critical calls in try/except blocks to capture aiohttp.ClientError and RuntimeError.
- Implement idempotency for order submissions using strategy_id and order_remark.
- Use cancelable_only flag to manage stale orders.

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

### Performance Optimization Techniques for High-Frequency Operations
- Batch market data: Use get_market_data_batch to reduce round trips and leverage server-side aggregation.
- Pre-download history: Call download_history_data before heavy queries to minimize first-call latency.
- Concurrency: Leverage asyncio.gather for independent reads; respect rate limits and backoff.
- Field selection: Specify field_list in batch requests to reduce payload size.
- Period and count tuning: Limit count and use appropriate periods to balance freshness and load.

**Section sources**
- [sdk.py:237-263](file://src/qmt_bridge/sdk.py#L237-L263)
- [api.py:298-329](file://src/qmt_bridge/app/routers/api.py#L298-L329)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

### Configuration Tuning
Key environment variables:
- ACCOUNT_ID: Required QMT trading account identifier.
- MINI_QMT_PATH: Path to mini QMT userdata directory.
- TRADING_ENABLED: Safety switch to enable/disable trading endpoints.
- HOST/PORT: Service binding address and port.
- QMT_CONNECT_TIMEOUT, QMT_OPERATION_TIMEOUT, API_REQUEST_TIMEOUT: Timeouts for connection, operation, and API request.
- MAX_RETRY_ATTEMPTS, RETRY_DELAY: Retry behavior for SDK and service.
- LOG_LEVEL, LOG_DIR, LOG_TO_FILE: Logging configuration.
- MAX_CONCURRENT_REQUESTS: Concurrency limit for incoming requests.

Recommendations:
- Set TRADING_ENABLED=False in non-production environments.
- Tune timeouts based on network conditions and QMT responsiveness.
- Adjust MAX_CONCURRENT_REQUESTS to match VM capacity and QMT terminal limits.
- Enable file logging for auditability and structured analysis.

**Section sources**
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

### Logging Integration
- Basic logging configured at module import with INFO level and structured JSON formatter for file output.
- Service logs mask sensitive account identifiers and emit warnings/errors for order/cancel errors and disconnections.
- SDK logs WebSocket connection states and errors.

Operational tips:
- Use LOG_LEVEL to adjust verbosity in production.
- Parse JSON logs for centralized monitoring and alerting.
- Inspect debug prints in service for market data issues during development.

**Section sources**
- [config.py:32-51](file://src/qmt_bridge/app/core/config.py#L32-L51)
- [qmt_handler.py:560-603](file://src/qmt_bridge/app/services/qmt_handler.py#L560-L603)
- [qmt_handler.py:605-615](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L615)
- [sdk.py:423-452](file://src/qmt_bridge/sdk.py#L423-L452)

### Debugging Approaches
- Validate parameters early: SDK and router enforce input formats (e.g., market must be SH/SZ, dates must be YYYYMMDD).
- Check connection state: Ensure QMT connected before issuing orders or queries.
- Inspect batch responses: Verify time_df presence and index alignment in service logs.
- Use WebSocket events: Confirm order/trade flows end-to-end.
- Reproduce with minimal payloads: Isolate failures by reducing stock lists and fields.

**Section sources**
- [api.py:192-239](file://src/qmt_bridge/app/routers/api.py#L192-L239)
- [qmt_handler.py:224-231](file://src/qmt_bridge/app/services/qmt_handler.py#L224-L231)
- [qmt_handler.py:446-451](file://src/qmt_bridge/app/services/qmt_handler.py#L446-L451)

## Dependency Analysis
High-level dependencies between components:

```mermaid
graph LR
SDK["sdk.py"] --> Models["schemas/models.py"]
SDK --> API["routers/api.py"]
API --> Handler["services/qmt_handler.py"]
Handler --> Config["core/config.py"]
Handler --> XTQ["xtquant (external)"]
```

**Diagram sources**
- [sdk.py:23-25](file://src/qmt_bridge/sdk.py#L23-L25)
- [api.py:25-27](file://src/qmt_bridge/app/routers/api.py#L25-L27)
- [qmt_handler.py:20-25](file://src/qmt_bridge/app/services/qmt_handler.py#L20-L25)
- [config.py:14-17](file://src/qmt_bridge/app/core/config.py#L14-L17)

**Section sources**
- [sdk.py:1-25](file://src/qmt_bridge/sdk.py#L1-L25)
- [api.py:1-27](file://src/qmt_bridge/app/routers/api.py#L1-L27)
- [qmt_handler.py:1-25](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L25)
- [config.py:1-17](file://src/qmt_bridge/app/core/config.py#L1-L17)

## Performance Considerations
- Prefer batch endpoints for multi-stock queries to reduce overhead.
- Pre-download minute-level data to avoid repeated downloads on first call.
- Use asyncio.gather for independent read operations while respecting concurrency limits.
- Tune timeouts and retries to match environment stability and QMT responsiveness.
- Avoid excessive WebSocket subscriptions; scope market_list to required markets.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- Trading disabled: If TRADING_ENABLED=False, order endpoints return 403. Enable only in authorized environments.
- QMT not connected: Service raises runtime errors; ensure QMT process is running and path/account configured correctly.
- Market data empty: Verify stock_code exists in index; check download flags and periods; inspect debug logs for time_df shape and keys.
- Too many requests: Router returns 429; implement client-side backoff and reduce concurrency.
- WebSocket disconnects: Client reconnects with delays; verify network and service availability.

Actionable steps:
- Validate environment variables and paths.
- Use health endpoint to confirm service readiness.
- Reduce batch sizes and field lists to isolate bottlenecks.
- Review logs for detailed error context and stack traces.

**Section sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [qmt_handler.py:224-231](file://src/qmt_bridge/app/services/qmt_handler.py#L224-L231)
- [qmt_handler.py:605-615](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L615)

## Conclusion
The QMT Bridge SDK provides robust, production-ready tools for account management, market data access, corporate actions, and real-time event streaming. By leveraging batch operations, pre-downloads, concurrency controls, and comprehensive error handling, teams can build reliable trading systems that integrate seamlessly with QMT/xtquant. Proper configuration, logging, and debugging practices further enhance operational stability and observability.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### API Reference Highlights
- Trading: submit_order, cancel_order, get_orders, get_trades, get_assets, get_positions
- Market Data: get_kline, get_tick, get_market_data_batch, get_instrument_info, get_sectors, get_sector_stocks
- Extended Data: get_financial_data, get_dividends, subscribe_whole_quote
- Data Download: download_history_data
- WebSocket: ws/events for ORDER_UPDATE and TRADE_REPORT

**Section sources**
- [reference.md:14-240](file://docs/api/reference.md#L14-L240)

### Example Usage References
- Basic queries, market data, sectors, trading, extended data, WebSocket events, and batch operations are demonstrated in examples.

**Section sources**
- [client_usage.py:11-300](file://examples/client_usage.py#L11-L300)
- [sdk_guide.md:9-248](file://docs/guides/sdk_guide.md#L9-L248)