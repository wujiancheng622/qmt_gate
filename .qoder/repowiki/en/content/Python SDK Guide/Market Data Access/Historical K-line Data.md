# Historical K-line Data

<cite>
**Referenced Files in This Document**
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [reference.md](file://docs/api/reference.md)
- [sdk_guide.md](file://docs/guides/sdk_guide.md)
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
This document explains how to access historical K-line data through the QMT Gate SDK. It focuses on the get_kline() method, its parameters (code, period, count, start_time, end_time, dividend_type), supported time periods, data field structures, and response formats. It also provides practical guidance for fetching different timeframes, handling large datasets efficiently, implementing caching strategies, and optimizing performance for bulk historical data retrieval.

## Project Structure
The historical K-line feature spans three layers:
- SDK client layer: exposes a Pythonic get_kline() method that maps to an HTTP endpoint.
- API router layer: defines the REST endpoint /market_data and forwards calls to the service layer.
- Service layer: interacts with the underlying xtdata library to download and retrieve market data, then transforms it into a JSON-friendly bars structure.

```mermaid
graph TB
Client["QMTClient.get_kline()<br/>SDK Layer"] --> Router["GET /market_data<br/>API Router"]
Router --> Service["get_market_data()<br/>Service Layer"]
Service --> XTData["xtdata.get_market_data()<br/>Underlying Library"]
Service --> Bars["Bars Transformation<br/>(JSON-friendly list)"]
Router --> Response["HTTP Response<br/>{stock_code, bars}"]
```

**Diagram sources**
- [sdk.py:202-226](file://src/qmt_bridge/sdk.py#L202-L226)
- [api.py:144-159](file://src/qmt_bridge/app/routers/api.py#L144-L159)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

**Section sources**
- [sdk.py:202-226](file://src/qmt_bridge/sdk.py#L202-L226)
- [api.py:144-159](file://src/qmt_bridge/app/routers/api.py#L144-L159)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

## Core Components
- SDK get_kline(): Builds query parameters and calls the server’s /market_data endpoint.
- API route /market_data: Validates and forwards parameters to the service layer.
- Service get_market_data(): Ensures minute-level history is downloaded when needed, retrieves data via xtdata, and converts DataFrame-style results into a list of bar objects.

Key responsibilities:
- Parameter mapping: code -> stock_code; period, count, start_time, end_time, dividend_type are forwarded.
- Automatic download for minute-level periods to ensure local availability.
- Data transformation from xtdata fields to a consistent bars schema.

**Section sources**
- [sdk.py:202-226](file://src/qmt_bridge/sdk.py#L202-L226)
- [api.py:144-159](file://src/qmt_bridge/app/routers/api.py#L144-L159)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

## Architecture Overview
End-to-end flow for historical K-line retrieval:

```mermaid
sequenceDiagram
participant App as "Your Application"
participant SDK as "QMTClient"
participant API as "FastAPI Router"
participant Svc as "QMTService"
participant XT as "xtdata"
App->>SDK : get_kline(code, period, count, start_time, end_time, dividend_type)
SDK->>API : GET /market_data?stock_code=...&period=...&count=...&start_time=...&end_time=...&dividend_type=...
API->>Svc : get_market_data(stock_code, count, start_time, end_time, download, period, dividend_type)
alt Minute-level period
Svc->>XT : download_history_data(stock_code, period, start_time, end_time)
end
Svc->>XT : get_market_data(field_list, stock_list, period, count, start_time, end_time, dividend_type, fill_data=True)
XT-->>Svc : DataFrame-like fields (time, open, high, low, close, volume, amount, settle, openInterest)
Svc-->>API : {stock_code, bars : [{time, open, high, low, close, volume, amount, settle, open_interest}]}
API-->>SDK : JSON response
SDK-->>App : Dict with bars
```

**Diagram sources**
- [sdk.py:202-226](file://src/qmt_bridge/sdk.py#L202-L226)
- [api.py:144-159](file://src/qmt_bridge/app/routers/api.py#L144-L159)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

## Detailed Component Analysis

### SDK get_kline() Method
- Purpose: Retrieve historical K-line data for a single stock.
- Parameters:
  - code: Stock identifier (e.g., "600000.SH"). Mapped to stock_code in request.
  - period: Time interval string. Supported values include "1d", "1m", "5m". Minute-level periods trigger automatic history download if not present.
  - count: Number of bars to return. Default is 100; use -1 for all available bars.
  - start_time: Optional date range filter (format "YYYYMMDD").
  - end_time: Optional date range filter (format "YYYYMMDD").
  - dividend_type: Price adjustment type for corporate actions. Supported values include "front" (forward adjusted), "back" (backward adjusted), "none" (no adjustment).
- Behavior:
  - Constructs query parameters and sends GET /market_data.
  - On non-200 status, raises a runtime error with the payload.
  - Returns a dictionary containing at least stock_code and bars.

Usage examples:
- Fetch daily bars for a stock with default count and no date range.
- Fetch minute bars with explicit date range and dividend adjustment.
- Use batch endpoints for multiple stocks to reduce network overhead.

**Section sources**
- [sdk.py:202-226](file://src/qmt_bridge/sdk.py#L202-L226)
- [reference.md:77-89](file://docs/api/reference.md#L77-L89)

### API Route /market_data
- Endpoint: GET /market_data
- Query parameters:
  - stock_code: Required.
  - period: Default "1d".
  - count: Default -1 (all).
  - start_time, end_time: Optional date filters.
  - dividend_type: Default "front".
  - download: Optional boolean; minute-level periods auto-enable download in service layer.
- Behavior:
  - Forwards call to qmt_service.get_market_data().
  - Applies concurrency limits and timeouts to protect backend services.

**Section sources**
- [api.py:144-159](file://src/qmt_bridge/app/routers/api.py#L144-L159)
- [reference.md:77-89](file://docs/api/reference.md#L77-L89)

### Service get_market_data()
- Responsibilities:
  - Ensure minute-level historical data is downloaded before querying.
  - Call xtdata.get_market_data() with specified fields and parameters.
  - Transform DataFrame-style results into a JSON-friendly list of bars.
- Supported fields:
  - time, open, high, low, close, volume, amount, settle, openInterest.
- Output structure:
  - {stock_code: str, bars: List[Dict]}, where each bar contains:
    - time: integer timestamp
    - open, high, low, close: float prices
    - volume: integer
    - amount: float
    - settle: float or None
    - open_interest: integer
- Error handling:
  - If time_df is None or stock_code not in index, returns empty bars list.
  - Logs debug info for troubleshooting missing data.

```mermaid
flowchart TD
Start(["get_market_data Entry"]) --> CheckPeriod{"Period is minute-level?"}
CheckPeriod --> |Yes| Download["download_history_data(stock_code, period, start_time, end_time)"]
CheckPeriod --> |No| SkipDownload["Skip download"]
Download --> Query["xtdata.get_market_data(fields, stock_list, period, count, start_time, end_time, dividend_type, fill_data=True)"]
SkipDownload --> Query
Query --> Validate{"time_df exists and stock_code in index?"}
Validate --> |No| EmptyBars["Return {stock_code, bars: []}"]
Validate --> |Yes| BuildBars["Iterate columns and build bar dicts"]
BuildBars --> ReturnBars["Return {stock_code, bars}"]
EmptyBars --> End(["Exit"])
ReturnBars --> End
```

**Diagram sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

**Section sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

### Batch Market Data
For efficient bulk retrieval across multiple stocks, use the batch endpoint:
- POST /market_data/batch
- Body includes stock_list, field_list, period, start_time, end_time, count, dividend_type, fill_data.
- Returns a dict keyed by stock_code, each value being a list of bar dicts.

Benefits:
- Reduces per-request overhead.
- Consolidates downloads and queries for better throughput.

**Section sources**
- [api.py:298-329](file://src/qmt_bridge/app/routers/api.py#L298-L329)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)
- [reference.md:160-194](file://docs/api/reference.md#L160-L194)

## Dependency Analysis
- SDK depends on HTTP client methods to call the API router.
- API router depends on service layer for business logic and data retrieval.
- Service layer depends on xtdata for market data operations.
- Models define request/response contracts used by both SDK and API layers.

```mermaid
graph LR
SDK["sdk.py<br/>QMTClient"] --> API["api.py<br/>FastAPI Router"]
API --> SVC["qmt_handler.py<br/>QMTService"]
SVC --> XT["xtdata<br/>Market Data Library"]
SDK --> Models["models.py<br/>Request/Response Models"]
API --> Models
```

**Diagram sources**
- [sdk.py:202-226](file://src/qmt_bridge/sdk.py#L202-L226)
- [api.py:144-159](file://src/qmt_bridge/app/routers/api.py#L144-L159)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [models.py:1-92](file://src/qmt_bridge/app/schemas/models.py#L1-L92)

**Section sources**
- [sdk.py:202-226](file://src/qmt_bridge/sdk.py#L202-L226)
- [api.py:144-159](file://src/qmt_bridge/app/routers/api.py#L144-L159)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [models.py:1-92](file://src/qmt_bridge/app/schemas/models.py#L1-L92)

## Performance Considerations
- Prefer batch endpoints for multi-stock queries to minimize network overhead and consolidate downloads.
- Use count to limit returned bars when full history is unnecessary.
- Specify start_time and end_time to narrow date ranges and reduce payload size.
- Choose appropriate dividend_type based on analysis needs; front adjustment is common for backtesting.
- For minute-level data, pre-download using the dedicated download endpoint to avoid first-call latency.
- Implement client-side caching to avoid repeated requests for identical parameters.
- Use asynchronous calls and gather patterns to parallelize independent requests while respecting server concurrency limits.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- Empty bars:
  - Verify stock_code matches the instrument format expected by xtdata.
  - Ensure minute-level data has been downloaded; the service will auto-download but initial requests may be slow.
  - Check logs for debug messages indicating missing time_df or stock_code not in index.
- Timeout errors:
  - Large counts or wide date ranges can cause long responses; reduce count or narrow date ranges.
  - Increase client timeout if necessary, but prefer limiting data size.
- Dividend adjustments:
  - Confirm dividend_type aligns with your strategy requirements ("front", "back", "none").
- Batch requests:
  - Ensure stock_list is valid and field_list includes required fields like "time".
  - Use fill_data=True to handle gaps in series.

**Section sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [reference.md:77-89](file://docs/api/reference.md#L77-L89)

## Conclusion
The QMT Gate SDK provides a robust interface for retrieving historical K-line data via get_kline(), with support for flexible time intervals, date range filtering, and dividend adjustments. The service layer ensures minute-level data availability and transforms raw data into a consistent JSON-friendly format. For optimal performance, leverage batch endpoints, limit data sizes, pre-download minute histories, and implement caching. These practices enable efficient bulk retrieval and reliable processing of historical market data.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Supported Time Periods
- Daily: "1d"
- Minute-level: "1m", "5m" (automatic download on first request)

**Section sources**
- [reference.md:77-89](file://docs/api/reference.md#L77-L89)
- [qmt_handler.py:168-197](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L197)

### Data Field Structures
Each bar object includes:
- time: integer timestamp
- open, high, low, close: float prices
- volume: integer
- amount: float
- settle: float or None
- open_interest: integer

**Section sources**
- [qmt_handler.py:199-250](file://src/qmt_bridge/app/services/qmt_handler.py#L199-L250)

### Example Usage Patterns
- Fetching daily K-lines with default count and no date range.
- Fetching minute K-lines with explicit date range and dividend adjustment.
- Using batch endpoint for multiple stocks.

**Section sources**
- [client_usage.py:53-104](file://examples/client_usage.py#L53-L104)
- [sdk_guide.md:53-79](file://docs/guides/sdk_guide.md#L53-L79)