# Performance and Resource Issues

<cite>
**Referenced Files in This Document**
- [main.py](file://src/qmt_bridge/main.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [pyproject.toml](file://pyproject.toml)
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
This document focuses on performance optimization and resource management for the QMT Bridge service. It covers memory leak detection, CPU usage optimization, garbage collection tuning, slow API response identification, database-like query optimization (market data retrieval), WebSocket event processing delays, monitoring techniques for resource utilization and connection pooling efficiency, queue backpressure handling, configuration tuning for concurrency limits, timeouts, and retry policies, and profiling tools and techniques for trading operations and market data processing.

## Project Structure
The system is a FastAPI-based HTTP bridge to QMT/xtquant with:
- A main application entrypoint that manages lifecycle and middleware
- A centralized configuration module for environment-driven settings
- An API router layer enforcing concurrency limits, timeouts, and error mapping
- A core service layer wrapping QMT/xtquant calls and managing callbacks/events
- A Python SDK client with retries, timeouts, and WebSocket event listening
- Data models for request/response contracts

```mermaid
graph TB
Client["Client / Strategy"] --> Uvicorn["Uvicorn Server"]
Uvicorn --> FastAPI["FastAPI App"]
FastAPI --> Router["API Router"]
Router --> Service["QMTService (XtQuantTrader)"]
Service --> QMT["QMT Terminal / xtdata"]
Service --> Queue["Event Queue"]
Router --> WS["WebSocket Events"]
WS --> Queue
```

**Diagram sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [qmt_handler.py:35-93](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L93)
- [qmt_handler.py:488-534](file://src/qmt_bridge/app/services/qmt_handler.py#L488-L534)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

**Section sources**
- [main.py:1-121](file://src/qmt_bridge/main.py#L1-L121)
- [config.py:1-180](file://src/qmt_bridge/app/core/config.py#L1-L180)
- [api.py:1-377](file://src/qmt_bridge/app/routers/api.py#L1-L377)
- [qmt_handler.py:1-759](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L759)
- [sdk.py:1-476](file://src/qmt_bridge/sdk.py#L1-L476)
- [models.py:1-92](file://src/qmt_bridge/app/schemas/models.py#L1-L92)
- [pyproject.toml:1-69](file://pyproject.toml#L1-L69)

## Core Components
- Application lifecycle and middleware: startup/shutdown, trace headers, health endpoint
- Configuration: environment variables, validation, logging setup, concurrency limit
- API router: concurrency limiting via semaphore, operation and request timeouts, error mapping, WebSocket event polling
- QMT service: singletons, connection lifecycle, order/trade queries, market data retrieval, callback-to-queue eventing, reconnect logic
- SDK client: HTTP retries with exponential backoff, per-endpoint timeouts, WebSocket listener with heartbeat and reconnection

Key performance-related elements:
- Concurrency control via an asyncio.Semaphore configured by MAX_CONCURRENT_REQUESTS
- Timeouts at multiple layers: connect, operation, API request
- Retry policy in SDK with linear backoff; orders are not retried
- Event queue bridging synchronous QMT callbacks to asynchronous WebSocket consumers
- Market data download and DataFrame conversion paths that can be heavy

**Section sources**
- [main.py:30-103](file://src/qmt_bridge/main.py#L30-L103)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [qmt_handler.py:35-93](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L93)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:488-534](file://src/qmt_bridge/app/services/qmt_handler.py#L488-L534)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

## Architecture Overview
The request flow enforces layered protection:
- Middleware adds trace IDs and timing headers
- Router applies concurrency limits and timeouts
- Service executes blocking QMT calls in threads and returns results or events
- WebSocket endpoint polls a thread-safe queue for real-time updates

```mermaid
sequenceDiagram
participant C as "Client"
participant F as "FastAPI"
participant R as "Router"
participant S as "QMTService"
participant Q as "QMT/xtdata"
C->>F : HTTP Request
F->>F : Middleware (trace + timing)
F->>R : Route handler
R->>R : Acquire semaphore (MAX_CONCURRENT_REQUESTS)
alt Available
R->>S : Call method (e.g., get_market_data)
S->>Q : Blocking call (threaded)
Q-->>S : Result
S-->>R : Response
R-->>F : JSON
F-->>C : Response (with X-Response-Time-ms)
else Busy
R-->>F : 429 Too Many Requests
F-->>C : 429
end
```

**Diagram sources**
- [main.py:70-86](file://src/qmt_bridge/main.py#L70-L86)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

## Detailed Component Analysis

### Concurrency Control and Backpressure
- The router uses an asyncio.Semaphore set to MAX_CONCURRENT_REQUESTS to protect the underlying QMT terminal from overload.
- If the semaphore cannot be acquired within a short window, requests receive 429 responses, signaling clients to back off.
- This implements explicit backpressure: instead of queuing indefinitely, the system rejects excess load early.

Optimization notes:
- Tune MAX_CONCURRENT_REQUESTS based on VM resources and QMT stability.
- Monitor 429 rates to detect overload; adjust client-side retry/backoff accordingly.
- Consider exposing metrics for concurrent active requests and rejected requests.

**Section sources**
- [config.py:136-137](file://src/qmt_bridge/app/core/config.py#L136-L137)
- [api.py:31-52](file://src/qmt_bridge/app/routers/api.py#L31-L52)

### Timeouts and Retries
- Connect timeout: protects startup from hanging on QMT connection.
- Operation timeout: wraps each blocking QMT call to prevent long stalls.
- API request timeout: outer wrapper ensures total request time budget.
- SDK retries: linear backoff for non-order endpoints; orders are not retried to avoid duplicates.

Configuration points:
- QMT_CONNECT_TIMEOUT, QMT_OPERATION_TIMEOUT, API_REQUEST_TIMEOUT
- MAX_RETRY_ATTEMPTS, RETRY_DELAY

Recommendations:
- Set QMT_OPERATION_TIMEOUT conservatively to fail fast under load.
- Use API_REQUEST_TIMEOUT to bound end-to-end latency including downloads.
- Ensure client-side retry strategies align with server-side timeouts to avoid thundering herds.

**Section sources**
- [main.py:44-53](file://src/qmt_bridge/main.py#L44-L53)
- [api.py:55-101](file://src/qmt_bridge/app/routers/api.py#L55-L101)
- [config.py:107-117](file://src/qmt_bridge/app/core/config.py#L107-L117)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)

### WebSocket Event Processing Delays
- QMT callbacks push events into a thread-safe queue; the WebSocket endpoint polls using get_nowait() with a small sleep when empty.
- This simple polling avoids blocking but may introduce micro-delays under high event rates.

Potential improvements:
- Replace polling with an async queue or event-driven dispatch to reduce CPU wakeups and latency.
- Add backpressure to the queue (bounded size) to drop or signal overload when producers outpace consumers.
- Track queue depth and consumer lag metrics.

**Section sources**
- [qmt_handler.py:488-534](file://src/qmt_bridge/app/services/qmt_handler.py#L488-L534)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

### Market Data Retrieval and Query Optimization
- Single and batch market data methods download history when needed and convert DataFrame-style results to JSON-friendly structures.
- These operations can be CPU and memory intensive due to DataFrame creation and iteration.

Optimization opportunities:
- Cache frequently requested instruments or recent bars to reduce repeated downloads.
- Limit count and periods to minimize payload sizes.
- Stream or paginate large datasets where possible.
- Profile DataFrame conversions to identify hotspots; consider vectorized operations or incremental serialization.

**Section sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)
- [api.py:144-159](file://src/qmt_bridge/app/routers/api.py#L144-L159)
- [api.py:298-329](file://src/qmt_bridge/app/routers/api.py#L298-L329)

### Reconnect Logic and Resource Cleanup
- On disconnect, a background thread attempts periodic reconnection and resynchronizes missed orders/trades after success.
- Proper cleanup on stop prevents orphaned threads and stale connections.

Considerations:
- Ensure reconnect intervals and attempt counts are tuned to avoid excessive churn.
- Monitor reconnect frequency and sync volumes to detect instability.

**Section sources**
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)

### SDK Client Behavior and Backpressure Alignment
- The SDK enforces per-request timeouts and retries with linear backoff; orders are not retried to preserve idempotency.
- WebSocket listener uses heartbeat and graceful reconnection with minimal backoff.

Tuning tips:
- Align SDK max_retries and retry_delay with server-side timeouts to avoid cascading failures.
- For high-throughput strategies, consider multiple SDK instances with careful rate limiting.

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

## Dependency Analysis
The runtime dependencies include FastAPI/Uvicorn for the server, aiohttp for the SDK, and optional pandas/numpy for market data processing.

```mermaid
graph LR
A["FastAPI/Uvicorn"] --> B["API Router"]
B --> C["QMTService"]
C --> D["xtquant (QMT)"]
E["SDK (aiohttp)"] --> B
C --> F["pandas/numpy (optional)"]
```

**Diagram sources**
- [pyproject.toml:24-45](file://pyproject.toml#L24-L45)
- [api.py:15-27](file://src/qmt_bridge/app/routers/api.py#L15-L27)
- [qmt_handler.py:14-26](file://src/qmt_bridge/app/services/qmt_handler.py#L14-L26)
- [sdk.py:14-24](file://src/qmt_bridge/sdk.py#L14-L24)

**Section sources**
- [pyproject.toml:24-45](file://pyproject.toml#L24-L45)

## Performance Considerations

### Memory Leak Detection
- Avoid retaining large objects across requests; ensure temporary DataFrames are released promptly.
- Monitor heap growth over time using process-level tools; investigate spikes around market data downloads.
- Validate that reconnect logic does not accumulate references to old trader instances.

Practical steps:
- Use memory profilers to capture snapshots during heavy market data operations.
- Inspect sets used for deduplication (_pushed_order_ids, _pushed_trade_keys) for unbounded growth; consider bounded caches or TTLs.

[No sources needed since this section provides general guidance]

### CPU Usage Optimization
- Minimize work in hot paths: reduce unnecessary logging, avoid redundant downloads, and limit bar counts.
- Batch market data requests judiciously; prefer targeted fields and smaller windows.
- Profile DataFrame conversions to identify bottlenecks; consider streaming or chunked processing.

[No sources needed since this section provides general guidance]

### Garbage Collection Tuning
- Adjust GC thresholds if you observe frequent pauses during large data transformations.
- Prefer incremental processing for large payloads to reduce peak memory pressure.

[No sources needed since this section provides general guidance]

### Slow API Response Identification
- Use X-Trace-Id and X-Response-Time-ms headers to correlate requests and measure latency.
- Instrument endpoints to log durations and categorize slow responses by type (download vs. query).

**Section sources**
- [main.py:70-86](file://src/qmt_bridge/main.py#L70-L86)

### Database Query Optimization (Market Data)
- Pre-download historical data for frequently accessed instruments and periods.
- Use count and period parameters to constrain result sets.
- Cache instrument metadata and calendars to reduce repeated lookups.

**Section sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [api.py:144-159](file://src/qmt_bridge/app/routers/api.py#L144-L159)

### WebSocket Event Processing Delays
- Reduce polling overhead by switching to an async queue or event-driven model.
- Implement queue capacity limits to apply backpressure to producers.
- Track consumer lag and message throughput to detect bottlenecks.

**Section sources**
- [qmt_handler.py:488-534](file://src/qmt_bridge/app/services/qmt_handler.py#L488-L534)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

### Monitoring Techniques for Resource Utilization
- Expose metrics for:
  - Concurrent requests (active semaphore acquisitions)
  - Rejected requests (429 rate)
  - Timeout rates (operation and API timeouts)
  - WebSocket queue depth and consumer lag
  - Reconnect attempts and success rates
- Integrate with external monitoring systems to track CPU, memory, and disk I/O.

[No sources needed since this section provides general guidance]

### Connection Pooling Efficiency
- The SDK creates per-request sessions; consider session reuse for high-throughput clients to reduce overhead.
- Configure appropriate timeouts and keep-alive settings to balance responsiveness and resource usage.

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)

### Queue Backpressure Handling
- Enforce bounded queue sizes to prevent memory growth under producer bursts.
- Drop or signal overload when the queue is full; log warnings for dropped events.
- Provide a mechanism for consumers to indicate readiness or throttle producers.

[No sources needed since this section provides general guidance]

### Configuration Tuning
- MAX_CONCURRENT_REQUESTS: tune based on VM capacity and QMT stability; monitor 429 rates.
- Timeouts:
  - QMT_CONNECT_TIMEOUT: ensure startup completes reliably.
  - QMT_OPERATION_TIMEOUT: fail fast on slow operations.
  - API_REQUEST_TIMEOUT: cap end-to-end latency.
- Retry policies:
  - MAX_RETRY_ATTEMPTS and RETRY_DELAY: align with server timeouts; avoid amplifying load.
  - Orders are not retried to maintain idempotency.

**Section sources**
- [config.py:107-117](file://src/qmt_bridge/app/core/config.py#L107-L117)
- [config.py:136-137](file://src/qmt_bridge/app/core/config.py#L136-L137)
- [api.py:31-52](file://src/qmt_bridge/app/routers/api.py#L31-L52)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)

### Profiling Tools and Techniques
- Use Python profilers (e.g., cProfile, py-spy) to identify CPU hotspots in market data conversion and network calls.
- Capture memory profiles during heavy operations to detect leaks or excessive allocations.
- Correlate traces with X-Trace-Id to pinpoint slow endpoints and downstream delays.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and diagnostics:
- 429 Too Many Requests: indicates concurrency limit reached; increase MAX_CONCURRENT_REQUESTS or reduce client load.
- 504 Timeout errors: operation or API timeouts; tune QMT_OPERATION_TIMEOUT and API_REQUEST_TIMEOUT; investigate slow QMT responses.
- 503 Unavailable: QMT not connected; check startup logs and reconnect behavior.
- WebSocket delays: monitor queue depth and consumer lag; consider async queue replacement.
- Reconnect storms: review reconnect interval and attempt counts; ensure proper cleanup on stop.

Actionable checks:
- Verify environment variables for timeouts and concurrency limits.
- Inspect logs for error messages and reconnect attempts.
- Measure response times and failure rates across endpoints.

**Section sources**
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

## Conclusion
The QMT Bridge employs layered protections—concurrency limits, timeouts, and retries—to safeguard the QMT terminal and provide predictable performance. Key areas for improvement include optimizing market data retrieval, enhancing WebSocket event delivery with async queues, implementing robust backpressure, and adding comprehensive monitoring and profiling. Careful tuning of configuration parameters and disciplined client behavior will significantly improve stability and latency under load.

## Appendices

### Configuration Reference
- MAX_CONCURRENT_REQUESTS: controls concurrency limit via semaphore
- QMT_CONNECT_TIMEOUT: startup connection timeout
- QMT_OPERATION_TIMEOUT: per-operation timeout
- API_REQUEST_TIMEOUT: overall request timeout
- MAX_RETRY_ATTEMPTS, RETRY_DELAY: client-side retry strategy

**Section sources**
- [config.py:107-117](file://src/qmt_bridge/app/core/config.py#L107-L117)
- [config.py:136-137](file://src/qmt_bridge/app/core/config.py#L136-L137)