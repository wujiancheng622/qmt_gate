# Market Data Access

<cite>
**Referenced Files in This Document**
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [client_usage.py](file://examples/client_usage.py)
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
This document explains how to access market data through the QMT Gate SDK. It covers:
- Real-time quote retrieval for individual stocks via get_tick()
- Historical K-line fetching with get_kline(), including time periods and dividend adjustments
- Efficient multi-stock queries using get_market_data_batch()
- Sector information retrieval with get_sectors() and get_sector_stocks()
- Instrument details via get_instrument_info()
- Financial data access via get_financial_data()
It also provides guidance on filtering, parameter optimization, performance considerations for large datasets, caching strategies, and rate limiting best practices.

## Project Structure
The market data functionality spans three layers:
- Client SDK layer: exposes Python methods that call HTTP endpoints with retries and timeouts
- API router layer: defines REST endpoints, enforces concurrency limits, and maps errors
- Service layer: wraps xtquant/QMT calls, transforms DataFrame-like structures into JSON-friendly responses

```mermaid
graph TB
Client["QMTClient (SDK)"] --> Router["FastAPI Router"]
Router --> Service["QMTService (xtquant wrapper)"]
Service --> XTData["xtdata / QMT"]
```

**Diagram sources**
- [sdk.py:202-342](file://src/qmt_bridge/sdk.py#L202-L342)
- [api.py:144-329](file://src/qmt_bridge/app/routers/api.py#L144-L329)
- [qmt_handler.py:168-486](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L486)

**Section sources**
- [sdk.py:1-476](file://src/qmt_bridge/sdk.py#L1-L476)
- [api.py:1-377](file://src/qmt_bridge/app/routers/api.py#L1-L377)
- [qmt_handler.py:1-759](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L759)

## Core Components
- QMTClient: asynchronous client with retry, timeout, and WebSocket event listening; includes market data methods like get_kline(), get_tick(), get_market_data_batch(), get_sectors(), get_sector_stocks(), get_instrument_info(), get_financial_data()
- FastAPI Router: exposes REST endpoints for market data, sectors, instruments, financials, and batch operations; applies concurrency limiting and timeout protection
- QMTService: adapts xtquant APIs, downloads historical data when needed, converts DataFrame-style results to JSON-friendly lists/dicts

Key responsibilities:
- Parameter validation and normalization at SDK and router layers
- Concurrency control and timeout enforcement at router layer
- Data transformation and caching triggers at service layer

**Section sources**
- [sdk.py:202-342](file://src/qmt_bridge/sdk.py#L202-L342)
- [api.py:144-329](file://src/qmt_bridge/app/routers/api.py#L144-L329)
- [qmt_handler.py:168-486](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L486)

## Architecture Overview
Market data requests flow from the SDK to the server, then to xtquant/QMT, and back as structured JSON.

```mermaid
sequenceDiagram
participant App as "Your Application"
participant SDK as "QMTClient"
participant API as "FastAPI Router"
participant Svc as "QMTService"
participant QMT as "xtdata / QMT"
App->>SDK : get_kline(code, period, count, start_time, end_time, dividend_type)
SDK->>API : GET /market_data?stock_code=...&period=...&count=...&dividend_type=...
API->>Svc : get_market_data(...)
Svc->>QMT : download_history_data(...) if minute bars
Svc->>QMT : get_market_data(field_list, stock_list, period, ...)
QMT-->>Svc : DataFrame-like fields
Svc-->>API : {"stock_code" : "...", "bars" : [...]}
API-->>SDK : JSON response
SDK-->>App : parsed result
```

**Diagram sources**
- [sdk.py:202-226](file://src/qmt_bridge/sdk.py#L202-L226)
- [api.py:144-159](file://src/qmt_bridge/app/routers/api.py#L144-L159)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

## Detailed Component Analysis

### Real-time Quote Retrieval: get_tick()
- Purpose: fetch latest tick snapshot for a single stock
- SDK method: get_tick(code)
- Server endpoint: GET /tick?stock_code=...
- Service implementation: uses xtdata.get_full_tick([stock_code]) and returns raw field names for direct consumption
- Typical use cases: current price, volume, bid/ask levels, last close

```mermaid
sequenceDiagram
participant App as "Your Application"
participant SDK as "QMTClient"
participant API as "FastAPI Router"
participant Svc as "QMTService"
participant QMT as "xtdata"
App->>SDK : get_tick("600000.SH")
SDK->>API : GET /tick?stock_code=600000.SH
API->>Svc : get_tick_data("600000.SH")
Svc->>QMT : get_full_tick(["600000.SH"])
QMT-->>Svc : tick dict
Svc-->>API : tick dict
API-->>SDK : JSON
SDK-->>App : tick dict
```

**Diagram sources**
- [sdk.py:228-235](file://src/qmt_bridge/sdk.py#L228-L235)
- [api.py:162-166](file://src/qmt_bridge/app/routers/api.py#L162-L166)
- [qmt_handler.py:252-263](file://src/qmt_bridge/app/services/qmt_handler.py#L252-L263)

**Section sources**
- [sdk.py:228-235](file://src/qmt_bridge/sdk.py#L228-L235)
- [api.py:162-166](file://src/qmt_bridge/app/routers/api.py#L162-L166)
- [qmt_handler.py:252-263](file://src/qmt_bridge/app/services/qmt_handler.py#L252-L263)

### Historical K-line Data: get_kline()
- Purpose: retrieve historical bars for a single stock
- SDK method: get_kline(code, period="1d", count=100, start_time=None, end_time=None, dividend_type="front")
- Server endpoint: GET /market_data with query parameters
- Service behavior:
  - For minute-level periods ("1m", "5m"), automatically downloads history if not present
  - Calls xtdata.get_market_data with field list and dividend adjustment type
  - Converts DataFrame-style output into a list of bar dicts under "bars"
- Dividend adjustments:
  - dividend_type supports values such as "front" (forward adjusted)
  - Adjustments affect OHLC and settlement fields consistently across bars

```mermaid
flowchart TD
Start(["get_kline entry"]) --> BuildParams["Build params: stock_code, period, count, start_time, end_time, dividend_type"]
BuildParams --> CallAPI["HTTP GET /market_data"]
CallAPI --> ServiceCall["qmt_service.get_market_data(...)"]
ServiceCall --> MinuteCheck{"period in ['1m','5m']?"}
MinuteCheck --> |Yes| Download["download_history_data(stock_code, period, start_time, end_time)"]
MinuteCheck --> |No| FetchBars["xtdata.get_market_data(field_list, stock_list, period, ...)"]
Download --> FetchBars
FetchBars --> Transform["Transform DataFrame fields to bars list"]
Transform --> Return(["Return {stock_code, bars}"])
```

**Diagram sources**
- [sdk.py:202-226](file://src/qmt_bridge/sdk.py#L202-L226)
- [api.py:144-159](file://src/qmt_bridge/app/routers/api.py#L144-L159)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

**Section sources**
- [sdk.py:202-226](file://src/qmt_bridge/sdk.py#L202-L226)
- [api.py:144-159](file://src/qmt_bridge/app/routers/api.py#L144-L159)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

### Batch Market Data: get_market_data_batch()
- Purpose: efficient multi-stock queries returning per-stock bar arrays
- SDK method: get_market_data_batch(stock_list, field_list=None, period="1d", start_time="", end_time="", count=-1, dividend_type="front", fill_data=True)
- Server endpoint: POST /market_data/batch with request body
- Service behavior:
  - Downloads history for each stock in stock_list before querying
  - Calls xtdata.get_market_data with provided fields and filters
  - Returns a mapping: {stock_code: [bar, ...]}
- Performance notes:
  - Use field_list to limit payload size
  - Prefer reasonable count or date ranges to avoid huge responses
  - fill_data=True ensures contiguous time series where possible

```mermaid
sequenceDiagram
participant App as "Your Application"
participant SDK as "QMTClient"
participant API as "FastAPI Router"
participant Svc as "QMTService"
participant QMT as "xtdata"
App->>SDK : get_market_data_batch(stock_list, period, count, ...)
SDK->>API : POST /market_data/batch {stock_list, field_list, period, ...}
API->>Svc : get_market_data_ex(field_list, stock_list, period, ...)
loop for each stock
Svc->>QMT : download_history_data(stock, period, start_time, end_time)
end
Svc->>QMT : get_market_data(field_list, stock_list, period, ...)
QMT-->>Svc : DataFrame-like fields
Svc-->>API : {stock_code : [bars], ...}
API-->>SDK : JSON
SDK-->>App : per-stock bars
```

**Diagram sources**
- [sdk.py:237-263](file://src/qmt_bridge/sdk.py#L237-L263)
- [api.py:298-329](file://src/qmt_bridge/app/routers/api.py#L298-L329)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

**Section sources**
- [sdk.py:237-263](file://src/qmt_bridge/sdk.py#L237-L263)
- [api.py:298-329](file://src/qmt_bridge/app/routers/api.py#L298-L329)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

### Sector Information: get_sectors() and get_sector_stocks()
- get_sectors(): retrieves available sector definitions
- get_sector_stocks(sector_name): retrieves constituent stocks for a given sector
- These are read-only metadata queries useful for building watchlists or analysis sets

```mermaid
sequenceDiagram
participant App as "Your Application"
participant SDK as "QMTClient"
participant API as "FastAPI Router"
participant Svc as "QMTService"
participant QMT as "xtdata"
App->>SDK : get_sectors()
SDK->>API : GET /sectors
API->>Svc : get_sector_list()
Svc->>QMT : get_sector_list()
QMT-->>Svc : sector list
Svc-->>API : {"sectors" : [...]}
API-->>SDK : JSON
SDK-->>App : sectors
App->>SDK : get_sector_stocks("沪深A股")
SDK->>API : GET /sector_stocks?sector_name=沪深A股
API->>Svc : get_stock_list_in_sector("沪深A股")
Svc->>QMT : get_stock_list_in_sector("沪深A股")
QMT-->>Svc : stock list
Svc-->>API : {"sector" : "...", "stocks" : [...]}
API-->>SDK : JSON
SDK-->>App : stocks
```

**Diagram sources**
- [sdk.py:265-280](file://src/qmt_bridge/sdk.py#L265-L280)
- [api.py:169-182](file://src/qmt_bridge/app/routers/api.py#L169-L182)
- [qmt_handler.py:265-275](file://src/qmt_bridge/app/services/qmt_handler.py#L265-L275)

**Section sources**
- [sdk.py:265-280](file://src/qmt_bridge/sdk.py#L265-L280)
- [api.py:169-182](file://src/qmt_bridge/app/routers/api.py#L169-L182)
- [qmt_handler.py:265-275](file://src/qmt_bridge/app/services/qmt_handler.py#L265-L275)

### Instrument Details: get_instrument_info()
- Purpose: retrieve contract details for a specific stock code
- SDK method: get_instrument_info(stock_code)
- Server endpoint: GET /instrument?stock_code=...
- Service implementation: calls xtdata.get_instrument_detail(stock_code)

```mermaid
sequenceDiagram
participant App as "Your Application"
participant SDK as "QMTClient"
participant API as "FastAPI Router"
participant Svc as "QMTService"
participant QMT as "xtdata"
App->>SDK : get_instrument_info("600000.SH")
SDK->>API : GET /instrument?stock_code=600000.SH
API->>Svc : get_instrument_detail("600000.SH")
Svc->>QMT : get_instrument_detail("600000.SH")
QMT-->>Svc : instrument dict
Svc-->>API : instrument dict
API-->>SDK : JSON
SDK-->>App : instrument dict
```

**Diagram sources**
- [sdk.py:282-289](file://src/qmt_bridge/sdk.py#L282-L289)
- [api.py:185-189](file://src/qmt_bridge/app/routers/api.py#L185-L189)
- [qmt_handler.py:277-282](file://src/qmt_bridge/app/services/qmt_handler.py#L277-L282)

**Section sources**
- [sdk.py:282-289](file://src/qmt_bridge/sdk.py#L282-L289)
- [api.py:185-189](file://src/qmt_bridge/app/routers/api.py#L185-L189)
- [qmt_handler.py:277-282](file://src/qmt_bridge/app/services/qmt_handler.py#L277-L282)

### Financial Data: get_financial_data()
- Purpose: retrieve financial statements for a single stock
- SDK method: get_financial_data(stock_code)
- Server endpoint: GET /financial?stock_code=...
- Service implementation:
  - Calls xtdata.get_financial_data([stock_code])
  - Converts DataFrame tables into JSON-friendly structures with columns, rows, and counts

```mermaid
sequenceDiagram
participant App as "Your Application"
participant SDK as "QMTClient"
participant API as "FastAPI Router"
participant Svc as "QMTService"
participant QMT as "xtdata"
App->>SDK : get_financial_data("600000.SH")
SDK->>API : GET /financial?stock_code=600000.SH
API->>Svc : get_financial_data("600000.SH")
Svc->>QMT : get_financial_data(["600000.SH"])
QMT-->>Svc : {stock : {table : DataFrame}}
Svc-->>API : {stock : {table : {columns, rows, count}}}
API-->>SDK : JSON
SDK-->>App : financial data
```

**Diagram sources**
- [sdk.py:335-342](file://src/qmt_bridge/sdk.py#L335-L342)
- [api.py:270-274](file://src/qmt_bridge/app/routers/api.py#L270-L274)
- [qmt_handler.py:360-385](file://src/qmt_bridge/app/services/qmt_handler.py#L360-L385)

**Section sources**
- [sdk.py:335-342](file://src/qmt_bridge/sdk.py#L335-L342)
- [api.py:270-274](file://src/qmt_bridge/app/routers/api.py#L270-L274)
- [qmt_handler.py:360-385](file://src/qmt_bridge/app/services/qmt_handler.py#L360-L385)

## Dependency Analysis
- SDK depends on aiohttp for HTTP requests and implements retry logic for transient failures
- Router enforces concurrency limits via an asyncio.Semaphore and maps exceptions to HTTP status codes
- Service depends on xtquant.xtdata for market data and trading interfaces
- Configuration centralizes timeouts, retries, and feature flags

```mermaid
graph LR
SDK["QMTClient"] --> Router["FastAPI Router"]
Router --> Service["QMTService"]
Service --> XTData["xtdata"]
Router --> Config["Settings (timeouts, concurrency)"]
```

**Diagram sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [qmt_handler.py:168-486](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L486)
- [config.py:107-154](file://src/qmt_bridge/app/core/config.py#L107-L154)

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [qmt_handler.py:168-486](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L486)
- [config.py:107-154](file://src/qmt_bridge/app/core/config.py#L107-L154)

## Performance Considerations
- Use get_market_data_batch() for multi-stock queries to reduce network overhead and simplify parsing
- Limit field_list to only required fields to minimize payload size
- Restrict count or specify start_time/end_time to avoid retrieving excessive history
- For minute-level bars, expect initial download latency; consider pre-downloading during off-hours
- Leverage dividend_type appropriately:
  - "front" for forward-adjusted prices suitable for backtesting
  - Other types may be supported by underlying xtdata depending on environment
- Apply batching and small delays when processing very large stock lists to avoid overwhelming the server or QMT terminal
- Monitor server-side concurrency limits; if you receive 429 Too Many Requests, implement client-side backoff or reduce parallelism

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- Empty bars or missing stock_code in index:
  - Ensure the stock exists and is subscribed/downloaded; minute bars require prior download
  - Check debug logs indicating time_df shape and index
- Timeout errors:
  - Increase API_REQUEST_TIMEOUT or QMT_OPERATION_TIMEOUT via configuration
  - Reduce count or restrict date range for large datasets
- 5xx retries:
  - SDK automatically retries on server errors with linear backoff; adjust max_retries and retry_delay in QMTClientConfig
- Rate limiting:
  - If receiving 429, reduce concurrent requests or increase MAX_CONCURRENT_REQUESTS cautiously based on server capacity
- Connection issues:
  - Verify ACCOUNT_ID and MINI_QMT_PATH settings; ensure QMT service is running and connected

**Section sources**
- [qmt_handler.py:224-231](file://src/qmt_bridge/app/services/qmt_handler.py#L224-L231)
- [qmt_handler.py:446-451](file://src/qmt_bridge/app/services/qmt_handler.py#L446-L451)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [config.py:107-154](file://src/qmt_bridge/app/core/config.py#L107-L154)

## Conclusion
The QMT Gate SDK provides a robust, layered approach to market data access:
- Simple, typed methods for real-time quotes and historical K-lines
- Efficient batch operations for multi-stock scenarios
- Metadata and financial data endpoints for comprehensive analysis
Built-in retry logic, concurrency controls, and clear error mapping make it suitable for both development and production environments. Adopting the recommended batching, filtering, and caching strategies will help maintain performance and reliability at scale.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Data Filtering Examples
- Filter K-lines by time window:
  - Use start_time and end_time in get_kline() to narrow the date range
- Filter fields in batch mode:
  - Provide field_list in get_market_data_batch() to include only necessary metrics
- Dividend adjustments:
  - Set dividend_type to "front" for forward-adjusted series

**Section sources**
- [sdk.py:202-226](file://src/qmt_bridge/sdk.py#L202-L226)
- [sdk.py:237-263](file://src/qmt_bridge/sdk.py#L237-L263)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

### Parameter Optimization Tips
- Use count=-1 sparingly; prefer explicit ranges for predictable payloads
- For minute bars, pre-download history to avoid first-request latency
- Keep field_list minimal to reduce serialization and transfer costs
- Tune QMT_OPERATION_TIMEOUT and API_REQUEST_TIMEOUT according to dataset sizes

**Section sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [config.py:107-154](file://src/qmt_bridge/app/core/config.py#L107-L154)

### Caching Strategies
- Local file cache:
  - Persist downloaded K-lines to disk keyed by stock_code, period, and date range
  - Reuse cached data for repeated queries within the same session or across runs
- In-memory cache:
  - Maintain a short-lived cache for recent ticks and intraday bars to reduce redundant calls
- Cache invalidation:
  - Invalidate entries after market close or when new dividends occur
  - Refresh minute-level bars periodically during trading hours

[No sources needed since this section provides general guidance]

### Rate Limiting Best Practices
- Respect server-side concurrency limits; implement exponential backoff on 429 responses
- Batch requests using get_market_data_batch() instead of many single-stock calls
- Stagger large batch jobs with small sleeps to avoid overwhelming the QMT terminal
- Monitor logs for timeout or connection errors and adjust concurrency accordingly

**Section sources**
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)

### Example Usage References
- See examples demonstrating K-line retrieval, tick queries, batch operations, sectors, instruments, and financial data

**Section sources**
- [client_usage.py:53-140](file://examples/client_usage.py#L53-L140)
- [client_usage.py:193-225](file://examples/client_usage.py#L193-L225)
- [sdk_guide.md:53-79](file://docs/guides/sdk_guide.md#L53-L79)
- [sdk_guide.md:111-133](file://docs/guides/sdk_guide.md#L111-L133)