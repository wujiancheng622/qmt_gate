# Historical Data

<cite>
**Referenced Files in This Document**
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [client_usage.py](file://examples/client_usage.py)
- [reference.md](file://docs/api/reference.md)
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
This document provides comprehensive API documentation for historical market data endpoints exposed by the QMT Bridge service. It focuses on:
- POST /api/v1/market_data/batch with the BatchMarketDataRequest schema
- GET /api/v1/data/download for explicit historical data downloads
- Practical usage examples for backtesting strategies, technical analysis, and batch data processing
- Guidance on rate limiting, data completeness, and optimization techniques for large datasets

The service is a FastAPI-based bridge to QMT/xtquant that exposes REST endpoints for trading and market data, plus a WebSocket event stream.

## Project Structure
Key components relevant to historical data:
- API routes define endpoints and request/response contracts
- Service layer wraps xtquant calls and transforms data into JSON-friendly structures
- Configuration controls timeouts, concurrency limits, and runtime behavior
- SDK provides client methods to call these endpoints easily
- Documentation reference outlines endpoint usage and schemas

```mermaid
graph TB
Client["Client (SDK or HTTP)"]
Router["FastAPI Router<br/>/api/v1/*"]
Handler["QMTService<br/>xtquant wrapper"]
Config["Settings<br/>timeouts, concurrency"]
XTData["xtdata (QMT)"]
Client --> Router
Router --> Handler
Handler --> XTData
Router --> Config
```

**Diagram sources**
- [api.py:144-349](file://src/qmt_bridge/app/routers/api.py#L144-L349)
- [qmt_handler.py:168-486](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L486)
- [config.py:107-137](file://src/qmt_bridge/app/core/config.py#L107-L137)

**Section sources**
- [api.py:144-349](file://src/qmt_bridge/app/routers/api.py#L144-L349)
- [qmt_handler.py:168-486](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L486)
- [config.py:107-137](file://src/qmt_bridge/app/core/config.py#L107-L137)

## Core Components
- BatchMarketDataRequest schema defines parameters for batch historical data requests: stock_list, field_list, period, start_time, end_time, count, dividend_type, fill_data.
- Endpoints:
  - POST /api/v1/market_data/batch returns per-stock bars grouped by stock code
  - GET /api/v1/data/download triggers explicit download of historical data for a stock and period
- Service layer:
  - get_market_data_ex handles batch retrieval, pre-downloads history when needed, and converts DataFrame-like results to JSON
  - get_market_data handles single-stock retrieval with automatic download for minute-level periods
- Concurrency and timeout protection:
  - Global semaphore limits concurrent requests to protect underlying QMT terminal
  - Per-operation and per-API timeouts prevent hanging requests

**Section sources**
- [api.py:298-349](file://src/qmt_bridge/app/routers/api.py#L298-L349)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)

## Architecture Overview
End-to-end flow for batch historical data:
- Client sends POST /api/v1/market_data/batch with BatchMarketDataRequest
- Router validates request and enforces concurrency limits and timeouts
- Service calls xtdata.download_history_data for each stock if needed, then retrieves data via xtdata.get_market_data
- Service transforms results into a JSON object keyed by stock code with arrays of bar objects
- Response returned to client

```mermaid
sequenceDiagram
participant C as "Client"
participant R as "Router"
participant S as "QMTService"
participant X as "xtdata"
C->>R : POST /market_data/batch {stock_list, period, ...}
R->>R : Acquire semaphore & set timeouts
R->>S : get_market_data_ex(...)
loop For each stock
S->>X : download_history_data(stock, period, start, end)
end
S->>X : get_market_data(field_list, stock_list, period, ...)
X-->>S : DataFrame-like fields
S->>S : Convert to JSON {stock_code : [bars]}
S-->>R : JSON result
R-->>C : 200 OK + data
```

**Diagram sources**
- [api.py:315-329](file://src/qmt_bridge/app/routers/api.py#L315-L329)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

**Section sources**
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [api.py:315-329](file://src/qmt_bridge/app/routers/api.py#L315-L329)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

## Detailed Component Analysis

### Endpoint: POST /api/v1/market_data/batch
- Purpose: Retrieve historical K-line data for multiple stocks in one request
- Request body (BatchMarketDataRequest):
  - stock_list: array of stock codes (required)
  - field_list: optional array of data fields; defaults to common fields if not provided
  - period: timeframe string (e.g., "1d", "1m", "5m")
  - start_time: optional date range start ("YYYYMMDD")
  - end_time: optional date range end ("YYYYMMDD")
  - count: limit number of records (-1 means all)
  - dividend_type: adjustment type ("front", "back", "none")
  - fill_data: boolean to fill missing data points
- Behavior:
  - Pre-downloads historical data for each stock in the list to ensure local cache availability
  - Calls xtdata.get_market_data with specified parameters
  - Converts results to JSON structure keyed by stock code with arrays of bar objects
- Response:
  - Object mapping stock_code to an array of bars, where each bar contains requested fields like time, open, high, low, close, volume, amount

```mermaid
flowchart TD
Start(["POST /market_data/batch"]) --> Validate["Validate BatchMarketDataRequest"]
Validate --> DownloadLoop{"For each stock"}
DownloadLoop --> |Yes| DL["download_history_data(stock, period, start, end)"]
DL --> NextStock{"More stocks?"}
NextStock --> |Yes| DownloadLoop
NextStock --> |No| Query["get_market_data(field_list, stock_list, period, ...)"]
Query --> Transform["Convert DataFrame-like to JSON {stock: [bars]}"]
Transform --> Return(["Return JSON response"])
```

**Diagram sources**
- [api.py:298-329](file://src/qmt_bridge/app/routers/api.py#L298-L329)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

**Section sources**
- [api.py:298-329](file://src/qmt_bridge/app/routers/api.py#L298-L329)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

### Endpoint: GET /api/v1/data/download
- Purpose: Explicitly trigger historical data download for a specific stock and period
- Query parameters:
  - stock_code: target stock code
  - period: timeframe string (e.g., "1d", "1m", "5m")
  - start_time: optional start date ("YYYYMMDD")
  - end_time: optional end date ("YYYYMMDD")
- Behavior:
  - Invokes get_market_data with download=True to force downloading historical data for the specified period
  - Useful for pre-caching data before running backtests or batch analytics
- Response:
  - Status confirmation indicating download initiation

```mermaid
sequenceDiagram
participant C as "Client"
participant R as "Router"
participant S as "QMTService"
participant X as "xtdata"
C->>R : GET /data/download?stock_code=...&period=...
R->>S : get_market_data(stock_code, ..., download=True)
S->>X : download_history_data(stock_code, period, start, end)
X-->>S : success
S-->>R : completion
R-->>C : {"status" : "download_initiated", "stock_code" : "..."}
```

**Diagram sources**
- [api.py:332-349](file://src/qmt_bridge/app/routers/api.py#L332-L349)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

**Section sources**
- [api.py:332-349](file://src/qmt_bridge/app/routers/api.py#L332-L349)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

### SDK Methods for Historical Data
- get_market_data_batch: Wraps POST /market_data/batch with typed parameters
- download_history_data: Wraps GET /data/download to pre-download data
- get_kline: Single-stock historical K-line retrieval with automatic download for minute-level periods

These methods simplify calling the endpoints from Python applications and handle retries and error handling.

**Section sources**
- [sdk.py:237-263](file://src/qmt_bridge/sdk.py#L237-L263)
- [sdk.py:365-372](file://src/qmt_bridge/sdk.py#L365-L372)
- [sdk.py:202-226](file://src/qmt_bridge/sdk.py#L202-L226)

## Dependency Analysis
- Router depends on:
  - Settings for timeouts and concurrency limits
  - QMTService for business logic and data access
- QMTService depends on:
  - xtquant.xtdata for market data operations
  - Internal queue for event streaming
- SDK depends on:
  - aiohttp for HTTP requests
  - Pydantic models for request/response types

```mermaid
graph LR
Router["Router"] --> Settings["Settings"]
Router --> Service["QMTService"]
Service --> Xtdata["xtdata"]
SDK["QMTClient"] --> Router
```

**Diagram sources**
- [api.py:25-27](file://src/qmt_bridge/app/routers/api.py#L25-L27)
- [qmt_handler.py:20-25](file://src/qmt_bridge/app/services/qmt_handler.py#L20-L25)
- [sdk.py:21-23](file://src/qmt_bridge/sdk.py#L21-L23)

**Section sources**
- [api.py:25-27](file://src/qmt_bridge/app/routers/api.py#L25-L27)
- [qmt_handler.py:20-25](file://src/qmt_bridge/app/services/qmt_handler.py#L20-L25)
- [sdk.py:21-23](file://src/qmt_bridge/sdk.py#L21-L23)

## Performance Considerations
- Rate Limiting:
  - Global semaphore limits concurrent requests to protect QMT terminal
  - Excess requests receive 429 Too Many Requests
  - Configure MAX_CONCURRENT_REQUESTS to tune throughput vs stability
- Timeouts:
  - Per-operation timeout prevents long-running QMT calls from blocking
  - API-level timeout caps total request duration
  - Tune QMT_OPERATION_TIMEOUT and API_REQUEST_TIMEOUT based on workload
- Data Completeness:
  - Minute-level periods automatically trigger download to ensure data availability
  - Use GET /data/download to pre-cache data for backtesting workflows
  - fill_data parameter helps fill gaps in historical series
- Optimization Techniques:
  - Use batch endpoint to retrieve multiple stocks in one request
  - Specify field_list to reduce payload size
  - Use count to limit record volume for quick previews
  - Pre-download data during off-hours to avoid latency during strategy runs
  - Leverage SDK retry logic for transient network errors

**Section sources**
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [config.py:107-137](file://src/qmt_bridge/app/core/config.py#L107-L137)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

## Troubleshooting Guide
Common issues and resolutions:
- Empty or missing data:
  - Ensure download_history_data has been called for required periods
  - Check debug logs for DataFrame shape and index information
  - Verify stock codes are valid and supported by xtdata
- Timeout errors:
  - Increase QMT_OPERATION_TIMEOUT or API_REQUEST_TIMEOUT
  - Reduce batch size or specify narrower date ranges
- Rate limiting:
  - Implement client-side retry with exponential backoff
  - Adjust MAX_CONCURRENT_REQUESTS based on system capacity
- Connection issues:
  - Verify QMT service is connected and healthy
  - Check for reconnection events in WebSocket stream

**Section sources**
- [qmt_handler.py:224-231](file://src/qmt_bridge/app/services/qmt_handler.py#L224-L231)
- [qmt_handler.py:446-451](file://src/qmt_bridge/app/services/qmt_handler.py#L446-L451)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)

## Conclusion
The QMT Bridge service provides robust endpoints for historical market data retrieval through both single-stock and batch interfaces. The batch endpoint supports flexible querying with field selection, time ranges, and adjustment types, while the download endpoint enables proactive data caching for efficient backtesting and analysis. Proper configuration of timeouts, concurrency limits, and data completeness strategies ensures reliable performance even with large datasets.

## Appendices

### Example Usage Patterns

#### Backtesting Strategies
- Pre-download historical data using GET /data/download for required periods
- Use POST /market_data/batch to retrieve multi-stock datasets efficiently
- Apply technical indicators on retrieved bars for signal generation

#### Technical Analysis
- Fetch specific fields (open, high, low, close, volume) for indicator calculations
- Use count parameter to analyze recent price action
- Leverage dividend_type for accurate price adjustments

#### Batch Data Processing
- Process multiple stocks concurrently using SDK's async capabilities
- Stream results through WebSocket for real-time updates
- Implement retry logic for resilient data pipelines

**Section sources**
- [client_usage.py:53-104](file://examples/client_usage.py#L53-L104)
- [sdk.py:237-263](file://src/qmt_bridge/sdk.py#L237-L263)
- [reference.md:160-195](file://docs/api/reference.md#L160-L195)