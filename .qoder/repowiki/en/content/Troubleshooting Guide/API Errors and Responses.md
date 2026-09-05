# API Errors and Responses

<cite>
**Referenced Files in This Document**
- [main.py](file://src/qmt_bridge/main.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [reference.md](file://docs/api/reference.md)
- [test_production_contract.py](file://tests/test_production_contract.py)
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
This document explains how the QMT Bridge handles errors and parses responses across all REST endpoints. It covers HTTP status codes, error response formats, validation failures, request parsing issues, data serialization problems, rate limiting, concurrent request limits, timeouts, and error propagation from QMT operations through the API layer. It also provides examples of common error responses with causes and solutions, plus debugging techniques for malformed requests, invalid parameters, and unexpected response formats.

## Project Structure
The error handling spans three layers:
- API Router: defines endpoints, validates inputs, enforces concurrency limits, maps exceptions to HTTP status codes, and wraps QMT calls with timeouts.
- Service Layer: encapsulates QMT/xtquant interactions, performs data transformation (e.g., DataFrame to JSON), and raises domain-specific runtime errors when underlying systems are unavailable or disconnected.
- Configuration and Lifecycle: sets timeouts, logging, and startup/shutdown behavior that influence error scenarios like connection timeouts.

```mermaid
graph TB
Client["Client"]
FastAPI["FastAPI App<br/>/health, /api/v1/*"]
Router["API Router<br/>/orders, /assets, /market_data, ..."]
Service["QMTService<br/>submit_order, get_assets, ..."]
QMT["QMT/xtquant"]
Config["Settings<br/>timeouts, flags"]
Client --> FastAPI
FastAPI --> Router
Router --> Service
Service --> QMT
Router --> Config
FastAPI --> Config
```

**Diagram sources**
- [main.py:62-67](file://src/qmt_bridge/main.py#L62-L67)
- [api.py:102-377](file://src/qmt_bridge/app/routers/api.py#L102-L377)
- [qmt_handler.py:35-759](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L759)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

**Section sources**
- [main.py:30-103](file://src/qmt_bridge/main.py#L30-L103)
- [api.py:15-101](file://src/qmt_bridge/app/routers/api.py#L15-L101)
- [qmt_handler.py:14-75](file://src/qmt_bridge/app/services/qmt_handler.py#L14-L75)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

## Core Components
- Concurrency limiter: a semaphore protects the system from overload by quickly rejecting excess concurrent requests with 429 Too Many Requests.
- Unified call wrapper: wraps each QMT operation with per-operation timeout and overall API timeout, mapping specific exceptions to appropriate HTTP status codes.
- Request/response models: Pydantic models validate incoming payloads; schema mismatches produce 422 Unprocessable Entity.
- Health endpoint: exposes service readiness including QMT connectivity.

Key behaviors:
- Rate limiting/concurrency: returns 429 when the semaphore cannot be acquired within a short window.
- Timeouts: returns 504 for both QMT operation and API-level timeouts.
- Disconnected/unavailable: returns 503 when QMT is not connected or queries return None.
- Validation: returns 422 for invalid parameters (e.g., trading calendar market/date range).
- Trading guard: returns 403 if trading is disabled via configuration.

**Section sources**
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [api.py:105-257](file://src/qmt_bridge/app/routers/api.py#L105-L257)
- [api.py:284-349](file://src/qmt_bridge/app/routers/api.py#L284-L349)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [config.py:107-117](file://src/qmt_bridge/app/core/config.py#L107-L117)

## Architecture Overview
Error flow from client to response:

```mermaid
sequenceDiagram
participant C as "Client"
participant F as "FastAPI"
participant R as "Router"
participant S as "QMTService"
participant X as "QMT/xtquant"
C->>F : HTTP Request
F->>R : Route handler
R->>R : Validate params / body (Pydantic)
alt Invalid input
R-->>C : 422 Unprocessable Entity
end
R->>R : Acquire concurrency semaphore
alt Semaphore timeout
R-->>C : 429 Too Many Requests
end
R->>S : Call QMT method
S->>X : Underlying operation
alt Operation timeout
R-->>C : 504 Gateway Timeout
else Runtime error (not connected/unavailable)
R-->>C : 503 Service Unavailable
else Other exception
R-->>C : 500 Internal Server Error
else Success
R-->>C : 200 OK + JSON
end
```

**Diagram sources**
- [api.py:36-100](file://src/qmt_bridge/app/routers/api.py#L36-L100)
- [api.py:105-257](file://src/qmt_bridge/app/routers/api.py#L105-L257)
- [qmt_handler.py:102-166](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L166)

**Section sources**
- [api.py:36-100](file://src/qmt_bridge/app/routers/api.py#L36-L100)
- [qmt_handler.py:102-166](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L166)

## Detailed Component Analysis

### HTTP Status Codes and When They Occur
- 200 OK: Successful responses for read/write endpoints returning valid data.
- 400 Bad Request: Order submission failed (order_id is -1 or None).
- 403 Forbidden: Trading disabled via configuration flag.
- 404 Not Found: Cancel order not found or cannot be cancelled.
- 422 Unprocessable Entity: Parameter validation failures (e.g., invalid market code, malformed dates, date range violations).
- 429 Too Many Requests: Concurrent request limit exceeded (semaphore acquisition timeout).
- 503 Service Unavailable: QMT not connected or query returned None.
- 504 Gateway Timeout: QMT operation timeout or API request timeout.
- 500 Internal Server Error: Unexpected runtime errors or unhandled exceptions.

These mappings are enforced centrally in the API router’s call wrappers and per-endpoint logic.

**Section sources**
- [api.py:36-100](file://src/qmt_bridge/app/routers/api.py#L36-L100)
- [api.py:105-257](file://src/qmt_bridge/app/routers/api.py#L105-L257)
- [api.py:284-349](file://src/qmt_bridge/app/routers/api.py#L284-L349)

### Request Parsing and Validation Failures
- Body schema validation: POST endpoints using Pydantic models enforce required fields and types. Mismatches result in 422.
- Query parameter validation: Endpoints like trading calendar validate allowed values and date formats, raising 422 on failure.
- Direction and enums: Direction enum ensures only accepted values are used; invalid values cause 422 at the router level.

Common causes:
- Missing required fields in request bodies.
- Wrong types (e.g., string instead of int).
- Invalid enum values.
- Malformed date strings or out-of-range date ranges.

**Section sources**
- [models.py:43-57](file://src/qmt_bridge/app/schemas/models.py#L43-L57)
- [api.py:192-239](file://src/qmt_bridge/app/routers/api.py#L192-L239)
- [reference.md:225-240](file://docs/api/reference.md#L225-L240)

### Data Serialization Problems
- Market data transformations: The service converts xtdata DataFrame-like structures into JSON-friendly lists/dicts. If time series data is missing or stock codes are absent, endpoints may return empty arrays or minimal payloads rather than failing.
- Financial and dividend data: DataFrames are converted to columns/rows/count structures to ensure JSON serializability. Empty results are normalized to consistent shapes.

Debugging tips:
- Check logs for debug messages indicating missing time fields or stock index entries.
- Ensure requested periods have been downloaded (minute bars auto-enable download; explicit download endpoint available).

**Section sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)
- [qmt_handler.py:360-403](file://src/qmt_bridge/app/services/qmt_handler.py#L360-L403)

### Error Propagation from QMT Operations
- Disconnected state: Methods raise RuntimeError("QMT not connected"), which the router maps to 503.
- Query unavailable: If underlying queries return None, methods raise RuntimeError("... unavailable"), mapped to 503.
- Callbacks: Order/cancel errors and disconnections are pushed to an event queue for WebSocket clients; they do not change HTTP status but inform real-time consumers.

Propagation path:
- Service raises RuntimeError -> Router catches and maps to 503 -> Client receives 503 with detail message.

**Section sources**
- [qmt_handler.py:102-166](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L166)
- [api.py:75-100](file://src/qmt_bridge/app/routers/api.py#L75-L100)
- [qmt_handler.py:560-615](file://src/qmt_bridge/app/services/qmt_handler.py#L560-L615)

### Rate Limiting and Concurrent Request Limits
- A global asyncio.Semaphore limits concurrent requests to protect the Windows VM and QMT terminal.
- Acquisition timeout is very short; if not acquired, the router immediately returns 429 with a clear detail message.
- Clients should implement exponential backoff and retry on 429.

Operational guidance:
- Tune MAX_CONCURRENT_REQUESTS based on environment capacity.
- Monitor X-Response-Time-ms header to detect slow paths contributing to contention.

**Section sources**
- [api.py:31-53](file://src/qmt_bridge/app/routers/api.py#L31-L53)
- [config.py:135-137](file://src/qmt_bridge/app/core/config.py#L135-L137)

### Timeout Scenarios
- Per-operation timeout: Each QMT call is wrapped with a short timeout; exceeding it yields 504.
- API-level timeout: The entire request lifecycle is bounded by an overall timeout; exceeding it yields 504.
- Startup connection timeout: During application lifespan, QMT connection attempts are bounded; failures log errors but allow the API to start.

Recommendations:
- Adjust QMT_OPERATION_TIMEOUT and API_REQUEST_TIMEOUT according to expected latency.
- Use health checks to verify connectivity before issuing heavy workloads.

**Section sources**
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)
- [main.py:44-59](file://src/qmt_bridge/main.py#L44-L59)
- [config.py:107-117](file://src/qmt_bridge/app/core/config.py#L107-L117)

### Endpoint-Specific Error Handling

#### Orders
- POST /orders: Validates OrderRequest; returns 400 if submission fails; 403 if trading disabled; 503 if QMT unavailable; 504 on timeout; 429 on concurrency limit.
- DELETE /orders/{order_id}: Returns 404 if order not found or cannot be cancelled; otherwise success payload.
- GET /orders: Returns orders list; 503/504/429 possible depending on backend state.

**Section sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [api.py:242-257](file://src/qmt_bridge/app/routers/api.py#L242-L257)

#### Assets and Positions
- GET /assets: Normalizes asset fields; returns 503 if assets query unavailable; 504 on timeout; 429 on concurrency limit.
- GET /positions: Returns positions list; 503/504/429 possible.

**Section sources**
- [api.py:120-141](file://src/qmt_bridge/app/routers/api.py#L120-L141)

#### Market Data
- GET /market_data: Handles minute bar download automatically; returns empty bars if no data; 504/429 possible.
- GET /tick: Returns latest tick or empty dict; 504/429 possible.
- POST /market_data/batch: Converts batch results to JSON-friendly structure; 504/429 possible.
- POST /data/download: Triggers history download; 504/429 possible.

**Section sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)
- [api.py:144-166](file://src/qmt_bridge/app/routers/api.py#L144-L166)
- [api.py:315-349](file://src/qmt_bridge/app/routers/api.py#L315-L349)

#### Calendar and Instruments
- GET /trading_calendar: Validates market and date parameters; returns 422 on invalid inputs; 504/429 possible.
- GET /instrument: Returns instrument details; 504/429 possible.

**Section sources**
- [api.py:192-239](file://src/qmt_bridge/app/routers/api.py#L192-L239)
- [api.py:185-189](file://src/qmt_bridge/app/routers/api.py#L185-L189)

#### Extended Data
- GET /financial, GET /dividends: Normalize DataFrame outputs to JSON; 504/429 possible.
- POST /subscribe/whole_quote: Validates body; 422 on mismatch; 504/429 possible.

**Section sources**
- [qmt_handler.py:360-403](file://src/qmt_bridge/app/services/qmt_handler.py#L360-L403)
- [api.py:270-295](file://src/qmt_bridge/app/routers/api.py#L270-L295)

### WebSocket Events and Error Propagation
- Events include ORDER_UPDATE, TRADE_REPORT, ERROR, INFO.
- On disconnect, the service pushes an error event and starts reconnection; clients can observe these events over WebSocket.
- Reconnection attempts push INFO events and sync missed orders/trades after reconnect.

**Section sources**
- [qmt_handler.py:488-615](file://src/qmt_bridge/app/services/qmt_handler.py#L488-L615)
- [qmt_handler.py:617-755](file://src/qmt_bridge/app/services/qmt_handler.py#L617-L755)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

## Dependency Analysis
The error handling depends on:
- FastAPI routing and middleware for trace headers and timing.
- Pydantic models for request validation.
- Settings for timeouts and feature flags.
- QMTService for domain errors and data normalization.

```mermaid
graph LR
Models["Models<br/>OrderRequest, Direction"]
Router["Router<br/>_call_api, _call_qmt"]
Service["QMTService<br/>RuntimeErrors, data transforms"]
Config["Settings<br/>timeouts, flags"]
Main["Main<br/>lifespan, /health"]
Models --> Router
Router --> Service
Router --> Config
Main --> Config
Main --> Router
```

**Diagram sources**
- [models.py:43-57](file://src/qmt_bridge/app/schemas/models.py#L43-L57)
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)
- [qmt_handler.py:102-166](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L166)
- [config.py:107-117](file://src/qmt_bridge/app/core/config.py#L107-L117)
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)

**Section sources**
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)
- [qmt_handler.py:102-166](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L166)
- [config.py:107-117](file://src/qmt_bridge/app/core/config.py#L107-L117)
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)

## Performance Considerations
- Concurrency control prevents overload but can increase latency under load; monitor 429 rates and adjust MAX_CONCURRENT_REQUESTS accordingly.
- Timeouts protect against hanging QMT operations; tune QMT_OPERATION_TIMEOUT and API_REQUEST_TIMEOUT based on observed latencies.
- Market data downloads can be expensive; use the dedicated download endpoint to pre-warm caches and avoid long-running requests during peak times.
- Use X-Response-Time-ms to identify slow endpoints and optimize downstream calls.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide

### Common Error Responses, Causes, and Solutions
- 400 Bad Request: Order submission failed. Cause: QMT returned -1 or None. Solution: Verify order parameters and account permissions; retry with corrected values.
- 403 Forbidden: Trading disabled. Cause: TRADING_ENABLED=False. Solution: Enable trading in configuration for environments where it is allowed.
- 404 Not Found: Cancel order not found or cannot be cancelled. Cause: Order already filled or does not exist. Solution: Check order status before canceling.
- 422 Unprocessable Entity: Invalid parameters. Cause: Wrong market code, malformed dates, or invalid date ranges. Solution: Use SH/SZ markets and YYYYMMDD dates with start <= end.
- 429 Too Many Requests: Concurrent limit exceeded. Cause: Too many simultaneous requests. Solution: Implement retries with backoff; reduce concurrency.
- 503 Service Unavailable: QMT not connected or query unavailable. Cause: Disconnected or underlying system down. Solution: Wait for reconnection; check health endpoint.
- 504 Gateway Timeout: Operation or API timeout. Cause: Slow QMT or network issues. Solution: Increase timeouts; investigate QMT performance; retry with backoff.
- 500 Internal Server Error: Unexpected exception. Cause: Unhandled error in QMT call. Solution: Inspect server logs; report issue with trace ID.

**Section sources**
- [api.py:105-257](file://src/qmt_bridge/app/routers/api.py#L105-L257)
- [api.py:284-349](file://src/qmt_bridge/app/routers/api.py#L284-L349)
- [reference.md:225-240](file://docs/api/reference.md#L225-L240)

### Debugging Techniques
- Use X-Trace-Id header to correlate logs across components.
- Inspect server logs for debug messages about missing time fields or stock index entries in market data.
- Validate request payloads against Pydantic models; fix schema mismatches to avoid 422.
- For calendar endpoint, ensure market is uppercase and dates are 8-digit strings; verify start_time <= end_time.
- For WebSocket, listen for ERROR/INFO events to track disconnections and reconnections.

**Section sources**
- [main.py:70-86](file://src/qmt_bridge/main.py#L70-L86)
- [qmt_handler.py:224-231](file://src/qmt_bridge/app/services/qmt_handler.py#L224-L231)
- [qmt_handler.py:446-451](file://src/qmt_bridge/app/services/qmt_handler.py#L446-L451)
- [api.py:192-239](file://src/qmt_bridge/app/routers/api.py#L192-L239)
- [qmt_handler.py:605-615](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L615)

### Validation Failure Flow
```mermaid
flowchart TD
Start(["Request Received"]) --> Parse["Parse Body/Query Params"]
Parse --> Valid{"Valid?"}
Valid --> |No| Return422["Return 422 Unprocessable Entity"]
Valid --> |Yes| CheckTrading{"Trading Enabled?"}
CheckTrading --> |No| Return403["Return 403 Forbidden"]
CheckTrading --> |Yes| AcquireSem["Acquire Concurrency Semaphore"]
AcquireSem --> SemOK{"Acquired?"}
SemOK --> |No| Return429["Return 429 Too Many Requests"]
SemOK --> |Yes| CallQMT["Call QMT Service"]
CallQMT --> QMTOk{"Success?"}
QMTOk --> |No| MapErr["Map Exception to HTTP Status"]
QMTOk --> |Yes| Return200["Return 200 OK"]
MapErr --> End(["Response Sent"])
Return422 --> End
Return403 --> End
Return429 --> End
Return200 --> End
```

**Diagram sources**
- [api.py:36-100](file://src/qmt_bridge/app/routers/api.py#L36-L100)
- [api.py:105-257](file://src/qmt_bridge/app/routers/api.py#L105-L257)

## Conclusion
The QMT Bridge implements robust error handling across its API layer, service layer, and configuration. It standardizes HTTP status codes, validates inputs rigorously, protects against overload and timeouts, and propagates QMT errors clearly to clients. By following the troubleshooting guidance and leveraging tracing and logs, operators can diagnose and resolve issues efficiently while maintaining stability under load.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### API Error Reference Summary
- 200 OK: Successful responses.
- 400 Bad Request: Order submission failed.
- 403 Forbidden: Trading disabled.
- 404 Not Found: Cancel order not found.
- 422 Unprocessable Entity: Validation failures.
- 429 Too Many Requests: Concurrency limit exceeded.
- 503 Service Unavailable: QMT not connected or unavailable.
- 504 Gateway Timeout: Operation/API timeout.
- 500 Internal Server Error: Unexpected errors.

Response format:
- Success: Direct JSON payload.
- Trace ID: Provided via X-Trace-Id header.
- Errors: {"detail": "error description"}

**Section sources**
- [reference.md:225-240](file://docs/api/reference.md#L225-L240)