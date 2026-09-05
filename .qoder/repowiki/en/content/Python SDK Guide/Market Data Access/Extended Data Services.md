# Extended Data Services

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
This document provides comprehensive documentation for the extended data services exposed by the QMT Gate SDK. It focuses on sector information retrieval, instrument details, financial data access, dividend factors, trading calendar functionality, and full market subscription. For each method, we describe parameters, response structures, practical applications, and integration patterns with other market data sources. We also cover data freshness considerations, caching strategies for static or semi-static data (sectors, calendars), and example workflows such as building sector-based analysis tools, implementing fundamental analysis pipelines, and creating market overview dashboards.

## Project Structure
The extended data services are implemented across three layers:
- SDK client layer: Python async client that wraps HTTP calls to the service and exposes convenient methods like get_sectors(), get_sector_stocks(), get_instrument_info(), get_financial_data(), get_dividends(), get_trading_calendar(), and subscribe_whole_quote().
- Service layer: FastAPI router exposing REST endpoints and a WebSocket event stream. It validates inputs, enforces concurrency limits, and maps errors to HTTP status codes.
- Adapter layer: Bridges to xtquant/xtdata to retrieve sectors, instruments, financials, dividends, trading calendars, and to subscribe to whole market quotes.

```mermaid
graph TB
Client["QMTClient (SDK)"] --> Router["FastAPI Router (/api/v1/*)"]
Router --> Handler["QMTService (Adapter)"]
Handler --> XTData["xtquant.xtdata"]
Handler --> Trader["xtquant.xttrader"]
Router --> WS["WebSocket /ws/events"]
```

