# Market Data APIs

<cite>
**Referenced Files in This Document**
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [reference.md](file://docs/api/reference.md)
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
This document provides comprehensive API documentation for market data endpoints exposed by the QMT Bridge service. It covers single stock quotes, real-time tick data, batch market data queries, sector information, instrument details, trading calendar, and financial statements. It also includes practical examples for historical analysis, real-time monitoring, and sector-based strategies.

The base path for all endpoints is /api/v1. The service runs on a configurable host and port (default 127.0.0.1:8001). Authentication is not enforced; use only in trusted networks.

## Project Structure
The market data functionality is implemented across three layers:
- Router layer: defines HTTP endpoints and request/response mapping
- Service layer: wraps xtquant/xtdata calls and transforms data into JSON-friendly structures
- Configuration: centralizes timeouts, concurrency limits, and environment settings

```mermaid
graph TB
Client["Client"] --> Router["FastAPI Router<br/>/api/v1/*"]
Router --> Handler["QMTService<br/>xtdata/xtquant wrapper"]
Handler --> XTData["xtdata/xtquant"]
Router --> Config["Settings<br/>timeouts, concurrency"]
```

**Diagram sources**
- [api.py:144-329](file://src/qmt_bridge/app/routers/api.py#L144-L329)
- [qmt_handler.py:168-486](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L486)
- [config.py:107-137](file://src/qmt_bridge/app/core/config.py#L107-L137)

**Section sources**
- [api.py:144-329](file://src/qmt_bridge/app/routers/api.py#L144-L329)
- [qmt_handler.py:168-486](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L486)
- [config.py:107-137](file://src/qmt_bridge/app/core/config.py#L107-L137)

## Core Components
- GET /api/v1/market_data: Single stock quote with parameters stock_code, count, start_time, end_time, period, dividend_type
- GET /api/v1/tick: Real-time tick snapshot for a stock
- POST /api/v1/market_data/batch: Bulk market data query using BatchMarketDataRequest schema
- GET /api/v1/sectors: Sector list
- GET /api/v1/sector_stocks: Stocks within a sector
- GET /api/v1/instrument: Instrument details for a stock code
- GET /api/v1/trading_calendar: Trading dates for SH/SZ markets
- GET /api/v1/financial: Financial statements for a stock

These endpoints are defined in the router and implemented via the QMT service layer, which interacts with xtdata to retrieve and format data.

**Section sources**
- [api.py:144-329](file://src/qmt_bridge/app/routers/api.py#L144-L329)
- [qmt_handler.py:168-486](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L486)

## Architecture Overview
The request flow for market data endpoints:
1. Client sends HTTP request to FastAPI router
2. Router validates parameters and delegates to QMTService methods
3. QMTService calls xtdata functions, downloads history if needed, and converts DataFrame results to JSON
4. Router returns standardized responses or raises HTTP exceptions for errors

```mermaid
sequenceDiagram
participant C as "Client"
participant R as "Router"
participant S as "QMTService"
participant X as "xtdata"
C->>R : GET /api/v1/market_data?stock_code=...&period=...
R->>S : get_market_data(...)
S->>X : download_history_data(...) (if minute bars)
S->>X : get_market_data(field_list, stock_list, period, ...)
X-->>S : DataFrame per field
S-->>R : {"stock_code" : "...", "bars" : [...]}
R-->>C : 200 OK + JSON
```

**Diagram sources**
- [api.py:144-159](file://src/qmt_bridge/app/routers/api.py#L144-L159)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

## Detailed Component Analysis

### GET /api/v1/market_data
- Purpose: Retrieve historical K-line data for a single stock
- Query parameters:
  - stock_code: string, required
  - count: integer, default -1 (all)
  - start_time: string, "YYYYMMDD"
  - end_time: string, "YYYYMMDD"
  - period: string, default "1d"; supports "1m", "5m"
  - dividend_type: string, default "front" ("front", "back", "none")
  - download: boolean, default False; auto-enabled for minute periods when historical data is missing
- Response:
  - {"stock_code": "...", "bars": [{"time": ..., "open": ..., "high": ..., "low": ..., "close": ..., "volume": ..., "amount": ..., "settle": ..., "open_interest": ...}, ...]}
- Notes:
  - Minute-level data triggers automatic download of historical data if not present
  - Bars are ordered by time columns from underlying data

```mermaid
flowchart TD
Start(["GET /market_data"]) --> Validate["Validate params"]
Validate --> PeriodCheck{"Period is 1m/5m?"}
PeriodCheck --> |Yes| Download["download_history_data(stock, period, start, end)"]
PeriodCheck --> |No| Fetch["get_market_data(field_list, stock_list, period, ...)"]
Download --> Fetch
Fetch --> Transform["Convert DataFrame fields to bars"]
Transform --> Return["Return {stock_code, bars}"]
```

**Diagram sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

**Section sources**
- [api.py:144-159](file://src/qmt_bridge/app/routers/api.py#L144-L159)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

### GET /api/v1/tick
- Purpose: Retrieve the latest tick snapshot for a stock
- Query parameters:
  - stock_code: string, required
- Response:
  - Raw tick fields from xtdata for the specified stock (e.g., lastPrice, volume, etc.)
- Notes:
  - Returns empty object if no tick data available

**Section sources**
- [api.py:162-166](file://src/qmt_bridge/app/routers/api.py#L162-L166)
- [qmt_handler.py:252-263](file://src/qmt_bridge/app/services/qmt_handler.py#L252-L263)

### POST /api/v1/market_data/batch
- Purpose: Bulk market data query supporting multiple stocks, fields, and time ranges
- Request body (BatchMarketDataRequest):
  - stock_list: array of strings, required
  - field_list: optional array of strings; defaults to ["time", "open", "high", "low", "close", "volume", "amount"]
  - period: string, default "1d"
  - start_time: string, "YYYYMMDD"
  - end_time: string, "YYYYMMDD"
  - count: integer, default -1
  - dividend_type: string, default "front"
  - fill_data: boolean, default True
- Response:
  - Object keyed by stock_code, each value is an array of bar objects containing requested fields
- Notes:
  - Automatically downloads historical data for each stock before querying
  - Converts numpy/pandas scalars to native Python types for JSON compatibility

```mermaid
sequenceDiagram
participant C as "Client"
participant R as "Router"
participant S as "QMTService"
participant X as "xtdata"
C->>R : POST /market_data/batch {stock_list, field_list, period, ...}
R->>S : get_market_data_ex(...)
loop For each stock
S->>X : download_history_data(stock, period, start, end)
end
S->>X : get_market_data(field_list, stock_list, period, ...)
X-->>S : DataFrame per field
S-->>R : {stock_code : [bars], ...}
R-->>C : 200 OK + JSON
```

**Diagram sources**
- [api.py:298-329](file://src/qmt_bridge/app/routers/api.py#L298-L329)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

**Section sources**
- [api.py:298-329](file://src/qmt_bridge/app/routers/api.py#L298-L329)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

### GET /api/v1/sectors
- Purpose: Retrieve sector list
- Response:
  - {"sectors": [...]} where sectors is a list or dict of sector names/info

**Section sources**
- [api.py:169-174](file://src/qmt_bridge/app/routers/api.py#L169-L174)
- [qmt_handler.py:265-269](file://src/qmt_bridge/app/services/qmt_handler.py#L265-L269)

### GET /api/v1/sector_stocks
- Purpose: Retrieve stocks within a specific sector
- Query parameters:
  - sector_name: string, required; must be one of the names returned by /sectors
- Response:
  - {"sector": "...", "stocks": [...]}

**Section sources**
- [api.py:177-182](file://src/qmt_bridge/app/routers/api.py#L177-L182)
- [qmt_handler.py:271-275](file://src/qmt_bridge/app/services/qmt_handler.py#L271-L275)

### GET /api/v1/instrument
- Purpose: Retrieve contract/instrument details for a stock
- Query parameters:
  - stock_code: string, required
- Response:
  - Instrument detail object from xtdata

**Section sources**
- [api.py:185-189](file://src/qmt_bridge/app/routers/api.py#L185-L189)
- [qmt_handler.py:277-282](file://src/qmt_bridge/app/services/qmt_handler.py#L277-L282)

### GET /api/v1/trading_calendar
- Purpose: Retrieve trading dates for SH or SZ markets
- Query parameters:
  - market: string, default "SH"; must be "SH" or "SZ"
  - start_time: string, "YYYYMMDD"
  - end_time: string, "YYYYMMDD"
- Response:
  - {"calendar": ["YYYYMMDD", ...]}
- Validation:
  - Enforces market values and date formats; ensures start_time <= end_time

**Section sources**
- [api.py:192-239](file://src/qmt_bridge/app/routers/api.py#L192-L239)
- [qmt_handler.py:284-300](file://src/qmt_bridge/app/services/qmt_handler.py#L284-L300)

### GET /api/v1/financial
- Purpose: Retrieve financial statements for a stock
- Query parameters:
  - stock_code: string, required
- Response:
  - Object keyed by stock_code, containing tables like Balance, Income, CashFlow with columns, rows, and counts

**Section sources**
- [api.py:270-274](file://src/qmt_bridge/app/routers/api.py#L270-L274)
- [qmt_handler.py:360-385](file://src/qmt_bridge/app/services/qmt_handler.py#L360-L385)

## Dependency Analysis
Key dependencies and relationships:
- Router depends on QMTService for business logic
- QMTService depends on xtdata/xtquant for market data and trading operations
- Configuration controls timeouts and concurrency limits that affect performance and reliability

```mermaid
graph LR
Router["Router<br/>/api/v1/*"] --> Service["QMTService"]
Service --> XTData["xtdata/xtquant"]
Router --> Config["Settings<br/>timeouts, concurrency"]
```

**Diagram sources**
- [api.py:144-329](file://src/qmt_bridge/app/routers/api.py#L144-L329)
- [qmt_handler.py:168-486](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L486)
- [config.py:107-137](file://src/qmt_bridge/app/core/config.py#L107-L137)

**Section sources**
- [api.py:144-329](file://src/qmt_bridge/app/routers/api.py#L144-L329)
- [qmt_handler.py:168-486](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L486)
- [config.py:107-137](file://src/qmt_bridge/app/core/config.py#L107-L137)

## Performance Considerations
- Concurrency control: A semaphore limits concurrent requests to protect the QMT terminal and Windows VM
- Timeouts: Operation and API request timeouts prevent hanging requests
- Data download: Minute-level data triggers automatic history downloads; consider pre-downloading for frequent access
- Batch efficiency: Use batch endpoint for multiple stocks to reduce network overhead
- Field selection: Specify field_list in batch requests to minimize payload size

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- Empty bars or tick data: Ensure historical data is downloaded for minute periods; check stock_code validity
- Timeout errors: Increase API_REQUEST_TIMEOUT or QMT_OPERATION_TIMEOUT via configuration
- Connection errors: Verify QMT connection status; service handles reconnection automatically
- Invalid parameters: Check date formats (YYYYMMDD), market codes (SH/SZ), and sector names

Error handling patterns:
- HTTP 429: Too many concurrent requests; implement retry with backoff
- HTTP 503: QMT unavailable or not connected; check service health
- HTTP 504: Operation timeout; adjust timeout settings

**Section sources**
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [qmt_handler.py:605-755](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L755)

## Conclusion
The QMT Bridge provides a robust set of market data APIs for single stock quotes, real-time ticks, batch queries, sector information, instrument details, trading calendars, and financial statements. The architecture separates concerns between routing, service logic, and external data sources, ensuring maintainability and scalability. Proper usage of parameters, batching, and error handling enables efficient historical analysis, real-time monitoring, and sector-based strategies.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Example Workflows

#### Historical Data Analysis
- Use GET /api/v1/market_data with period="1d" and date ranges to retrieve daily bars
- For minute-level analysis, ensure download=True or pre-download via POST /data/download
- Use POST /api/v1/market_data/batch to analyze multiple stocks simultaneously

#### Real-time Monitoring
- Poll GET /api/v1/tick for latest prices and volumes
- Combine with WebSocket events for order updates and trade reports

#### Sector-Based Strategies
- Retrieve sector lists via GET /api/v1/sectors
- Get constituent stocks via GET /api/v1/sector_stocks
- Analyze sector performance using batch market data queries

**Section sources**
- [reference.md:75-194](file://docs/api/reference.md#L75-L194)
- [client_usage.py:53-140](file://examples/client_usage.py#L53-L140)