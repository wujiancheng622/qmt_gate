# Extended Market Data

<cite>
**Referenced Files in This Document**
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [reference.md](file://docs/api/reference.md)
- [README.md](file://README.md)
- [verify_suite.py](file://tests/integration/verify_suite.py)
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
This document provides comprehensive API documentation for extended market data endpoints exposed by the QMT Bridge service. It focuses on:
- GET /api/v1/instrument: contract details and instrument specifications with stock_code parameter
- GET /api/v1/trading_calendar: trading dates with market (SH/SZ), start_time, end_time parameters and validation rules
- GET /api/v1/financial: financial statements data
- GET /api/v1/dividends: dividend factors and corporate actions

It also includes practical examples for fundamental analysis, calendar-based strategies, and compliance checking, along with guidance on data freshness, caching strategies, and error handling for unavailable data.

## Project Structure
The QMT Bridge exposes HTTP endpoints via FastAPI, routes requests to a service layer that wraps xtquant/QMT calls, and returns JSON responses. The relevant endpoints are defined in the router and implemented in the service layer.

```mermaid
graph TB
Client["Client"] --> Router["FastAPI Router<br/>GET /instrument<br/>GET /trading_calendar<br/>GET /financial<br/>GET /dividends"]
Router --> Service["QMTService<br/>xtquant wrapper"]
Service --> XTData["xtdata (xtquant)"]
Router --> Config["Settings<br/>timeouts, concurrency limits"]
```

**Diagram sources**
- [api.py:185-281](file://src/qmt_bridge/app/routers/api.py#L185-L281)
- [qmt_handler.py:277-403](file://src/qmt_bridge/app/services/qmt_handler.py#L277-L403)
- [config.py:107-137](file://src/qmt_bridge/app/core/config.py#L107-L137)

**Section sources**
- [api.py:185-281](file://src/qmt_bridge/app/routers/api.py#L185-L281)
- [qmt_handler.py:277-403](file://src/qmt_bridge/app/services/qmt_handler.py#L277-L403)
- [config.py:107-137](file://src/qmt_bridge/app/core/config.py#L107-L137)

## Core Components
- Router layer defines REST endpoints and enforces request validation and error mapping.
- Service layer encapsulates xtquant calls, transforms complex data structures into JSON-friendly formats, and handles connection state.
- Configuration centralizes timeouts, concurrency limits, and runtime settings.

Key responsibilities:
- Instrument detail retrieval
- Trading calendar queries with strict validation
- Financial statements extraction and serialization
- Dividend factor retrieval and normalization

**Section sources**
- [api.py:185-281](file://src/qmt_bridge/app/routers/api.py#L185-L281)
- [qmt_handler.py:277-403](file://src/qmt_bridge/app/services/qmt_handler.py#L277-L403)
- [config.py:107-137](file://src/qmt_bridge/app/core/config.py#L107-L137)

## Architecture Overview
The call flow for each endpoint is consistent: client request → FastAPI router → unified API wrapper with timeout and concurrency control → QMTService → xtdata → response transformation → JSON response.

```mermaid
sequenceDiagram
participant C as "Client"
participant R as "Router"
participant W as "_call_api()"
participant S as "QMTService"
participant X as "xtdata"
C->>R : GET /api/v1/{endpoint}?params
R->>W : invoke with service method
W->>S : call service method
S->>X : query data (e.g., get_instrument_detail/get_trading_calendar/get_financial_data/get_divid_factors)
X-->>S : raw data (DataFrame/dict)
S-->>W : transformed result
W-->>R : JSON response or mapped HTTP error
R-->>C : 200 OK or error status
```

**Diagram sources**
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)
- [qmt_handler.py:277-403](file://src/qmt_bridge/app/services/qmt_handler.py#L277-L403)

## Detailed Component Analysis

### GET /api/v1/instrument
Purpose: Retrieve contract details and instrument specifications for a given stock code.

- Endpoint: GET /api/v1/instrument
- Query parameters:
  - stock_code: string (required). Example: "600000.SH"
- Response: dict containing instrument fields returned by xtdata.get_instrument_detail; empty dict if not found.

Implementation notes:
- Router delegates to qmt_service.get_instrument_detail(stock_code).
- Service calls xtdata.get_instrument_detail and returns data or empty dict.

Example usage scenarios:
- Fundamental analysis: validate instrument type, listing exchange, and trading unit before building valuation models.
- Compliance checking: confirm instrument eligibility for certain strategies or risk limits.

Error handling:
- If underlying QMT is unavailable or disconnected, the router maps to 503 or 500 based on error content.
- If no instrument data exists, an empty dict is returned.

**Section sources**
- [api.py:185-189](file://src/qmt_bridge/app/routers/api.py#L185-L189)
- [qmt_handler.py:277-282](file://src/qmt_bridge/app/services/qmt_handler.py#L277-L282)
- [reference.md:119-123](file://docs/api/reference.md#L119-L123)

### GET /api/v1/trading_calendar
Purpose: Retrieve trading dates for a specified market, precisely skipping holidays and weekends using xtdata’s official source.

- Endpoint: GET /api/v1/trading_calendar
- Query parameters:
  - market: string, default "SH". Must be "SH" or "SZ".
  - start_time: optional string in "YYYYMMDD" format; empty means historical start.
  - end_time: optional string in "YYYYMMDD" format; empty means current time.
- Validation rules:
  - market must be uppercase and one of {"SH", "SZ"}; otherwise returns 422.
  - start_time and end_time must be valid 8-digit YYYYMMDD strings; otherwise returns 422.
  - start_time must not be later than end_time; otherwise returns 422.
- Response: {"calendar": ["YYYYMMDD", ...]}

Implementation notes:
- Router validates parameters and then calls qmt_service.get_trading_calendar(market, start_time, end_time).
- Service directly returns xtdata.get_trading_calendar results.

Example usage scenarios:
- Calendar-based strategies: filter signals to only active trading days.
- Backtesting alignment: ensure backtest windows match actual trading calendars.

Error handling:
- Invalid parameters return 422 with descriptive messages.
- Underlying unavailability returns 503 or 500 per router mapping.

**Section sources**
- [api.py:192-239](file://src/qmt_bridge/app/routers/api.py#L192-L239)
- [qmt_handler.py:284-300](file://src/qmt_bridge/app/services/qmt_handler.py#L284-L300)
- [reference.md:148-159](file://docs/api/reference.md#L148-L159)

### GET /api/v1/financial
Purpose: Retrieve financial statements data for a single stock.

- Endpoint: GET /api/v1/financial
- Query parameters:
  - stock_code: string (required). Example: "600000.SH"
- Response: dict keyed by stock, where each table (e.g., Balance, Income, CashFlow) contains columns, rows, and count; empty structure if no data.

Implementation notes:
- Router delegates to qmt_service.get_financial_data(stock_code).
- Service calls xtdata.get_financial_data([stock_code]) and converts DataFrame tables to JSON-friendly dicts with columns, rows, and count.

Example usage scenarios:
- Fundamental analysis: compute ratios from income statement and balance sheet tables.
- Compliance checking: verify reporting completeness and thresholds.

Error handling:
- If no data is available, returns an empty structure.
- Underlying errors map to 503/500 via router.

**Section sources**
- [api.py:270-274](file://src/qmt_bridge/app/routers/api.py#L270-L274)
- [qmt_handler.py:360-385](file://src/qmt_bridge/app/services/qmt_handler.py#L360-L385)
- [reference.md:150-153](file://docs/api/reference.md#L150-L153)

### GET /api/v1/dividends
Purpose: Retrieve dividend factors and corporate action adjustments for a single stock.

- Endpoint: GET /api/v1/dividends
- Query parameters:
  - stock_code: string (required). Example: "600000.SH"
- Response: dict with columns, rows, index, and count; empty structure if no data.

Implementation notes:
- Router delegates to qmt_service.get_divid_factors(stock_code).
- Service calls xtdata.get_divid_factors(stock_code) and normalizes DataFrame to JSON-friendly structure.

Example usage scenarios:
- Price adjustment: apply XR/XD factors to adjust historical prices for accurate performance measurement.
- Corporate action tracking: monitor dividends and splits for compliance and reporting.

Error handling:
- Empty structure when no dividend data exists.
- Underlying errors map to 503/500 via router.

**Section sources**
- [api.py:277-281](file://src/qmt_bridge/app/routers/api.py#L277-L281)
- [qmt_handler.py:387-403](file://src/qmt_bridge/app/services/qmt_handler.py#L387-L403)
- [reference.md:155-158](file://docs/api/reference.md#L155-L158)

## Dependency Analysis
The endpoints depend on:
- FastAPI router for request handling and error mapping
- QMTService singleton for xtquant integration
- Settings for timeouts and concurrency limits
- xtdata for market data, instruments, calendar, financials, and dividends

```mermaid
graph LR
A["/instrument"] --> B["get_instrument_detail"]
C["/trading_calendar"] --> D["get_trading_calendar"]
E["/financial"] --> F["get_financial_data"]
G["/dividends"] --> H["get_divid_factors"]
B --> I["xtdata"]
D --> I
F --> I
H --> I
A -.-> J["_call_api()"]
C -.-> J
E -.-> J
G -.-> J
J -.-> K["Settings (timeouts/concurrency)"]
```

**Diagram sources**
- [api.py:185-281](file://src/qmt_bridge/app/routers/api.py#L185-L281)
- [qmt_handler.py:277-403](file://src/qmt_bridge/app/services/qmt_handler.py#L277-L403)
- [config.py:107-137](file://src/qmt_bridge/app/core/config.py#L107-L137)

**Section sources**
- [api.py:185-281](file://src/qmt_bridge/app/routers/api.py#L185-L281)
- [qmt_handler.py:277-403](file://src/qmt_bridge/app/services/qmt_handler.py#L277-L403)
- [config.py:107-137](file://src/qmt_bridge/app/core/config.py#L107-L137)

## Performance Considerations
- Concurrency control: The router uses a semaphore to limit concurrent requests to protect the Windows VM and QMT terminal. Excess requests receive 429 Too Many Requests.
- Timeouts:
  - Per-operation timeout protects individual QMT calls.
  - API-level timeout wraps entire request lifecycle.
- Data freshness:
  - Trading calendar and instrument data are typically static or infrequently updated; cache at application level if needed.
  - Financial statements and dividends may be periodic; consider caching with TTL aligned to update frequency.
- Batch operations: For heavy workloads, prefer batch endpoints like POST /market_data/batch to reduce round-trips.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- 422 Unprocessable Entity:
  - Invalid market value (must be SH or SZ)
  - Invalid date format (must be YYYYMMDD)
  - start_time later than end_time
- 503 Service Unavailable:
  - QMT not connected or underlying service unavailable
- 504 Gateway Timeout:
  - QMT operation or API request exceeded configured timeout
- Empty responses:
  - No instrument data or no financial/dividend records for the requested stock

Operational tips:
- Check logs for detailed error messages and stack traces.
- Validate parameters before calling endpoints.
- Use health checks and retry logic with exponential backoff for transient failures.

**Section sources**
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)
- [api.py:208-239](file://src/qmt_bridge/app/routers/api.py#L208-L239)
- [qmt_handler.py:108-140](file://src/qmt_bridge/app/services/qmt_handler.py#L108-L140)

## Conclusion
The extended market data endpoints provide robust access to instrument details, trading calendars, financial statements, and dividend factors. With strict parameter validation, clear error mapping, and configurable timeouts, they support reliable integration for fundamental analysis, calendar-based strategies, and compliance workflows. Adopt caching strategies appropriate to data update frequencies and leverage batch endpoints for efficiency.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Examples

- Fundamental analysis:
  - Retrieve instrument details to confirm listing and trading units.
  - Fetch financial statements and compute key ratios from income and balance sheet tables.
  - Apply dividend factors to adjust historical prices for accurate performance metrics.

- Calendar-based strategies:
  - Use trading calendar to restrict signal generation to active trading days.
  - Align backtesting windows with actual market schedules to avoid lookahead bias.

- Compliance checking:
  - Validate instrument eligibility and trading restrictions before order submission.
  - Monitor dividend events and corporate actions for regulatory reporting.

[No sources needed since this section provides general guidance]

### Data Freshness and Caching Strategies
- Trading calendar: Cache for the day or week; revalidate on market holidays or schedule changes.
- Instrument details: Cache indefinitely unless instrument status changes; refresh on known updates.
- Financial statements: Cache with TTL matching reporting cycles (quarterly/annual); invalidate after earnings releases.
- Dividends: Cache with short TTL around ex-dividend dates; refresh daily during event windows.

[No sources needed since this section provides general guidance]

### Error Handling for Unavailable Data
- Handle empty responses gracefully and fall back to defaults or skip calculations.
- Implement retries with backoff for transient network or QMT connectivity issues.
- Surface meaningful error codes (422, 503, 504) to clients for actionable feedback.

**Section sources**
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)
- [api.py:208-239](file://src/qmt_bridge/app/routers/api.py#L208-L239)