**Diagram sources**
- [sdk.py:265-363](file://src/qmt_bridge/sdk.py#L265-L363)
- [api.py:169-295](file://src/qmt_bridge/app/routers/api.py#L169-L295)
- [qmt_handler.py:265-410](file://src/qmt_bridge/app/services/qmt_handler.py#L265-L410)

**Section sources**
- [sdk.py:265-363](file://src/qmt_bridge/sdk.py#L265-L363)
- [api.py:169-295](file://src/qmt_bridge/app/routers/api.py#L169-L295)
- [qmt_handler.py:265-410](file://src/qmt_bridge/app/services/qmt_handler.py#L265-L410)

## Core Components
- Sector Information Retrieval:
  - get_sectors(): Returns available sectors from xtdata via the adapter.
  - get_sector_stocks(sector_name): Returns constituent stocks for a given sector.
- Instrument Details:
  - get_instrument_info(stock_code): Returns contract/instrument details for a stock code.
- Financial Data:
  - get_financial_data(stock_code): Returns financial tables (e.g., Balance, Income, CashFlow) converted to JSON-friendly structures.
- Dividend Factors:
  - get_dividends(stock_code): Returns XR/XD factors for a stock.
- Trading Calendar:
  - get_trading_calendar(market="SH", start_time="", end_time=""): Returns trading dates for SH/SZ markets within a date range.
- Full Market Subscription:
  - subscribe_whole_quote(market_list): Subscribes to full market tick streams for specified markets.

These methods are exposed through both the SDK client and the HTTP API, enabling flexible integration patterns.

**Section sources**
- [sdk.py:265-363](file://src/qmt_bridge/sdk.py#L265-L363)
- [api.py:169-295](file://src/qmt_bridge/app/routers/api.py#L169-L295)
- [qmt_handler.py:265-410](file://src/qmt_bridge/app/services/qmt_handler.py#L265-L410)

## Architecture Overview
The request flow for extended data services is consistent:
1. The SDK client constructs an HTTP request to the appropriate endpoint.
2. The FastAPI router validates parameters, applies concurrency limits, and routes to the adapter.
3. The adapter calls xtdata/xttrader functions and transforms results into JSON-friendly structures.
4. Responses are returned to the SDK client, which may raise runtime errors for non-200 responses.

```mermaid
sequenceDiagram
participant App as "Your Application"
participant SDK as "QMTClient"
participant API as "FastAPI Router"
participant Svc as "QMTService"
participant XT as "xtdata/xttrader"
App->>SDK : get_sectors()
SDK->>API : GET /api/v1/sectors
API->>Svc : get_sector_list()
Svc->>XT : xtdata.get_sector_list()
XT-->>Svc : sector list
Svc-->>API : {"sectors" : [...]}
API-->>SDK : {"sectors" : [...]}
SDK-->>App : Dict
```

**Diagram sources**
- [sdk.py:265-271](file://src/qmt_bridge/sdk.py#L265-L271)
- [api.py:169-174](file://src/qmt_bridge/app/routers/api.py#L169-L174)
- [qmt_handler.py:265-269](file://src/qmt_bridge/app/services/qmt_handler.py#L265-L269)

## Detailed Component Analysis

### Sector Information Retrieval
- Methods:
  - get_sectors(): Retrieves the list of sectors supported by xtdata.
  - get_sector_stocks(sector_name): Retrieves constituent stocks for a specific sector.
- Parameters:
  - get_sectors(): No parameters.
  - get_sector_stocks(sector_name): String representing a sector name; must be one of the names returned by get_sectors().
- Response Structures:
  - get_sectors(): Returns a dictionary containing a "sectors" key mapping to sector names or metadata depending on underlying implementation.
  - get_sector_stocks(sector_name): Returns a dictionary with keys "sector" and "stocks" listing constituent stock codes.
- Practical Applications:
  - Build sector-based analysis tools by fetching sector constituents and then querying their market data or fundamentals.
  - Create sector rotation strategies using sector indices and constituent performance metrics.
- Data Freshness and Caching:
  - Sectors and sector membership are relatively static; cache results locally for a session or longer if infrequent changes are expected.
  - Re-fetch periodically or on-demand when sector composition updates are known to occur.

```mermaid
flowchart TD
Start(["Start"]) --> FetchSectors["Call get_sectors()"]
FetchSectors --> ChooseSector{"Select sector?"}
ChooseSector --> |Yes| FetchStocks["Call get_sector_stocks(sector_name)"]
ChooseSector --> |No| End(["End"])
FetchStocks --> UseStocks["Use stocks for analysis/dashboard"]
UseStocks --> End
```

**Diagram sources**
- [sdk.py:265-280](file://src/qmt_bridge/sdk.py#L265-L280)
- [api.py:169-182](file://src/qmt_bridge/app/routers/api.py#L169-L182)
- [qmt_handler.py:265-275](file://src/qmt_bridge/app/services/qmt_handler.py#L265-L275)

**Section sources**
- [sdk.py:265-280](file://src/qmt_bridge/sdk.py#L265-L280)
- [api.py:169-182](file://src/qmt_bridge/app/routers/api.py#L169-L182)
- [qmt_handler.py:265-275](file://src/qmt_bridge/app/services/qmt_handler.py#L265-L275)

### Instrument Details
- Method:
  - get_instrument_info(stock_code): Retrieves detailed contract information for a given stock code.
- Parameters:
  - stock_code: String representing the stock code (e.g., "600000.SH").
- Response Structure:
  - Returns instrument details including fields such as instrument name, price limits, previous close, float volume, etc. Exact fields depend on xtdata's instrument detail structure.
- Practical Applications:
  - Validate symbols before trading or data queries.
  - Display instrument metadata in dashboards (e.g., stop prices, lot size).
- Integration Patterns:
  - Combine with market data endpoints to enrich real-time displays with instrument context.

```mermaid
sequenceDiagram
participant App as "Your Application"
participant SDK as "QMTClient"
participant API as "FastAPI Router"
participant Svc as "QMTService"
participant XT as "xtdata"
App->>SDK : get_instrument_info("600000.SH")
SDK->>API : GET /api/v1/instrument?stock_code=600000.SH
API->>Svc : get_instrument_detail("600000.SH")
Svc->>XT : xtdata.get_instrument_detail(...)
XT-->>Svc : instrument dict
Svc-->>API : instrument dict
API-->>SDK : instrument dict
SDK-->>App : Dict
```

**Diagram sources**
- [sdk.py:282-289](file://src/qmt_bridge/sdk.py#L282-L289)
- [api.py:185-189](file://src/qmt_bridge/app/routers/api.py#L185-L189)
- [qmt_handler.py:277-282](file://src/qmt_bridge/app/services/qmt_handler.py#L277-L282)

**Section sources**
- [sdk.py:282-289](file://src/qmt_bridge/sdk.py#L282-L289)
- [api.py:185-189](file://src/qmt_bridge/app/routers/api.py#L185-L189)
- [qmt_handler.py:277-282](file://src/qmt_bridge/app/services/qmt_handler.py#L277-L282)

### Financial Data Access
- Method:
  - get_financial_data(stock_code): Retrieves financial report tables for a single stock.
- Parameters:
  - stock_code: String representing the stock code.
- Response Structure:
  - Returns a dictionary keyed by stock code, where each table (e.g., Balance, Income, CashFlow) contains columns, rows, and count for JSON compatibility.
- Practical Applications:
  - Implement fundamental analysis workflows by combining financial tables with valuation models.
  - Screen stocks based on financial ratios derived from these tables.
- Data Freshness and Caching:
  - Financial reports are periodic (quarterly/annual); cache per reporting period and refresh after earnings releases.

```mermaid
flowchart TD
Start(["Start"]) --> FetchFin["Call get_financial_data(stock_code)"]
FetchFin --> ParseTables["Parse tables (Balance/Income/CashFlow)"]
ParseTables --> ComputeRatios["Compute ratios/metrics"]
ComputeRatios --> Dashboard["Update dashboard or model"]
Dashboard --> End(["End"])
```

**Diagram sources**
- [sdk.py:335-342](file://src/qmt_bridge/sdk.py#L335-L342)
- [api.py:270-274](file://src/qmt_bridge/app/routers/api.py#L270-L274)
- [qmt_handler.py:360-385](file://src/qmt_bridge/app/services/qmt_handler.py#L360-L385)

**Section sources**
- [sdk.py:335-342](file://src/qmt_bridge/sdk.py#L335-L342)
- [api.py:270-274](file://src/qmt_bridge/app/routers/api.py#L270-L274)
- [qmt_handler.py:360-385](file://src/qmt_bridge/app/services/qmt_handler.py#L360-L385)

### Dividend Factors
- Method:
  - get_dividends(stock_code): Retrieves dividend and stock split factors (XR/XD) for a stock.
- Parameters:
  - stock_code: String representing the stock code.
- Response Structure:
  - Returns a dictionary with columns, rows, index, and count describing the dividend factor history.
- Practical Applications:
  - Adjust historical prices for accurate backtesting and performance measurement.
  - Incorporate corporate actions into fundamental and technical analysis.
- Data Freshness and Caching:
  - Corporate actions are infrequent; cache results and refresh upon new announcements.

```mermaid
sequenceDiagram
participant App as "Your Application"
participant SDK as "QMTClient"
participant API as "FastAPI Router"
participant Svc as "QMTService"
participant XT as "xtdata"
App->>SDK : get_dividends("600000.SH")
SDK->>API : GET /api/v1/dividends?stock_code=600000.SH
API->>Svc : get_divid_factors("600000.SH")
Svc->>XT : xtdata.get_divid_factors(...)
XT-->>Svc : DataFrame -> dict
Svc-->>API : {columns, rows, index, count}
API-->>SDK : Dict
SDK-->>App : Dict
```

**Diagram sources**
- [sdk.py:344-351](file://src/qmt_bridge/sdk.py#L344-L351)
- [api.py:277-281](file://src/qmt_bridge/app/routers/api.py#L277-L281)
- [qmt_handler.py:387-403](file://src/qmt_bridge/app/services/qmt_handler.py#L387-L403)

**Section sources**
- [sdk.py:344-351](file://src/qmt_bridge/sdk.py#L344-L351)
- [api.py:277-281](file://src/qmt_bridge/app/routers/api.py#L277-L281)
- [qmt_handler.py:387-403](file://src/qmt_bridge/app/services/qmt_handler.py#L387-L403)

### Trading Calendar
- Method:
  - get_trading_calendar(market="SH", start_time="", end_time=""): Retrieves trading dates for SH or SZ markets within a specified range.
- Parameters:
  - market: "SH" or "SZ".
  - start_time: Optional 8-digit date string ("YYYYMMDD"); empty means historical start.
  - end_time: Optional 8-digit date string ("YYYYMMDD"); empty means current time.
- Response Structure:
  - Returns a list of date strings representing trading days.
- Practical Applications:
  - Align data retrieval and strategy logic to actual trading days.
  - Build scheduling systems that only operate on valid trading days.
- Data Freshness and Caching:
  - Calendars change rarely; cache globally and refresh annually or when holidays are announced.

```mermaid
flowchart TD
Start(["Start"]) --> ValidateParams["Validate market and date formats"]
ValidateParams --> CallAPI["Call get_trading_calendar(market, start_time, end_time)"]
CallAPI --> ReturnDates["Return list of trading dates"]
ReturnDates --> ScheduleOps["Schedule operations on trading days"]
ScheduleOps --> End(["End"])
```

**Diagram sources**
- [sdk.py:291-333](file://src/qmt_bridge/sdk.py#L291-L333)
- [api.py:192-239](file://src/qmt_bridge/app/routers/api.py#L192-L239)
- [qmt_handler.py:284-300](file://src/qmt_bridge/app/services/qmt_handler.py#L284-L300)

**Section sources**
- [sdk.py:291-333](file://src/qmt_bridge/sdk.py#L291-L333)
- [api.py:192-239](file://src/qmt_bridge/app/routers/api.py#L192-L239)
- [qmt_handler.py:284-300](file://src/qmt_bridge/app/services/qmt_handler.py#L284-L300)

### Full Market Subscription
- Method:
  - subscribe_whole_quote(market_list): Subscribes to full market tick streams for specified markets.
- Parameters:
  - market_list: List of market codes (e.g., ["SH", "SZ"]).
- Response Structure:
  - Returns a confirmation object indicating successful subscription and the markets subscribed.
- Practical Applications:
  - Power market overview dashboards with real-time ticks for all securities in selected markets.
  - Enable broad scanning or alerting systems that monitor entire market movements.
- Data Freshness and Caching:
  - Real-time data is inherently fresh; ensure proper resource management and consider rate limiting or selective subscriptions if needed.

```mermaid
sequenceDiagram
participant App as "Your Application"
participant SDK as "QMTClient"
participant API as "FastAPI Router"
participant Svc as "QMTService"
participant XT as "xtdata"
App->>SDK : subscribe_whole_quote(["SH","SZ"])
SDK->>API : POST /api/v1/subscribe/whole_quote
API->>Svc : subscribe_whole_quote(["SH","SZ"])
Svc->>XT : xtdata.subscribe_whole_quote(["SH","SZ"])
XT-->>Svc : success
Svc-->>API : {"status" : "subscribed","markets" : ["SH","SZ"]}
API-->>SDK : Dict
SDK-->>App : Dict
```

**Diagram sources**
- [sdk.py:353-363](file://src/qmt_bridge/sdk.py#L353-L363)
- [api.py:284-295](file://src/qmt_bridge/app/routers/api.py#L284-L295)
- [qmt_handler.py:405-410](file://src/qmt_bridge/app/services/qmt_handler.py#L405-L410)

**Section sources**
- [sdk.py:353-363](file://src/qmt_bridge/sdk.py#L353-L363)
- [api.py:284-295](file://src/qmt_bridge/app/routers/api.py#L284-L295)
- [qmt_handler.py:405-410](file://src/qmt_bridge/app/services/qmt_handler.py#L405-L410)

## Dependency Analysis
- SDK depends on the HTTP API endpoints defined in the router.
- Router depends on the adapter service to call xtdata/xttrader.
- Adapter uses xtdata for market data, sectors, instruments, financials, dividends, calendars, and whole quote subscriptions.
- Configuration controls timeouts, concurrency limits, and trading safety switches.

```mermaid
graph LR
SDK["QMTClient"] --> API["FastAPI Router"]
API --> SVC["QMTService"]
SVC --> XT["xtdata/xttrader"]
CFG["Settings"] --> API
CFG --> SVC
```

**Diagram sources**
- [sdk.py:265-363](file://src/qmt_bridge/sdk.py#L265-L363)
- [api.py:169-295](file://src/qmt_bridge/app/routers/api.py#L169-L295)
- [qmt_handler.py:265-410](file://src/qmt_bridge/app/services/qmt_handler.py#L265-L410)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

**Section sources**
- [sdk.py:265-363](file://src/qmt_bridge/sdk.py#L265-L363)
- [api.py:169-295](file://src/qmt_bridge/app/routers/api.py#L169-L295)
- [qmt_handler.py:265-410](file://src/qmt_bridge/app/services/qmt_handler.py#L265-L410)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

## Performance Considerations
- Concurrency Limits:
  - The router enforces a semaphore to protect the backend from overload; excessive requests return 429.
- Timeouts:
  - Per-operation timeouts and overall API request timeouts are configured centrally; adjust based on environment and data volume.
- Data Download:
  - Minute-level K-line data triggers automatic downloads; pre-download via explicit download endpoint to avoid latency spikes during live operations.
- Batch Operations:
  - Use batch endpoints for efficient retrieval of multiple instruments' data; chunk large lists to avoid oversized payloads.
- Caching:
  - Cache static or semi-static data (sectors, calendars) at application level to reduce repeated network calls.
  - Cache financial reports per reporting period; invalidate on known update events.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
- Common Errors:
  - Non-200 responses from SDK methods indicate failures; inspect error messages and retry with adjusted parameters.
  - Invalid market or date formats in trading calendar will raise validation errors.
  - Missing or incorrect sector names cause no data returns; always fetch sectors first and use exact names.
- Connection Issues:
  - Ensure the QMT Bridge service is running and reachable; check host/port configuration.
  - Verify trading is enabled if attempting order-related operations; otherwise, requests are rejected.
- Data Availability:
  - Some data may require prior downloads (e.g., minute K-lines); use the download endpoint proactively.
  - Whole market subscription requires appropriate permissions; confirm licensing and permissions if subscription fails.

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [api.py:36-100](file://src/qmt_bridge/app/routers/api.py#L36-L100)
- [config.py:103-117](file://src/qmt_bridge/app/core/config.py#L103-L117)

## Conclusion
The extended data services provide robust capabilities for sector analysis, instrument metadata, financial reporting, dividend adjustments, trading calendars, and full market subscriptions. By leveraging the SDK’s asynchronous client and the service’s structured adapters, you can build sophisticated analysis tools and dashboards while maintaining control over data freshness, performance, and reliability. Adopt caching strategies for static data, use batch endpoints for efficiency, and integrate with WebSocket events for real-time updates where applicable.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Practical Workflows and Examples

#### Building Sector-Based Analysis Tools
- Retrieve sectors and select a target sector.
- Fetch constituent stocks and combine with market data and financials.
- Compute sector-level metrics (e.g., average returns, volatility) and visualize trends.

References:
- [sdk.py:265-280](file://src/qmt_bridge/sdk.py#L265-L280)
- [client_usage.py:106-140](file://examples/client_usage.py#L106-L140)
- [reference.md:95-123](file://docs/api/reference.md#L95-L123)

#### Implementing Fundamental Analysis Workflows
- Fetch financial data for target stocks and parse tables into usable structures.
- Derive ratios and screen candidates based on thresholds.
- Integrate dividend factors to adjust historical series for accurate backtests.

References:
- [sdk.py:335-351](file://src/qmt_bridge/sdk.py#L335-L351)
- [qmt_handler.py:360-403](file://src/qmt_bridge/app/services/qmt_handler.py#L360-L403)
- [client_usage.py:193-225](file://examples/client_usage.py#L193-L225)

#### Creating Market Overview Dashboards
- Subscribe to whole market quotes for real-time coverage.
- Combine instrument details and sector memberships to categorize and display assets.
- Use trading calendars to align updates with active trading sessions.

References:
- [sdk.py:353-363](file://src/qmt_bridge/sdk.py#L353-L363)
- [sdk.py:282-333](file://src/qmt_bridge/sdk.py#L282-L333)
- [reference.md:196-212](file://docs/api/reference.md#L196-L212)

### Data Freshness and Caching Strategies
- Sectors and calendars: Cache at process startup or daily refresh; revalidate on known updates.
- Financial reports: Cache per reporting period; refresh after earnings announcements.
- Dividend factors: Cache until next corporate action; refresh on announcements.
- Market data: Use batch endpoints and pre-download mechanisms to minimize latency; leverage WebSocket events for real-time updates.

[No sources needed since this section provides general guidance]

### Integration Patterns with Other Market Data Sources
- Combine sector constituents with external fundamental databases to enrich analysis.
- Use trading calendars to synchronize data ingestion pipelines with exchange schedules.
- Leverage whole market subscriptions alongside targeted tick/K-line queries for hybrid dashboards.

[No sources needed since this section provides general guidance]