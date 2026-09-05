# Troubleshooting Guide

<cite>
**Referenced Files in This Document**
- [README.md](file://README.md)
- [main.py](file://src/qmt_bridge/main.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [requirements.txt](file://src/qmt_bridge/requirements.txt)
- [pyproject.toml](file://pyproject.toml)
- [verify_suite.py](file://tests/integration/verify_suite.py)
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
This guide provides systematic troubleshooting for the QMT Gate service, focusing on:
- Client-to-service connection issues (HTTP and WebSocket)
- QMT terminal integration problems
- Network connectivity and timeouts
- API error codes and response parsing failures
- Event processing delays and memory leaks
- Log analysis, performance bottleneck identification, and resource monitoring
- Platform-specific issues (Windows), Python environment problems, and dependency conflicts
- Escalation procedures for complex issues

The goal is to help you quickly isolate root causes and apply targeted fixes with minimal downtime.

## Project Structure
The system exposes a FastAPI HTTP/WebSocket gateway that wraps QMT/xtquant capabilities. The SDK provides an asynchronous client with retries and event streaming.

```mermaid
graph TB
subgraph "Client"
A["Business App"]
B["QMTClient SDK"]
end
subgraph "Service (FastAPI)"
C["main.py<br/>Lifespan & Health"]
D["api.py<br/>Routers & Concurrency Control"]
E["qmt_handler.py<br/>QMT Service & Callbacks"]
F["config.py<br/>Settings & Logging"]
end
subgraph "External"
G["QMT Terminal / xtquant"]
end
A --> B
B --> |HTTP/WS| C
C --> D
D --> E
E --> G
F --> C
F --> D
F --> E
```

**Diagram sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [api.py:31-102](file://src/qmt_bridge/app/routers/api.py#L31-L102)
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

**Section sources**
- [README.md:1-78](file://README.md#L1-L78)
- [main.py:1-121](file://src/qmt_bridge/main.py#L1-L121)
- [api.py:1-377](file://src/qmt_bridge/app/routers/api.py#L1-L377)
- [qmt_handler.py:1-759](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L759)
- [config.py:1-180](file://src/qmt_bridge/app/core/config.py#L1-L180)

## Core Components
- Service entrypoint and lifecycle management: starts QMT connection with timeout protection, adds trace headers, exposes health endpoint.
- API router layer: enforces concurrency limits, maps errors to HTTP status codes, applies operation and request timeouts.
- QMT adapter: manages connection lifecycle, order/trade queries, market data transformations, callback queueing, auto-reconnect and missed-data sync.
- Configuration center: loads .env, validates settings, sets up JSON file logging, prints masked configuration at startup.
- SDK client: async HTTP client with retry/backoff, WebSocket event listener with heartbeat and reconnect logic.

**Section sources**
- [main.py:30-103](file://src/qmt_bridge/main.py#L30-L103)
- [api.py:31-102](file://src/qmt_bridge/app/routers/api.py#L31-L102)
- [qmt_handler.py:35-101](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L101)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [sdk.py:62-137](file://src/qmt_bridge/sdk.py#L62-L137)

## Architecture Overview
End-to-end flow for a typical request and event stream:

```mermaid
sequenceDiagram
participant Client as "Client App"
participant SDK as "QMTClient SDK"
participant API as "FastAPI Router"
participant Svc as "QMTService"
participant QMT as "QMT/xtquant"
Client->>SDK : Call method (e.g., get_assets)
SDK->>API : HTTP GET /api/v1/assets
API->>API : Concurrency limit check
API->>Svc : _call_api(qmt_service.get_assets)
Svc->>QMT : query_stock_asset(account)
QMT-->>Svc : Asset object or None
Svc-->>API : Mapped result or raises RuntimeError
API-->>SDK : JSON response or HTTP error
SDK-->>Client : Parsed model or exception
Note over SDK,QMT : WebSocket events flow via queue from callbacks to clients
```

**Diagram sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [api.py:55-102](file://src/qmt_bridge/app/routers/api.py#L55-L102)
- [qmt_handler.py:129-140](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L140)

## Detailed Component Analysis

### Connection and Lifecycle Management
- Service startup uses a background thread to start QMT and connects with a configurable timeout. On failure, logs error and continues; shutdown stops QMT gracefully.
- Health endpoint reports whether QMT is connected.

Common symptoms and fixes:
- Service starts but health shows not connected:
  - Verify ACCOUNT_ID and MINI_QMT_PATH are set correctly.
  - Increase QMT_CONNECT_TIMEOUT if QMT takes long to initialize.
  - Check Windows VM headless mode and QMT process availability.

**Section sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [config.py:76-117](file://src/qmt_bridge/app/core/config.py#L76-L117)

### API Error Codes and Mapping
- 400: Order submission failed (invalid order_id or result).
- 403: Trading disabled (TRADING_ENABLED=False).
- 404: Order not found or cannot be cancelled.
- 422: Validation errors (e.g., invalid market or date format).
- 429: Too many concurrent requests (semaphore contention).
- 503: QMT unavailable or not connected.
- 504: Operation or API request timeout.
- 500: Internal server error (unexpected exceptions).

When diagnosing:
- Use X-Trace-Id and X-Response-Time-ms headers to correlate logs and identify slow endpoints.
- For 5xx responses, inspect QMT connection state and backend logs.

**Section sources**
- [api.py:105-249](file://src/qmt_bridge/app/routers/api.py#L105-L249)
- [api.py:252-349](file://src/qmt_bridge/app/routers/api.py#L252-L349)
- [api.py:35-102](file://src/qmt_bridge/app/routers/api.py#L35-L102)

### QMT Integration and Reconnection
- QMTService maintains a single connection, subscribes to account, and queues events from callbacks.
- Auto-reconnect runs in a background thread every 5 seconds until successful; after reconnection, it syncs missed orders and trades using push deduplication sets.

Symptoms and fixes:
- Frequent disconnects:
  - Inspect QMT terminal stability and network path.
  - Monitor reconnect attempts in logs; adjust QMT_OPERATION_TIMEOUT if operations hang.
- Missing events after reconnect:
  - Ensure SDK listens continuously; verify queue consumption latency.

**Section sources**
- [qmt_handler.py:76-101](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L101)
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)

### WebSocket Event Streaming
- Server-side endpoint polls a thread-safe queue and sends JSON events to clients.
- SDK’s listen_events uses a long-lived WebSocket with heartbeat and exponential backoff on reconnect.

Issues and remedies:
- No events received:
  - Confirm WebSocket URL and that service is running.
  - Check for Empty queue loops and ensure consumers keep up.
  - Validate SDK’s on_order_update/on_trade_report handlers are registered.
- High CPU or lag:
  - Reduce polling frequency or move to async queue patterns.
  - Offload heavy event processing to separate tasks.

**Section sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

### Market Data Transformations and Timeouts
- Single and batch market data methods transform DataFrame-like structures into JSON-friendly lists/dicts.
- Minute-level data may trigger downloads; ensure sufficient time and storage.

Problems and solutions:
- Empty bars or missing fields:
  - Verify stock_code exists in index; check download flags for intraday periods.
  - Increase API_REQUEST_TIMEOUT for large batches.
- Slow responses:
  - Use count and time ranges to limit payload size.
  - Prefer batch endpoints when querying multiple instruments.

**Section sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)
- [api.py:144-166](file://src/qmt_bridge/app/routers/api.py#L144-L166)

### SDK Retry and Timeout Behavior
- HTTP requests use aiohttp with total timeout; 5xx and network errors trigger linear backoff retries.
- Orders do not retry automatically to avoid duplicate submissions.

Diagnostics:
- If repeated 5xx occur, investigate server overload or QMT unavailability.
- Tune max_retries and retry_delay based on network reliability.

**Section sources**
- [sdk.py:28-60](file://src/qmt_bridge/sdk.py#L28-L60)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)

## Dependency Analysis
Key runtime dependencies include FastAPI, Uvicorn, aiohttp, Pydantic, pandas/numpy, and optional data I/O libraries. Misconfiguration or version conflicts can cause import errors or serialization issues.

Potential conflict areas:
- Missing or incompatible xtquant/xtdata modules lead to runtime ImportError or empty results.
- Pandas/numpy versions affect DataFrame conversion and JSON serialization.
- Websockets/aiohttp versions influence WebSocket stability.

Mitigation:
- Pin versions via requirements or uv.lock.
- Validate imports early in tests and CI.

**Section sources**
- [requirements.txt:1-15](file://src/qmt_bridge/requirements.txt#L1-L15)
- [pyproject.toml:24-45](file://pyproject.toml#L24-L45)

## Performance Considerations
- Concurrency limiter protects QMT terminal from overload; tune MAX_CONCURRENT_REQUESTS to match VM capacity.
- Operation and API timeouts prevent hanging threads; adjust QMT_OPERATION_TIMEOUT and API_REQUEST_TIMEOUT per workload.
- Batch endpoints reduce round-trips; prefer them for multi-instrument queries.
- WebSocket consumer should handle events asynchronously to avoid blocking the event loop.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide

### 1. Client Cannot Connect to QMT Gate Service (HTTP)
Symptoms:
- Connection refused, DNS resolution failure, or timeout.
- Health endpoint returns not connected.

Checklist:
- Verify host/port and base_url in SDK config.
- Ensure service is running and listening on expected interface.
- Check firewall and network policies between client and server.
- Confirm .env variables (ACCOUNT_ID, MINI_QMT_PATH) are set.

Actions:
- Start service and call health endpoint to validate reachability.
- Increase API_REQUEST_TIMEOUT if initial data fetches are slow.
- Review X-Trace-Id and X-Response-Time-ms headers for slow paths.

**Section sources**
- [sdk.py:69-90](file://src/qmt_bridge/sdk.py#L69-L90)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [config.py:76-117](file://src/qmt_bridge/app/core/config.py#L76-L117)

### 2. WebSocket Connection Issues
Symptoms:
- WebSocket fails to connect or drops frequently.
- Events delayed or missing.

Checklist:
- Confirm ws_url matches service address and port.
- Ensure heartbeat is enabled and network allows long-lived connections.
- Validate that server-side queue is being consumed promptly.

Actions:
- Use SDK’s listen_events with proper callbacks; monitor logs for “WebSocket Connected” and “connection closed”.
- If frequent disconnects, increase retry_delay and reduce event processing load.
- Investigate server-side queue backlog and consider moving to async queue patterns.

**Section sources**
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

### 3. QMT Terminal Integration Problems
Symptoms:
- Service starts but cannot place orders or retrieve data.
- Frequent disconnects and reconnect loops.

Checklist:
- Verify QMT terminal is installed and accessible at MINI_QMT_PATH.
- Ensure ACCOUNT_ID matches active trading account.
- Check TRADING_ENABLED flag for order endpoints.

Actions:
- Increase QMT_CONNECT_TIMEOUT and QMT_OPERATION_TIMEOUT if initialization or calls are slow.
- Monitor reconnect attempts and missed data sync logs.
- Validate xtquant imports and module availability.

**Section sources**
- [qmt_handler.py:76-101](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L101)
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)
- [config.py:76-117](file://src/qmt_bridge/app/core/config.py#L76-L117)

### 4. Network Connectivity and Timeouts
Symptoms:
- 504 errors on API calls.
- SDK retries exhaust without success.

Checklist:
- Measure network latency and packet loss between client and server.
- Check server resource utilization (CPU, memory, disk I/O).
- Validate timeout settings relative to workload.

Actions:
- Adjust API_REQUEST_TIMEOUT and QMT_OPERATION_TIMEOUT.
- Reduce concurrent requests or batch sizes.
- Implement client-side circuit breaker or fallback strategies.

**Section sources**
- [api.py:55-102](file://src/qmt_bridge/app/routers/api.py#L55-L102)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)

### 5. API Error Codes and Response Parsing Failures
Symptoms:
- Unexpected 4xx/5xx responses.
- JSON parse errors or malformed payloads.

Checklist:
- Inspect request parameters against schema (OrderRequest, etc.).
- Validate dates and markets for calendar endpoints.
- Check server logs for unhandled exceptions.

Actions:
- Use validation helpers in models to catch bad inputs early.
- For 5xx, correlate with QMT connection state and backend logs.
- Add structured logging around critical paths to capture payloads and errors.

**Section sources**
- [models.py:43-92](file://src/qmt_bridge/app/schemas/models.py#L43-L92)
- [api.py:105-249](file://src/qmt_bridge/app/routers/api.py#L105-L249)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)

### 6. Event Processing Delays and Memory Leaks
Symptoms:
- WebSocket events arrive late or stop.
- Memory usage grows over time.

Checklist:
- Ensure event handlers run asynchronously and do not block.
- Monitor queue size and consumer throughput.
- Check for retained references in custom handlers.

Actions:
- Move heavy processing to background tasks; keep handlers lightweight.
- Periodically flush or rotate logs and temporary buffers.
- Profile memory usage and identify growing collections.

**Section sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

### 7. Log Analysis Procedures
What to collect:
- Console output from Uvicorn and application logs.
- File-based JSON logs under LOG_DIR/service.log.
- Request trace IDs from response headers.

How to analyze:
- Filter by level (ERROR/WARNING) and logger name.
- Correlate requests using X-Trace-Id across components.
- Identify slow endpoints via X-Response-Time-ms and corresponding log entries.

**Section sources**
- [config.py:32-51](file://src/qmt_bridge/app/core/config.py#L32-L51)
- [config.py:124-133](file://src/qmt_bridge/app/core/config.py#L124-L133)
- [main.py:70-86](file://src/qmt_bridge/main.py#L70-L86)

### 8. Performance Bottleneck Identification
Indicators:
- High 429 rates (too many concurrent requests).
- Elevated 504 rates (operation/API timeouts).
- Long X-Response-Time-ms values.

Actions:
- Tune MAX_CONCURRENT_REQUESTS to match QMT terminal capacity.
- Optimize batch sizes and time ranges for market data.
- Separate read-heavy and write-heavy workloads; consider dedicated instances.

**Section sources**
- [api.py:31-52](file://src/qmt_bridge/app/routers/api.py#L31-L52)
- [api.py:55-102](file://src/qmt_bridge/app/routers/api.py#L55-L102)

### 9. Resource Utilization Monitoring
Monitor:
- CPU, memory, disk I/O on Windows VM hosting QMT.
- Process counts and handles for QMT terminal processes.
- Network bandwidth and latency.

Tools:
- Windows Task Manager, Performance Monitor, or third-party agents.
- Application metrics via logs and response headers.

[No sources needed since this section provides general guidance]

### 10. Platform-Specific Issues (Windows)
Common issues:
- QMT requires specific installation paths and user data directories.
- Headless VM environments may lack GUI dependencies.

Actions:
- Set MINI_QMT_PATH to correct userdata_mini directory.
- Ensure Windows services run under appropriate accounts with necessary permissions.
- Validate PATH and XTQUANT_PATH if xtquant is installed outside standard locations.

**Section sources**
- [config.py:76-117](file://src/qmt_bridge/app/core/config.py#L76-L117)

### 11. Python Environment and Dependency Conflicts
Symptoms:
- Import errors for xtquant/xtdata or pandas/numpy.
- Serialization issues with non-native types.

Actions:
- Use consistent Python version (>=3.11) and pinned dependencies.
- Install optional server dependencies when running the service.
- Validate imports in tests before deployment.

**Section sources**
- [requirements.txt:1-15](file://src/qmt_bridge/requirements.txt#L1-L15)
- [pyproject.toml:24-45](file://pyproject.toml#L24-L45)

### 12. Systematic Diagnostic Approach
Step-by-step:
1. Confirm service health and QMT connection via /health.
2. Reproduce issue with minimal request; capture X-Trace-Id.
3. Inspect logs for errors and timeouts; correlate with trace ID.
4. Validate input parameters against schemas.
5. Check concurrency limits and timeouts; adjust if necessary.
6. For WebSocket issues, verify event handler registration and queue consumption.
7. Run integration tests to validate endpoints and data flows.

**Section sources**
- [verify_suite.py:18-34](file://tests/integration/verify_suite.py#L18-L34)
- [verify_suite.py:38-80](file://tests/integration/verify_suite.py#L38-L80)

### 13. Escalation Procedures
When to escalate:
- Persistent 5xx errors despite retries and timeout adjustments.
- Frequent QMT disconnects affecting trading operations.
- Memory growth or performance degradation under load.

Escalation steps:
- Collect logs, traces, and metrics; package with reproduction steps.
- Isolate environment differences (Python version, dependencies, OS patches).
- Engage platform/QMT support with detailed diagnostics and timeline.

[No sources needed since this section summarizes escalation practices]

## Conclusion
Use this guide to systematically diagnose and resolve common issues across connection, integration, networking, and performance dimensions. Leverage health checks, structured logs, and SDK features like retries and event streaming to maintain reliable operations. When issues persist, follow the escalation procedure with comprehensive diagnostics to expedite resolution.

## Appendices

### A. Quick Reference: Common Endpoints and Status Codes
- GET /api/v1/assets -> 200 OK or 503 if QMT unavailable
- GET /api/v1/positions -> 200 OK or 503
- POST /api/v1/orders -> 200 OK, 400 bad request, 403 trading disabled
- DELETE /api/v1/orders/{order_id} -> 200 OK or 404 not found
- GET /api/v1/market_data -> 200 OK or 504 timeout
- GET /api/v1/ws/events -> WebSocket stream

**Section sources**
- [api.py:105-249](file://src/qmt_bridge/app/routers/api.py#L105-L249)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

### B. Example Usage Patterns
- Basic queries and market data retrieval via SDK examples.
- WebSocket event listening with callbacks for order updates and trade reports.

**Section sources**
- [client_usage.py:11-51](file://examples/client_usage.py#L11-L51)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)