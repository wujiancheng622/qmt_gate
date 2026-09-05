# Debugging Tools and Techniques

<cite>
**Referenced Files in This Document**
- [main.py](file://src/qmt_bridge/main.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [client_usage.py](file://examples/client_usage.py)
- [conftest.py](file://tests/conftest.py)
- [verify_suite.py](file://tests/integration/verify_suite.py)
- [test_production_contract.py](file://tests/test_production_contract.py)
- [reference.md](file://docs/api/reference.md)
- [sdk_guide.md](file://docs/guides/sdk_guide.md)
- [README.md](file://README.md)
- [run.ps1](file://run.ps1)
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
This document explains how to debug, monitor, and troubleshoot the QMT Gate ecosystem. It covers logging configuration and structured JSON logs, log level adjustment, API testing utilities, WebSocket connection monitoring, real-time event inspection, test framework usage with mock strategies, integration testing approaches, profiling and performance analysis guidance, memory and connection pool monitoring considerations, and step-by-step guides for enabling debug modes and collecting diagnostics.

## Project Structure
The service is a FastAPI application that wraps QMT/xtquant capabilities into HTTP and WebSocket endpoints. The key layers are:
- Entry point and lifespan management
- Configuration and logging setup
- API routes with concurrency control and timeouts
- QMT adapter layer (service) handling connections, orders, market data, and callbacks
- SDK for clients to call REST and subscribe to events via WebSocket
- Tests for production contracts and integration verification

```mermaid
graph TB
Client["Client / SDK"] --> API["FastAPI Router<br/>/api/v1/*"]
API --> Service["QMTService<br/>Connection & Callbacks"]
Service --> QMT["xtquant / QMT"]
API --> Health["/health"]
API --> WS["WebSocket /ws/events"]
Config["Settings & Logging"] --> API
Config --> Service
```

**Diagram sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [api.py:31-102](file://src/qmt_bridge/app/routers/api.py#L31-L102)
- [qmt_handler.py:35-100](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L100)
- [config.py:32-133](file://src/qmt_bridge/app/core/config.py#L32-L133)

**Section sources**
- [main.py:1-121](file://src/qmt_bridge/main.py#L1-L121)
- [config.py:1-180](file://src/qmt_bridge/app/core/config.py#L1-L180)
- [api.py:1-377](file://src/qmt_bridge/app/routers/api.py#L1-L377)
- [qmt_handler.py:1-759](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L759)

## Core Components
- Application entrypoint and middleware: request tracing headers and health endpoint
- Settings and logging: environment-driven configuration, JSON file logging, log levels
- API router: concurrency limiting, timeout wrappers, error mapping, WebSocket event stream
- QMT service: single connection lifecycle, order/trade queries, market data, callbacks, reconnect logic
- SDK: async client with retries, WebSocket listener, typed models
- Tests: contract tests with mocks, integration suite against live service

Key debugging-related capabilities:
- Structured JSON logs to file for machine parsing
- Trace ID and response time headers per request
- Concurrency semaphore and operation/API timeouts
- Reconnect loop with missed data sync
- WebSocket event streaming for real-time inspection
- Test fixtures disabling file logs and setting safe defaults

**Section sources**
- [main.py:70-103](file://src/qmt_bridge/main.py#L70-L103)
- [config.py:32-157](file://src/qmt_bridge/app/core/config.py#L32-L157)
- [api.py:31-102](file://src/qmt_bridge/app/routers/api.py#L31-L102)
- [qmt_handler.py:76-100](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L100)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)

## Architecture Overview
The system exposes a stable HTTP API and a WebSocket event channel. Requests flow through middleware that adds trace IDs and timing, then route handlers enforce concurrency limits and timeouts before calling the QMT service. The service manages a single QMT connection, subscribes to account events, and pushes updates to an internal queue consumed by the WebSocket endpoint.

```mermaid
sequenceDiagram
participant C as "Client"
participant F as "FastAPI App"
participant M as "Middleware"
participant R as "Router"
participant S as "QMTService"
participant Q as "QMT/xtquant"
C->>F : HTTP Request
F->>M : add_trace_id_and_timing
M-->>R : X-Trace-Id, X-Response-Time-ms
R->>S : Call method under timeout + semaphore
S->>Q : Execute operation
Q-->>S : Result or callback
S-->>R : Response
R-->>C : JSON response
```

**Diagram sources**
- [main.py:70-86](file://src/qmt_bridge/main.py#L70-L86)
- [api.py:36-102](file://src/qmt_bridge/app/routers/api.py#L36-L102)
- [qmt_handler.py:76-127](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L127)

## Detailed Component Analysis

### Logging Configuration and Structured Logs
- Log levels and output:
  - Console handler uses default formatter; file handler writes JSON-formatted logs to a configurable directory.
  - LOG_LEVEL controls root logger severity; LOG_TO_FILE toggles file logging; LOG_DIR sets destination.
- JSON structure includes timestamp, level, logger name, message, and optional exception info.
- Environment variables:
  - LOG_LEVEL, LOG_DIR, LOG_TO_FILE
  - Additional runtime settings like HOST, PORT, ACCOUNT_ID, TRADING_ENABLED, timeouts, and retry parameters.

Practical steps:
- Enable JSON file logs by setting LOG_TO_FILE=True and ensure LOG_DIR exists.
- Adjust verbosity via LOG_LEVEL (e.g., DEBUG, INFO, WARNING).
- Inspect logs at runtime using provided script commands.

**Section sources**
- [config.py:32-51](file://src/qmt_bridge/app/core/config.py#L32-L51)
- [config.py:119-133](file://src/qmt_bridge/app/core/config.py#L119-L133)
- [config.py:156-175](file://src/qmt_bridge/app/core/config.py#L156-L175)
- [run.ps1:108-117](file://run.ps1#L108-L117)

### Request Tracing and Timing
- Middleware attaches a unique trace ID and measures end-to-end request duration.
- Headers:
  - X-Trace-Id: correlation identifier across logs
  - X-Response-Time-ms: total request time in milliseconds

Use these headers to correlate client requests with server-side logs and identify slow endpoints.

**Section sources**
- [main.py:70-86](file://src/qmt_bridge/main.py#L70-L86)

### API Testing Utilities and Error Mapping
- Concurrency control:
  - Global semaphore limits concurrent requests to protect backend resources.
  - Excess requests receive 429 Too Many Requests.
- Timeout protection:
  - Per-operation timeout for QMT calls.
  - Overall API request timeout wrapping all operations.
- Error mapping:
  - Disconnected/unavailable errors map to 503.
  - Timeouts map to 504.
  - Other exceptions map to 500 with details.

Testing tips:
- Use the SDK’s built-in retries for transient 5xx errors.
- For order submissions, POST /orders does not retry automatically on the client side beyond configured attempts.
- Validate responses and status codes in integration tests.

**Section sources**
- [api.py:31-102](file://src/qmt_bridge/app/routers/api.py#L31-L102)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [reference.md:225-240](file://docs/api/reference.md#L225-L240)

### WebSocket Connection Monitoring and Real-Time Event Inspection
- Endpoint: ws://host:port/api/v1/ws/events
- Events include ORDER_UPDATE, TRADE_REPORT, and informational/error messages.
- Server-side implementation polls a thread-safe queue populated by QMT callbacks.
- SDK provides listen_events() with heartbeat and reconnection logic.

Monitoring workflow:
- Connect via SDK or any WebSocket client.
- Subscribe to order and trade events.
- Correlate events with trace IDs from HTTP responses when investigating issues.

**Section sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [reference.md:216-223](file://docs/api/reference.md#L216-L223)

### QMT Service Lifecycle, Reconnect, and Missed Data Sync
- Single instance manages connection, subscription, and callbacks.
- On disconnect, starts a background reconnect loop with exponential-like delays and logs attempts.
- After reconnection, queries missed orders and trades and deduplicates previously pushed items.

Debugging focus:
- Watch reconnect logs for attempt counts and success/failure.
- Verify missed data sync results after reconnections.

```mermaid
flowchart TD
Start(["on_disconnected"]) --> Mark["Mark connected=False"]
Mark --> QueueErr["Push ERROR event to queue"]
QueueErr --> ReconnectStart["_start_reconnect()"]
ReconnectStart --> Loop{"Reconnect attempt"}
Loop --> |Success| NewTrader["Create new trader, connect, subscribe"]
NewTrader --> Replace["Replace old trader, set connected=True"]
Replace --> Notify["Push INFO event with attempts"]
Notify --> Sync["_sync_missed_orders()"]
Sync --> End(["Done"])
Loop --> |Fail| Wait["Wait interval"]
Wait --> Loop
```

**Diagram sources**
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)

**Section sources**
- [qmt_handler.py:76-100](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L100)
- [qmt_handler.py:617-754](file://src/qmt_bridge/app/services/qmt_handler.py#L617-L754)

### Test Framework Usage and Mock Strategies
- Production-contract tests use pytest and mock the underlying QMT trader to validate behavior without connecting to live systems.
- Integration tests exercise the running service over HTTP, including optional live order submission guarded by environment flags.
- Test fixtures disable file logging and set safe defaults to avoid accidental live interactions.

Mock strategy highlights:
- FakeTrader records calls and returns deterministic values.
- Parametrized tests verify price type selection and error mappings.
- Monkeypatching used to replace network calls and external modules for isolated tests.

**Section sources**
- [test_production_contract.py:21-35](file://tests/test_production_contract.py#L21-L35)
- [test_production_contract.py:38-121](file://tests/test_production_contract.py#L38-L121)
- [test_production_contract.py:124-206](file://tests/test_production_contract.py#L124-L206)
- [verify_suite.py:18-33](file://tests/integration/verify_suite.py#L18-L33)
- [conftest.py:1-14](file://tests/conftest.py#L1-L14)

### SDK-Based Debugging and Event Listening
- SDK supports retries for 5xx/network errors with linear backoff.
- Order POST requests do not retry beyond configured attempts to prevent duplicate submissions.
- WebSocket listener connects with heartbeat, handles errors, and routes events to user callbacks.

Debugging tips:
- Set max_retries and retry_delay appropriately for your environment.
- Use listen_events() to observe real-time order and trade updates during troubleshooting.
- Combine with trace IDs from HTTP responses to correlate events.

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)

## Dependency Analysis
High-level dependencies among components:
- main.py depends on config, routers, and qmt_service for lifespan and startup/shutdown.
- api.py depends on config for timeouts and concurrency limits, and on qmt_service for business methods.
- qmt_handler.py depends on xtquant and config for connection and settings.
- sdk.py depends on aiohttp and models for typed requests/responses.
- tests depend on fixtures and optionally on live service endpoints.

```mermaid
graph LR
Main["main.py"] --> Config["config.py"]
Main --> Router["api.py"]
Router --> Service["qmt_handler.py"]
Service --> XTQ["xtquant/QMT"]
SDK["sdk.py"] --> Models["models.py"]
Tests["tests/*"] --> SDK
Tests --> Router
```

**Diagram sources**
- [main.py:23-25](file://src/qmt_bridge/main.py#L23-L25)
- [api.py:25-27](file://src/qmt_bridge/app/routers/api.py#L25-L27)
- [qmt_handler.py:20-27](file://src/qmt_bridge/app/services/qmt_handler.py#L20-L27)
- [sdk.py:21-24](file://src/qmt_bridge/sdk.py#L21-L24)

**Section sources**
- [main.py:23-25](file://src/qmt_bridge/main.py#L23-L25)
- [api.py:25-27](file://src/qmt_bridge/app/routers/api.py#L25-L27)
- [qmt_handler.py:20-27](file://src/qmt_bridge/app/services/qmt_handler.py#L20-L27)
- [sdk.py:21-24](file://src/qmt_bridge/sdk.py#L21-L24)

## Performance Considerations
- Concurrency limit:
  - A global semaphore protects the backend from overload; excess requests return 429 quickly.
  - Tune MAX_CONCURRENT_REQUESTS based on VM capacity and QMT terminal constraints.
- Timeouts:
  - QMT_OPERATION_TIMEOUT caps individual operations.
  - API_REQUEST_TIMEOUT caps entire request processing.
  - Adjust based on expected latency of QMT calls and network conditions.
- Market data downloads:
  - Minute-level data may trigger history downloads; consider pre-downloading via dedicated endpoint to reduce latency spikes.
- WebSocket polling:
  - Current implementation polls a queue with short sleeps; for high throughput, consider asynchronous queues or event-driven patterns.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- Service unreachable:
  - Check health endpoint and process status via scripts.
  - Ensure port binding and firewall rules allow access.
- QMT connection failures:
  - Review logs for connection errors and reconnect attempts.
  - Verify MINI_QMT_PATH and ACCOUNT_ID configuration.
- Orders failing:
  - Confirm TRADING_ENABLED is True for live trading.
  - Check 400/404/503 responses and corresponding error messages.
- Slow requests:
  - Inspect X-Response-Time-ms header and correlate with logs using X-Trace-Id.
  - Evaluate timeouts and adjust if necessary.
- Missing market data:
  - Trigger explicit download for minute-level data if needed.
  - Validate stock codes and periods.

Step-by-step diagnostic workflow:
1. Start service and confirm health.
2. Enable JSON file logs and set appropriate log level.
3. Reproduce issue while capturing trace IDs from responses.
4. Search logs for trace IDs to assemble request timeline.
5. If WebSocket involved, connect and capture events alongside HTTP traces.
6. Use integration tests to validate endpoints and error paths.
7. For performance issues, measure with different concurrency and timeout settings.

**Section sources**
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [config.py:119-175](file://src/qmt_bridge/app/core/config.py#L119-L175)
- [api.py:31-102](file://src/qmt_bridge/app/routers/api.py#L31-L102)
- [run.ps1:108-134](file://run.ps1#L108-L134)

## Conclusion
The QMT Gate ecosystem provides robust debugging and observability features: structured JSON logs, request tracing, concurrency and timeout protections, resilient reconnection with missed data sync, and real-time WebSocket event streaming. Combined with SDK-based retries and comprehensive tests, teams can effectively diagnose issues, validate behavior, and maintain stability in production environments.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Step-by-Step: Enabling Debug Modes and Collecting Diagnostics
- Configure logging:
  - Set LOG_LEVEL to desired verbosity.
  - Set LOG_TO_FILE=True and LOG_DIR to a writable path.
- Start service and tail logs:
  - Use provided script to tail service.log.
- Capture request traces:
  - Read X-Trace-Id and X-Response-Time-ms from responses.
- Monitor WebSocket:
  - Connect to ws://host:port/api/v1/ws/events and observe events.
- Run tests:
  - Use production-contract tests for unit validation.
  - Use integration tests against a running service.

**Section sources**
- [config.py:119-133](file://src/qmt_bridge/app/core/config.py#L119-L133)
- [run.ps1:108-117](file://run.ps1#L108-L117)
- [main.py:70-86](file://src/qmt_bridge/main.py#L70-L86)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [test_production_contract.py:1-206](file://tests/test_production_contract.py#L1-L206)
- [verify_suite.py:18-338](file://tests/integration/verify_suite.py#L18-L338)

### API Reference Highlights for Debugging
- Health check at root path for quick readiness verification.
- Standard error codes and response formats documented for consistent handling.
- WebSocket events enumerated for real-time inspection.

**Section sources**
- [reference.md:216-240](file://docs/api/reference.md#L216-L240)

### SDK Best Practices for Debugging
- Use retries judiciously; understand that order POST does not auto-retry beyond configured attempts.
- Listen to WebSocket events to correlate with HTTP traces.
- Batch operations to reduce overhead and improve efficiency.

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [sdk_guide.md:188-264](file://docs/guides/sdk_guide.md#L188-L264)