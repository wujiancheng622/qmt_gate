# Market Data Access

<cite>
**Referenced Files in This Document**
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [client_usage.py](file://examples/client_usage.py)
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
This document describes the market data abstraction layer that exposes historical and real-time market data via HTTP and WebSocket, backed by xtdata through a QMT bridge service. It focuses on:
- Single-stock K-line retrieval with period handling (1d, 1m, 5m), dividend adjustments, and automatic history download for minute-level data
- Real-time quotes via tick data
- Sector information and instrument metadata
- Data transformation from xtquant’s DataFrame format to JSON-friendly structures, field mapping, and validation
- Batch data retrieval, financial data access, and dividend factors
- Common analysis patterns and performance optimization techniques

The system is organized into three layers:
- SDK client: asynchronous Python client that calls REST/WS endpoints
- API router: FastAPI routes that enforce timeouts, concurrency limits, and error mapping
- QMT handler: core adapter that calls xtdata and transforms results to JSON-friendly formats

## Project Structure
The market data functionality spans these key files:
- Service adapter: qmt_handler.py
- HTTP routes: api.py
- Client SDK: sdk.py
- Data models: models.py
- Configuration: config.py
- Usage examples: client_usage.py

```mermaid
graph TB
Client["Client App<br/>SDK"] --> Router["FastAPI Router<br/>/market_data, /tick, /sectors, /instrument, /financial, /dividends, /market_data/batch"]
Router --> Handler["QMTService<br/>xtdata adapter"]
Handler --> XTData["xtdata<br/>K-line, Tick, sectors, instruments, financials, dividends"]
```

**Diagram sources**
- [api.py:144-189](file://src/qmt_bridge/app/routers/api.py#L144-L189)
- [qmt_handler.py:168-282](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L282)

**Section sources**
- [README.md:1-78](file://README.md#L1-L78)

## Core Components
- QMTService (qmt_handler.py): Implements get_market_data(), get_tick_data(), get_sector_list(), get_stock_list_in_sector(), get_instrument_detail(), get_financial_data(), get_divid_factors(), and get_market_data_ex()
- API Router (api.py): Exposes REST endpoints for market data, tick, sectors, instruments, financials, dividends, and batch queries; enforces concurrency and timeouts
- SDK Client (sdk.py): Provides high-level methods like get_kline(), get_tick(), get_market_data_batch(), get_sectors(), get_sector_stocks(), get_instrument_info(), get_financial_data(), get_dividends()
- Models (models.py): Pydantic models for orders, assets, positions, events
- Config (config.py): Centralized settings for timeouts, trading flags, logging, and environment variables

Key responsibilities:
- Transform xtdata DataFrame outputs into JSON-friendly dicts/lists
- Validate inputs and map errors to HTTP status codes
- Provide batch retrieval and financial/dividend data access
- Ensure robust connection lifecycle and reconnection behavior

**Section sources**
- [qmt_handler.py:168-486](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L486)
- [api.py:144-349](file://src/qmt_bridge/app/routers/api.py#L144-L349)
- [sdk.py:202-372](file://src/qmt_bridge/sdk.py#L202-L372)
- [models.py:17-92](file://src/qmt_bridge/app/schemas/models.py#L17-L92)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

## Architecture Overview
The request flow for market data:
- Client SDK sends HTTP requests to FastAPI endpoints
- Router validates parameters, applies concurrency limits and timeouts, then delegates to QMTService
- QMTService calls xtdata functions, transforms results, and returns JSON-friendly structures
- For minute-level K-lines, history download is triggered automatically before querying

```mermaid
sequenceDiagram
participant C as "Client SDK"
participant R as "FastAPI Router"
participant H as "QMTService"
participant X as "xtdata"
C->>R : GET /market_data?stock_code=...&period=1m
R->>H : get_market_data(stock_code, period, ...)
alt period in ["1m","5m"] and not downloaded
H->>X : download_history_data(stock_code, period, start_time, end_time)
end
H->>X : get_market_data(field_list, stock_list, period, count, start_time, end_time, dividend_type, fill_data)
X-->>H : DataFrame per field
H->>H : transform to bars list
H-->>R : {"stock_code" : "...", "bars" : [...]}
R-->>C : JSON response
```

**Diagram sources**
- [api.py:144-159](file://src/qmt_bridge/app/routers/api.py#L144-L159)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

## Detailed Component Analysis

### get_market_data(): Single Stock K-Line Retrieval
- Purpose: Retrieve historical K-line data for a single stock, supporting periods 1d, 1m, 5m
- Period handling:
  - For minute-level periods (1m, 5m), if download flag is not set, it auto-enables download to ensure local cache availability
  - Download uses start_time and end_time; defaults are applied when empty
- Dividend adjustments:
  - Supports dividend_type parameter (e.g., front adjustment) passed to xtdata
- Data transformation:
  - Calls xtdata.get_market_data with fields: time, open, high, low, close, volume, amount, settle, openInterest
  - Converts DataFrame-per-field structure into a list of bar dictionaries keyed by column index
  - Maps openInterest to open_interest for JSON clarity
- Validation and safety:
  - Returns empty bars if no time data or stock code not found
  - Includes debug logs to help diagnose missing data scenarios

```mermaid
flowchart TD
Start(["Entry: get_market_data"]) --> CheckPeriod{"Period is minute-level?"}
CheckPeriod --> |Yes| AutoDownload["Enable download flag"]
CheckPeriod --> |No| QueryXTData["Call xtdata.get_market_data"]
AutoDownload --> Download["Call xtdata.download_history_data"]
Download --> QueryXTData
QueryXTData --> HasTime{"time_df exists and contains stock?"}
HasTime --> |No| ReturnEmpty["Return {stock_code, bars: []}"]
HasTime --> |Yes| BuildBars["Iterate columns and build bar dicts"]
BuildBars --> ReturnBars["Return {stock_code, bars: [...]}"]
```

**Diagram sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

**Section sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [api.py:144-159](file://src/qmt_bridge/app/routers/api.py#L144-L159)
- [sdk.py:202-226](file://src/qmt_bridge/sdk.py#L202-L226)

### get_tick_data(): Real-Time Quotes
- Purpose: Retrieve the latest tick for a specified stock
- Implementation:
  - Calls xtdata.get_full_tick([stock_code])
  - Returns raw tick data dictionary for the stock if available
- Use cases:
  - Real-time price monitoring, intraday signals, quick quote checks

**Section sources**
- [qmt_handler.py:252-263](file://src/qmt_bridge/app/services/qmt_handler.py#L252-L263)
- [api.py:162-166](file://src/qmt_bridge/app/routers/api.py#L162-L166)
- [sdk.py:228-235](file://src/qmt_bridge/sdk.py#L228-L235)

### Sector Information: get_sector_list() and get_stock_list_in_sector()
- get_sector_list():
  - Returns sector list via xtdata.get_sector_list()
- get_stock_list_in_sector(sector_name):
  - Returns stocks belonging to a specific sector via xtdata.get_stock_list_in_sector(sector_name)
- Typical usage:
  - Discover sectors and filter constituents for thematic analysis or portfolio construction

**Section sources**
- [qmt_handler.py:265-275](file://src/qmt_bridge/app/services/qmt_handler.py#L265-L275)
- [api.py:169-182](file://src/qmt_bridge/app/routers/api.py#L169-L182)
- [sdk.py:265-280](file://src/qmt_bridge/sdk.py#L265-L280)

### Instrument Metadata: get_instrument_detail()
- Purpose: Retrieve instrument details for a given stock code
- Implementation:
  - Calls xtdata.get_instrument_detail(stock_code)
  - Returns raw instrument info dict or empty dict if unavailable
- Fields typically include contract name, price limits, previous close, float volume, etc.

**Section sources**
- [qmt_handler.py:277-282](file://src/qmt_bridge/app/services/qmt_handler.py#L277-L282)
- [api.py:185-189](file://src/qmt_bridge/app/routers/api.py#L185-L189)
- [sdk.py:282-289](file://src/qmt_bridge/sdk.py#L282-L289)

### Data Transformation: DataFrame to JSON-Friendly Structures
- Single stock K-lines:
  - Extracts per-field DataFrames (time, open, high, low, close, volume, amount, settle, openInterest)
  - Iterates over columns to build a list of bar dictionaries
  - Normalizes field names (e.g., openInterest -> open_interest)
- Batch K-lines (get_market_data_ex):
  - Downloads history for each stock in the list
  - Retrieves multi-stock, multi-field data via xtdata.get_market_data
  - Transforms into a dict keyed by stock code, where each value is a list of bar dicts
  - Converts numpy/pandas scalars to native Python types to avoid serialization issues
- Financial data:
  - Converts tables (DataFrame) into {columns, rows, count} structures
- Dividend factors:
  - Converts DataFrame to {columns, rows, index, count}

```mermaid
classDiagram
class QMTService {
+get_market_data(...)
+get_market_data_ex(...)
+get_financial_data(...)
+get_divid_factors(...)
}
class DataFrameToJSON {
+transform_bars(time_df, fields)
+convert_table(df)
+normalize_field_names()
}
QMTService --> DataFrameToJSON : "uses"
```

**Diagram sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)
- [qmt_handler.py:360-403](file://src/qmt_bridge/app/services/qmt_handler.py#L360-L403)

**Section sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)
- [qmt_handler.py:360-403](file://src/qmt_bridge/app/services/qmt_handler.py#L360-L403)

### Batch Data Retrieval: get_market_data_ex()
- Purpose: Efficiently retrieve K-line data for multiple stocks and fields
- Behavior:
  - Ensures local cache by downloading history for each stock
  - Calls xtdata.get_market_data once with all stocks and fields
  - Builds a result dict keyed by stock code with lists of bar dicts
  - Handles missing data gracefully and converts scalar types
- Use cases:
  - Portfolio-wide analysis, cross-sectional screening, backtesting initialization

**Section sources**
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)
- [api.py:298-329](file://src/qmt_bridge/app/routers/api.py#L298-L329)
- [sdk.py:237-263](file://src/qmt_bridge/sdk.py#L237-L263)

### Financial Data Access: get_financial_data()
- Purpose: Retrieve financial statements for a stock
- Implementation:
  - Calls xtdata.get_financial_data([stock_code])
  - Converts each table DataFrame into {columns, rows, count}
  - Returns a dict keyed by stock code containing table data
- Use cases:
  - Fundamental analysis, ratio calculations, earnings trend tracking

**Section sources**
- [qmt_handler.py:360-385](file://src/qmt_bridge/app/services/qmt_handler.py#L360-L385)
- [api.py:270-274](file://src/qmt_bridge/app/routers/api.py#L270-L274)
- [sdk.py:335-342](file://src/qmt_bridge/sdk.py#L335-L342)

### Dividend Factors: get_divid_factors()
- Purpose: Retrieve dividend and stock split factors for a stock
- Implementation:
  - Calls xtdata.get_divid_factors(stock_code)
  - Converts DataFrame to {columns, rows, index, count}
- Use cases:
  - Adjusting prices for corporate actions, calculating total return series

**Section sources**
- [qmt_handler.py:387-403](file://src/qmt_bridge/app/services/qmt_handler.py#L387-L403)
- [api.py:277-281](file://src/qmt_bridge/app/routers/api.py#L277-L281)
- [sdk.py:344-351](file://src/qmt_bridge/sdk.py#L344-L351)

### Field Mapping and Data Validation
- Field mapping:
  - K-line fields: time, open, high, low, close, volume, amount, settle, openInterest -> open_interest
  - Tick fields: returned as-is from xtdata for direct reference
  - Financial tables: normalized to columns/rows/count
  - Dividend factors: normalized to columns/rows/index/count
- Validation:
  - Router validates parameters (e.g., market must be SH/SZ, date formats)
  - Service returns empty structures when data is missing
  - Errors mapped to HTTP status codes (422 for invalid params, 503 for unavailable services)

**Section sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [api.py:192-239](file://src/qmt_bridge/app/routers/api.py#L192-L239)

## Dependency Analysis
- SDK depends on API endpoints for all market data operations
- Router depends on QMTService for actual data retrieval
- QMTService depends on xtdata for market data, sectors, instruments, financials, dividends
- Configuration controls timeouts, trading flags, and environment paths

```mermaid
graph LR
SDK["SDK Client"] --> API["FastAPI Router"]
API --> Handler["QMTService"]
Handler --> XTData["xtdata"]
Config["Settings"] --> API
Config --> Handler
```

**Diagram sources**
- [sdk.py:202-372](file://src/qmt_bridge/sdk.py#L202-L372)
- [api.py:144-349](file://src/qmt_bridge/app/routers/api.py#L144-L349)
- [qmt_handler.py:168-486](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L486)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

**Section sources**
- [sdk.py:202-372](file://src/qmt_bridge/sdk.py#L202-L372)
- [api.py:144-349](file://src/qmt_bridge/app/routers/api.py#L144-L349)
- [qmt_handler.py:168-486](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L486)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

## Performance Considerations
- Concurrency control:
  - Router uses an async semaphore to limit concurrent requests and protect QMT terminal
  - Rapid failures return 429 when too many concurrent requests occur
- Timeouts:
  - Per-operation timeout protects against hanging QMT calls
  - API-level timeout wraps entire request processing
- Batch retrieval:
  - Prefer get_market_data_ex for multiple stocks to reduce network overhead
  - History download is performed per stock before query to ensure cache availability
- Data normalization:
  - Converting numpy/pandas scalars to native Python types avoids serialization overhead and errors
- Best practices:
  - Use reasonable count values to limit payload size
  - Specify start_time/end_time to narrow ranges and improve performance
  - Reuse SDK sessions and batch requests where possible

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- Empty K-line data:
  - Check if time_df exists and contains the requested stock code
  - Ensure minute-level data has been downloaded; auto-download is enabled but may require explicit download for large ranges
- Missing fields:
  - Verify field_list includes required fields; default fields are used if not specified
- Timeout errors:
  - Increase QMT_OPERATION_TIMEOUT or API_REQUEST_TIMEOUT via configuration
- Connection issues:
  - Ensure QMT service is running and ACCOUNT_ID/MINI_QMT_PATH are correctly configured
- Parameter validation:
  - Market must be SH or SZ; dates must be 8-digit YYYYMMDD strings

**Section sources**
- [qmt_handler.py:224-231](file://src/qmt_bridge/app/services/qmt_handler.py#L224-L231)
- [api.py:208-239](file://src/qmt_bridge/app/routers/api.py#L208-L239)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

## Conclusion
The market data abstraction layer provides a robust, JSON-friendly interface to xtdata-backed market data. It supports single and batch K-line retrieval, real-time ticks, sector and instrument metadata, financial statements, and dividend factors. The design emphasizes data transformation, validation, and performance optimization through concurrency limits, timeouts, and efficient batch operations.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Common Data Analysis Patterns
- Intraday momentum:
  - Fetch minute-level K-lines with recent count and calculate moving averages or volatility bands
- Cross-sectional screening:
  - Use batch retrieval to compare closing prices, volumes, or changes across multiple stocks
- Fundamental-overlay strategies:
  - Combine financial statement metrics with price trends using aligned timestamps
- Corporate action adjustments:
  - Apply dividend factors to adjust historical prices for accurate return calculations

**Section sources**
- [client_usage.py:53-104](file://examples/client_usage.py#L53-L104)
- [client_usage.py:193-225](file://examples/client_usage.py#L193-L225)

### Performance Optimization Techniques
- Limit count and specify time ranges to reduce payload size
- Use batch endpoints for multiple stocks to minimize network overhead
- Pre-download historical data for minute-level periods to avoid repeated downloads
- Configure appropriate timeouts and retry policies based on environment stability
- Monitor server logs for debug messages indicating missing data or conversion issues

**Section sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)