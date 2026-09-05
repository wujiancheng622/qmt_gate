# Real-time Quotes

<cite>
**Referenced Files in This Document**
- [main.py](file://src/qmt_bridge/main.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [reference.md](file://docs/api/reference.md)
- [client_usage.py](file://examples/client_usage.py)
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
This document provides detailed API documentation for real-time quote endpoints exposed by the QMT Bridge service. It focuses on:
- GET /api/v1/market_data: single stock quotes (K-line bars) with parameters for count, time range, download behavior, period, and dividend type.
- GET /api/v1/tick: latest tick snapshot for a given stock code.

It also covers request/response shapes, error handling, connection timeout scenarios, performance considerations for high-frequency polling, and practical usage patterns for dashboards and algorithmic trading systems.

## Project Structure
The HTTP API is implemented with FastAPI under the /api/v1 prefix. The market data and tick endpoints are defined in the router layer and delegated to the QMT handler service, which wraps xtquant calls and returns JSON-friendly structures.

```mermaid
graph TB
Client["Client"] --> Router["FastAPI Router<br/>/api/v1/*"]
Router --> Handler["QMTService<br/>get_market_data / get_tick_data"]
Handler --> XTData["xtdata (xtquant)"]
Router --> Config["Settings<br/>timeouts, concurrency limits"]
```

**Diagram sources**
- [api.py:144-166](file://src/qmt_bridge/app/routers/api.py#L144-L166)
- [qmt_handler.py:168-263](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L263)
- [config.py:107-137](file://src/qmt_bridge/app/core/config.py#L107-L137)

**Section sources**
- [main.py:62-67](file://src/qmt_bridge/main.py#L62-L67)
- [api.py:144-166](file://src/qmt_bridge/app/routers/api.py#L144-L166)
- [qmt_handler.py:168-263](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L263)

## Core Components
- Router layer: defines endpoints, applies concurrency limits, timeouts, and maps exceptions to HTTP status codes.
- Service layer: encapsulates xtquant calls, transforms DataFrame-like responses into JSON-friendly lists/dicts, and handles minute-level data downloads when needed.
- Configuration: centralizes timeouts, host/port, and concurrency limits.

Key responsibilities for this document:
- GET /api/v1/market_data: fetches K-line bars for a single stock with optional historical download and time windowing.
- GET /api/v1/tick: fetches the latest tick snapshot for a single stock.

**Section sources**
- [api.py:144-166](file://src/qmt_bridge/app/routers/api.py#L144-L166)
- [qmt_handler.py:168-263](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L263)
- [config.py:107-137](file://src/qmt_bridge/app/core/config.py#L107-L137)

## Architecture Overview
The request flow for both endpoints goes through a shared wrapper that enforces per-request timeouts and global concurrency limits before calling the underlying QMT service.

```mermaid
sequenceDiagram
participant C as "Client"
participant R as "FastAPI Router"
participant W as "_call_api/_call_qmt"
participant S as "QMTService"
participant X as "xtdata"
C->>R : GET /api/v1/market_data?stock_code=...&period=...
R->>W : invoke with params
W->>S : get_market_data(...)
alt period in ["1m","5m"] and not download
S->>X : download_history_data(...)
end
S->>X : get_market_data(field_list,...)
X-->>S : DataFrame-like fields
S-->>W : {"stock_code" : "...", "bars" : [...]}
W-->>R : result or mapped HTTP error
R-->>C : 200 OK with bars
```

**Diagram sources**
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)
- [api.py:144-159](file://src/qmt_bridge/app/routers/api.py#L144-L159)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

## Detailed Component Analysis

### Endpoint: GET /api/v1/market_data
Purpose:
- Retrieve K-line bars for a single stock code. Supports filtering by time range, number of bars, period, dividend adjustment, and forced download for minute-level data.

Parameters:
- stock_code (required): string, e.g., "600000.SH"
- count (optional, default -1): integer; -1 means all available bars within the time range
- start_time (optional): string; datetime string accepted by underlying service; commonly "YYYYMMDD" or timestamp
- end_time (optional): string; same format as start_time
- download (optional, default False): boolean; forces historical data download when True; automatically enabled for minute periods if not set
- period (optional, default "1d"): string; supported values include "1d", "1m", "5m"
- dividend_type (optional, default "front"): string; supports "front", "back", and other values understood by the underlying service

Response:
- On success: JSON object containing:
  - stock_code: string
  - bars: array of bar objects with fields such as time, open, high, low, close, volume, amount, settle, open_interest

Notes:
- For minute-level periods ("1m", "5m"), historical data may be downloaded automatically if not already present.
- If no data is found for the requested stock/code/timeframe, the response will contain an empty bars list.

Error handling:
- 429 Too Many Requests: too many concurrent requests beyond configured limit
- 504 Gateway Timeout: operation or API request timed out
- 503 Service Unavailable: underlying QMT not connected or unavailable
- 500 Internal Server Error: unexpected errors during processing

Request examples:
- Get last 5 daily bars for 600000.SH:
  - GET /api/v1/market_data?stock_code=600000.SH&count=5&period=1d
- Get minute bars between two dates with front-adjusted prices:
  - GET /api/v1/market_data?stock_code=600000.SH&period=1m&start_time=20250101&end_time=20250131&dividend_type=front
- Force download then query:
  - GET /api/v1/market_data?stock_code=600000.SH&period=1m&download=true

Implementation references:
- Router definition and parameter mapping
- Service method transforming raw data into bars
- Concurrency and timeout wrappers

**Section sources**
- [api.py:144-159](file://src/qmt_bridge/app/routers/api.py#L144-L159)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)

### Endpoint: GET /api/v1/tick
Purpose:
- Retrieve the latest tick snapshot for a specified stock code.

Parameters:
- stock_code (required): string, e.g., "600000.SH"

Response:
- On success: JSON object representing the latest tick fields returned by the underlying service for the given stock code. If no data is available, an empty object may be returned.

Error handling:
- Same error mapping as other endpoints via the shared wrapper (429, 504, 503, 500).

Request example:
- GET /api/v1/tick?stock_code=600000.SH

Implementation references:
- Router definition
- Service method retrieving full tick for a single stock

**Section sources**
- [api.py:162-166](file://src/qmt_bridge/app/routers/api.py#L162-L166)
- [qmt_handler.py:252-263](file://src/qmt_bridge/app/services/qmt_handler.py#L252-L263)

### Request/Response Flow Diagrams

#### Market Data Flow
```mermaid
flowchart TD
Start(["GET /api/v1/market_data"]) --> Validate["Validate parameters"]
Validate --> CheckPeriod{"period in ['1m','5m']?"}
CheckPeriod --> |Yes| MaybeDownload["If download=False, auto-enable download"]
CheckPeriod --> |No| CallXT["Call xtdata.get_market_data"]
MaybeDownload --> Download["Call download_history_data if needed"]
Download --> CallXT
CallXT --> Transform["Transform DataFrame-like fields to bars"]
Transform --> Return["Return {stock_code, bars}"]
```

**Diagram sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

#### Tick Flow
```mermaid
sequenceDiagram
participant C as "Client"
participant R as "Router"
participant S as "QMTService"
participant X as "xtdata"
C->>R : GET /api/v1/tick?stock_code=...
R->>S : get_tick_data(stock_code)
S->>X : get_full_tick([stock_code])
X-->>S : tick dict or empty
S-->>R : tick dict or {}
R-->>C : 200 OK with tick
```

**Diagram sources**
- [api.py:162-166](file://src/qmt_bridge/app/routers/api.py#L162-L166)
- [qmt_handler.py:252-263](file://src/qmt_bridge/app/services/qmt_handler.py#L252-L263)

## Dependency Analysis
- Router depends on configuration for timeouts and concurrency limits.
- Router delegates to QMTService for all data retrieval.
- QMTService uses xtquant.xtdata for market data and tick retrieval.
- Application startup initializes QMTService and mounts routers under /api/v1.

```mermaid
graph LR
Main["main.py<br/>app + lifespan"] --> Router["routers/api.py"]
Router --> Handler["services/qmt_handler.py"]
Router --> Config["core/config.py"]
Handler --> XT["xtdata (xtquant)"]
```

**Diagram sources**
- [main.py:62-67](file://src/qmt_bridge/main.py#L62-L67)
- [api.py:144-166](file://src/qmt_bridge/app/routers/api.py#L144-L166)
- [qmt_handler.py:168-263](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L263)
- [config.py:107-137](file://src/qmt_bridge/app/core/config.py#L107-L137)

**Section sources**
- [main.py:62-67](file://src/qmt_bridge/main.py#L62-L67)
- [api.py:144-166](file://src/qmt_bridge/app/routers/api.py#L144-L166)
- [qmt_handler.py:168-263](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L263)
- [config.py:107-137](file://src/qmt_bridge/app/core/config.py#L107-L137)

## Performance Considerations
- Concurrency control: A global semaphore limits concurrent requests to protect the underlying QMT terminal. Excess requests receive 429 responses. Tune MAX_CONCURRENT_REQUESTS based on your environment.
- Timeouts:
  - Per-operation timeout protects individual QMT calls.
  - Per-API timeout caps total request duration.
  - Startup connection timeout prevents hanging on QMT connect.
- Minute-level data:
  - Historical download may be triggered automatically for minute periods. Consider pre-downloading using the dedicated endpoint to reduce latency on first queries.
- High-frequency polling:
  - Use reasonable intervals (e.g., seconds for ticks, minutes for intraday bars).
  - Batch where possible (use batch endpoints for multiple stocks).
  - Cache results client-side when appropriate.
  - Monitor response headers like X-Response-Time-ms to detect slow endpoints.

Operational tips:
- Adjust settings via environment variables for HOST, PORT, timeouts, and concurrency limits.
- Use health checks to verify connectivity before issuing heavy workloads.

**Section sources**
- [api.py:31-52](file://src/qmt_bridge/app/routers/api.py#L31-L52)
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)
- [config.py:107-137](file://src/qmt_bridge/app/core/config.py#L107-L137)
- [main.py:44-59](file://src/qmt_bridge/main.py#L44-L59)

## Troubleshooting Guide
Common issues and resolutions:
- Invalid or unknown stock_code:
  - Behavior: The service may return an empty bars list for market data or an empty tick object. Verify the stock code format (e.g., "600000.SH").
  - Resolution: Confirm instrument details via instrument endpoint or sector listings.
- Connection timeout or unavailable:
  - Symptoms: 504 (operation/API timeout) or 503 (not connected/unavailable).
  - Resolution: Check QMT service health, ensure MINI_QMT_PATH and ACCOUNT_ID are correct, and review logs for connection errors.
- Too many concurrent requests:
  - Symptom: 429 responses.
  - Resolution: Reduce polling frequency or increase MAX_CONCURRENT_REQUESTS cautiously while monitoring system capacity.
- Missing minute-level data:
  - Symptom: Empty bars for minute periods.
  - Resolution: Ensure download is enabled or pre-download history using the dedicated download endpoint.

Health check:
- Use /health to confirm service status and QMT connectivity.

**Section sources**
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

## Conclusion
The QMT Bridge exposes straightforward REST endpoints for real-time quotes:
- GET /api/v1/market_data for K-line bars with flexible filtering and automatic minute-level data download.
- GET /api/v1/tick for the latest tick snapshot.

Robust error handling, configurable timeouts, and concurrency controls make these endpoints suitable for both dashboard displays and algorithmic trading systems. For high-frequency use cases, combine caching, batching, and careful polling intervals to maintain responsiveness and stability.

## Appendices

### Practical Usage Examples

Dashboards:
- Poll ticks at moderate intervals (e.g., every 1–5 seconds) for live price updates.
- Use market_data with period="1d" and small counts for recent daily context.
- Pre-download minute data for intraday charts to avoid cold-start delays.

Algorithmic trading systems:
- Use market_data with specific time windows and dividend adjustments for backtesting signals.
- Combine tick snapshots with order/trade events from WebSocket for execution feedback.
- Implement retry/backoff logic on 429/504 responses.

SDK reference:
- See example usage for market data and tick retrieval patterns.

**Section sources**
- [client_usage.py:53-104](file://examples/client_usage.py#L53-L104)
- [reference.md:75-124](file://docs/api/reference.md#L75-L124)