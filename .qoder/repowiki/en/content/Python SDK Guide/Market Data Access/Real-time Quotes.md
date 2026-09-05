# Real-time Quotes

<cite>
**Referenced Files in This Document**
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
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
This document explains how to retrieve real-time quotes for individual stocks using the QMT Gate SDK’s get_tick() method. It covers parameter specifications, response structure, usage patterns for real-time monitoring, performance considerations for high-frequency updates, and integration with WebSocket event streams for continuous quote feeds. Practical examples include implementing a quote monitoring system, validating quote data, and optimizing request frequency to avoid rate limiting.

## Project Structure
The real-time quote retrieval spans three layers:
- Client SDK layer: exposes get_tick(code) to callers
- API router layer: maps HTTP GET /tick to service logic
- Service layer: calls xtdata.get_full_tick to fetch live tick data

```mermaid
graph TB
A["Client SDK<br/>QMTClient.get_tick(code)"] --> B["HTTP Router<br/>GET /tick"]
B --> C["Service Layer<br/>get_tick_data(stock_code)"]
C --> D["xtquant/xtdata<br/>get_full_tick([stock_code])"]
```

**Diagram sources**
- [sdk.py:228-235](file://src/qmt_bridge/sdk.py#L228-L235)
- [api.py:162-166](file://src/qmt_bridge/app/routers/api.py#L162-L166)
- [qmt_handler.py:252-263](file://src/qmt_bridge/app/services/qmt_handler.py#L252-L263)

**Section sources**
- [sdk.py:228-235](file://src/qmt_bridge/sdk.py#L228-L235)
- [api.py:162-166](file://src/qmt_bridge/app/routers/api.py#L162-L166)
- [qmt_handler.py:252-263](file://src/qmt_bridge/app/services/qmt_handler.py#L252-L263)

## Core Components
- QMTClient.get_tick(code): Builds a GET request to /tick with stock_code and returns the raw JSON payload from the server.
- GET /tick: Validates parameters via FastAPI, enforces concurrency limits and timeouts, and delegates to qmt_service.get_tick_data.
- QMTService.get_tick_data(stock_code): Calls xtdata.get_full_tick([stock_code]) and returns the tick dictionary for the requested stock or an empty dict if unavailable.

Key behaviors:
- The SDK does not parse the tick fields; it returns the server’s JSON as-is.
- The service returns the original field names from xtdata, enabling direct mapping to known tick fields like lastPrice, volume, bid/ask arrays, etc.
- Concurrency is limited by a semaphore to protect the underlying QMT environment; exceeding limits yields 429 Too Many Requests.

**Section sources**
- [sdk.py:228-235](file://src/qmt_bridge/sdk.py#L228-L235)
- [api.py:31-52](file://src/qmt_bridge/app/routers/api.py#L31-L52)
- [api.py:162-166](file://src/qmt_bridge/app/routers/api.py#L162-L166)
- [qmt_handler.py:252-263](file://src/qmt_bridge/app/services/qmt_handler.py#L252-L263)

## Architecture Overview
End-to-end flow for a single tick request:

```mermaid
sequenceDiagram
participant App as "Your Application"
participant SDK as "QMTClient"
participant API as "FastAPI Router"
participant Svc as "QMTService"
participant XT as "xtdata"
App->>SDK : get_tick(code)
SDK->>API : GET /tick?stock_code=code
API->>API : Concurrency limit & timeout
API->>Svc : get_tick_data(code)
Svc->>XT : get_full_tick([code])
XT-->>Svc : tick dict or {}
Svc-->>API : tick dict or {}
API-->>SDK : JSON body (tick or {})
SDK-->>App : Dict (raw tick)
```

**Diagram sources**
- [sdk.py:228-235](file://src/qmt_bridge/sdk.py#L228-L235)
- [api.py:31-52](file://src/qmt_bridge/app/routers/api.py#L31-L52)
- [api.py:162-166](file://src/qmt_bridge/app/routers/api.py#L162-L166)
- [qmt_handler.py:252-263](file://src/qmt_bridge/app/services/qmt_handler.py#L252-L263)

## Detailed Component Analysis

### get_tick() Method
- Purpose: Fetch the latest tick snapshot for a single stock code.
- Parameter:
  - code (str): Stock identifier, e.g., "600000.SH". Passed to the server as query parameter stock_code.
- Response:
  - Returns the raw JSON object from the server. When available, typical fields include price, volume, and bid/ask information. If no data is available, returns an empty dictionary.
- Error handling:
  - Non-200 responses raise a RuntimeError with the server payload.
  - Network errors and server 5xx are retried per client configuration.

Usage pattern:
- Call get_tick periodically or on demand for a specific stock.
- For high-frequency monitoring, prefer batching or streaming approaches where possible.

**Section sources**
- [sdk.py:228-235](file://src/qmt_bridge/sdk.py#L228-L235)
- [reference.md:91-93](file://docs/api/reference.md#L91-L93)

### Server Endpoint: GET /tick
- Path: /tick
- Query parameter: stock_code
- Behavior:
  - Enforces global concurrency limits and operation timeouts.
  - Delegates to qmt_service.get_tick_data(stock_code).
  - Returns the tick dictionary or empty dict if unavailable.

Error codes:
- 429 Too Many Requests when concurrent limit exceeded.
- 504 Gateway Timeout for slow operations.
- 503 Service Unavailable if QMT is not connected or queries are unavailable.
- 500 Internal Server Error for unexpected exceptions.

**Section sources**
- [api.py:31-52](file://src/qmt_bridge/app/routers/api.py#L31-L52)
- [api.py:162-166](file://src/qmt_bridge/app/routers/api.py#L162-L166)

### Service Layer: get_tick_data
- Implementation:
  - Calls xtdata.get_full_tick([stock_code]).
  - Extracts the tick for the requested stock and returns it directly.
  - Returns an empty dict if no tick data is found.

Notes:
- Field names match xtdata’s naming conventions, which typically include lastPrice, volume, bid arrays, ask arrays, and other market snapshot fields.

**Section sources**
- [qmt_handler.py:252-263](file://src/qmt_bridge/app/services/qmt_handler.py#L252-L263)

### Example Usage in Examples
- Demonstrates calling get_tick for a stock and accessing fields such as lastPrice and volume.
- Shows computing change percentage using lastPrice and lastClose when present.

**Section sources**
- [client_usage.py:78-88](file://examples/client_usage.py#L78-L88)

## Dependency Analysis
- Client SDK depends on aiohttp for HTTP requests and uses a retry mechanism for transient failures.
- Router depends on FastAPI and applies concurrency control and timeouts before invoking the service.
- Service depends on xtquant.xtdata for market data access.

```mermaid
graph LR
SDK["QMTClient (sdk.py)"] --> Router["FastAPI Router (api.py)"]
Router --> Service["QMTService (qmt_handler.py)"]
Service --> XT["xtdata (external)"]
```

**Diagram sources**
- [sdk.py:228-235](file://src/qmt_bridge/sdk.py#L228-L235)
- [api.py:162-166](file://src/qmt_bridge/app/routers/api.py#L162-L166)
- [qmt_handler.py:252-263](file://src/qmt_bridge/app/services/qmt_handler.py#L252-L263)

**Section sources**
- [sdk.py:228-235](file://src/qmt_bridge/sdk.py#L228-L235)
- [api.py:162-166](file://src/qmt_bridge/app/routers/api.py#L162-L166)
- [qmt_handler.py:252-263](file://src/qmt_bridge/app/services/qmt_handler.py#L252-L263)

## Performance Considerations
- Concurrency limits: The router uses a semaphore to cap concurrent requests. Exceeding the limit returns 429. Tune MAX_CONCURRENT_REQUESTS based on your environment capacity.
- Timeouts: Both operation-level and API-level timeouts protect against hangs. Adjust settings to balance responsiveness and reliability.
- Request frequency:
  - Avoid polling every millisecond; use reasonable intervals (e.g., hundreds of milliseconds to seconds) depending on strategy needs.
  - Prefer batch endpoints for multiple instruments when possible to reduce overhead.
- Backoff and retries:
  - The SDK implements linear backoff for retries on 5xx and network errors. Configure max_retries and retry_delay appropriately.
- Data size:
  - Tick payloads can be large; minimize processing per call and consider caching recent ticks locally if needed.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- Empty tick response:
  - Indicates no live data available for the stock at that moment. Validate the stock_code format and ensure the market is open and subscribed.
- 429 Too Many Requests:
  - Reduce request frequency or increase MAX_CONCURRENT_REQUESTS cautiously. Implement exponential backoff on clients.
- 503 Service Unavailable:
  - QMT may be disconnected or queries unavailable. Check service health and restart if necessary.
- 504 Gateway Timeout:
  - Underlying QMT operation took too long. Investigate network latency or QMT terminal performance.
- Validation errors:
  - Ensure stock_code is correctly formatted and matches supported markets.

Operational tips:
- Log request IDs and timestamps to correlate client calls with server-side events.
- Use health checks (/health) to verify service availability before heavy workloads.

**Section sources**
- [api.py:31-52](file://src/qmt_bridge/app/routers/api.py#L31-L52)
- [api.py:162-166](file://src/qmt_bridge/app/routers/api.py#L162-L166)
- [reference.md:225-239](file://docs/api/reference.md#L225-L239)

## Conclusion
The get_tick() method provides a straightforward way to fetch the latest tick snapshot for a single stock through the QMT Bridge SDK. By understanding the parameter contract, response shape, and server-side constraints, you can build robust real-time monitoring systems. Combine periodic polling with WebSocket event streams for comprehensive coverage, and apply rate-limiting-aware strategies to maintain stability under load.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Real-time Monitoring Patterns
- Polling loop:
  - Use a timer or async scheduler to call get_tick at fixed intervals.
  - Apply jitter to avoid synchronized bursts across multiple clients.
- Event-driven enhancement:
  - Subscribe to WebSocket events for order/trade updates while using get_tick for price snapshots.
- Data validation:
  - Verify presence of key fields like lastPrice and volume before acting on tick data.
  - Handle missing or zero values gracefully.

```mermaid
flowchart TD
Start(["Start Monitor"]) --> Loop["Loop: call get_tick(code)"]
Loop --> Validate{"Fields valid?"}
Validate --> |Yes| Process["Process price/volume/bid-ask"]
Validate --> |No| Wait["Wait and retry next interval"]
Process --> Decide{"Signal triggered?"}
Decide --> |Yes| Act["Execute action (e.g., alert/order)"]
Decide --> |No| Next["Next interval"]
Act --> Next
Wait --> Next
Next --> Loop
```

[No sources needed since this diagram shows conceptual workflow, not actual code structure]

### WebSocket Integration for Continuous Feeds
- Use listen_events() to receive ORDER_UPDATE and TRADE_REPORT events.
- Combine with get_tick() for price snapshots when needed.
- Manage connection lifecycle and reconnection automatically handled by the SDK.

**Section sources**
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)

### Rate Limiting and Optimization Checklist
- Set appropriate MAX_CONCURRENT_REQUESTS on the server side.
- Implement client-side backoff and jitter.
- Batch requests where possible using batch endpoints.
- Cache recent ticks locally to reduce repeated calls.
- Monitor 429 responses and adjust frequency accordingly.

[No sources needed since this section provides general guidance]