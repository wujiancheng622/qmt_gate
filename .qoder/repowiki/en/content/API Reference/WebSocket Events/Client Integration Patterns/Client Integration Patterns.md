# Client Integration Patterns

<cite>
**Referenced Files in This Document**
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [main.py](file://src/qmt_bridge/main.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [client_usage.py](file://examples/client_usage.py)
- [sdk_guide.md](file://docs/guides/sdk_guide.md)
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
This document provides comprehensive client integration guidance for consuming WebSocket events from the QMT Bridge service. It focuses on building robust Python clients using aiohttp, covering connection management, event processing, error handling, retry logic, resiliency, graceful shutdown, performance optimization (batching, async processing, resource pooling), and testing strategies including mocks and load testing.

The QMT Bridge exposes:
- HTTP endpoints for trading and data queries
- A WebSocket endpoint at /api/v1/ws/events that streams order updates and trade reports to clients

Clients should use the provided SDK or implement their own aiohttp-based WebSocket client following the patterns described here.

**Section sources**
- [README.md:1-78](file://README.md#L1-L78)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

## Project Structure
At a high level:
- The FastAPI application wires routes and lifecycle management
- The API router defines HTTP and WebSocket endpoints
- The QMT handler manages the underlying QMT connection, callbacks, and an event queue
- The SDK provides a Python client with HTTP methods and a WebSocket listener

```mermaid
graph TB
Client["Client App"] --> SDK["QMTClient (aiohttp)"]
SDK --> API["FastAPI Router<br/>/api/v1/*"]
API --> Handler["QMTService<br/>event queue + callbacks"]
Handler --> QMT["QMT/xtquant"]
Handler --> Queue["queue.Queue"]
API --> WS["WebSocket /ws/events"]
WS --> Queue
Queue --> WS
```

**Diagram sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [sdk.py:62-82](file://src/qmt_bridge/sdk.py#L62-L82)

**Section sources**
- [main.py:1-121](file://src/qmt_bridge/main.py#L1-L121)
- [api.py:1-102](file://src/qmt_bridge/app/routers/api.py#L1-L102)
- [qmt_handler.py:1-759](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L759)
- [sdk.py:1-476](file://src/qmt_bridge/sdk.py#L1-L476)

## Core Components
- QMTClient (SDK): Provides HTTP methods and a WebSocket listener for real-time events. It encapsulates retries, timeouts, and event routing to user callbacks.
- FastAPI Router: Exposes REST APIs and a WebSocket endpoint that reads from a thread-safe queue populated by QMT callbacks.
- QMTService: Manages QMT connection lifecycle, registers callbacks, enqueues events, and handles reconnection and deduplication.
- Configuration: Centralized settings for timeouts, concurrency limits, and logging.

Key responsibilities:
- Connection management: HTTP session reuse is not used; each request creates a short-lived session with timeouts. WebSocket uses a long-lived session with heartbeat and reconnect loop.
- Event processing: Events are queued by QMT callbacks and pushed via WebSocket to connected clients. Clients route events to registered handlers.
- Error handling: HTTP errors map to status codes; WebSocket includes error/info events; SDK implements retry with backoff and safe disconnects.

**Section sources**
- [sdk.py:62-476](file://src/qmt_bridge/sdk.py#L62-L476)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:35-759](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L759)
- [config.py:53-180](file://src/qmt_bridge/app/core/config.py#L53-L180)

## Architecture Overview
End-to-end flow for WebSocket events:
1. QMT callback pushes events into a thread-safe queue
2. WebSocket endpoint polls the queue and sends JSON messages to clients
3. Client SDK connects to ws://host:port/api/v1/ws/events
4. SDK parses messages and dispatches to user-provided callbacks
5. On disconnect or error, SDK reconnects with delay

```mermaid
sequenceDiagram
participant Q as "QMT Service"
participant H as "QMTService"
participant R as "FastAPI Router"
participant W as "WebSocket Endpoint"
participant C as "Client SDK"
Q->>H : Callback triggers (order/trade)
H->>H : Build event dict
H->>W : Put event into queue.Queue
Note over W : Polls queue.get_nowait()
W-->>C : send_json(event)
C->>C : Parse message
C->>C : Route to on_order_update/on_trade_report
alt Disconnect/Error
C->>C : Reconnect after delay
C->>W : ws_connect(ws_url)
end
```

**Diagram sources**
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

## Detailed Component Analysis

### WebSocket Client Implementation with aiohttp
Recommended pattern for a production-grade client:
- Use a single aiohttp.ClientSession per process for HTTP calls
- For WebSocket, maintain a long-lived connection with heartbeat and automatic reconnect
- Implement exponential backoff with jitter for reconnect attempts
- Process events asynchronously to avoid blocking the read loop
- Provide a bounded in-memory queue to decouple network I/O from business processing
- Gracefully stop by setting a flag and awaiting task completion

Key implementation points derived from the SDK:
- Connect to ws://{host}:{port}/api/v1/ws/events
- Use heartbeat to detect dead connections
- Parse JSON messages and route by type
- Support both sync and async callbacks
- Stop loop cleanly via a running flag

```mermaid
flowchart TD
Start(["Start listen_events"]) --> Connect["Connect to ws://.../ws/events"]
Connect --> Loop{"running?"}
Loop --> |Yes| Read["Read message"]
Read --> Type{"TEXT?"}
Type --> |Yes| Parse["Parse JSON"]
Parse --> Handle["_handle_event(data)"]
Handle --> Loop
Type --> |No| Close["Close connection"]
Close --> Reconnect["Sleep with delay"]
Reconnect --> Connect
Loop --> |No| End(["Stop"])
```

**Diagram sources**
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

**Section sources**
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)

### Event Subscription Patterns
- Register handlers before starting the listener
- Use separate tasks for different event types if heavy processing is required
- Consider fan-out to multiple consumers via an internal queue
- Ensure idempotent processing to handle duplicates during reconnects

Event types supported by the server:
- ORDER_UPDATE
- TRADE_REPORT
- ERROR (server may push informational/error events)

**Section sources**
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [models.py:78-92](file://src/qmt_bridge/app/schemas/models.py#L78-L92)

### Message Queuing Strategies
- In-process queue: Use asyncio.Queue to buffer events when downstream processors are slower than producers
- Bounded capacity: Set maxsize to prevent unbounded memory growth
- Backpressure: Drop oldest or pause reading until consumers catch up
- Persistence: For critical orders/trades, persist to disk or message broker before processing

Server-side queue behavior:
- Thread-safe queue.Queue is used to bridge synchronous QMT callbacks to asynchronous WebSocket sending
- WebSocket endpoint polls with get_nowait and sleeps briefly to avoid busy-waiting

**Section sources**
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

### Memory Management for High-Frequency Streams
- Limit event retention in client queues
- Avoid storing full payloads indefinitely; keep only necessary fields
- Periodically flush processed events to storage
- Monitor memory usage and adjust batch sizes or queue depths

[No sources needed since this section provides general guidance]

### Retry Logic and Connection Resiliency
Client-side recommendations:
- Exponential backoff with jitter for reconnect attempts
- Cap maximum retries or switch to permanent failure handling
- Distinguish between transient and fatal errors
- Use health checks to validate connectivity before reconnecting

Server-side resilience:
- Automatic reconnection thread for QMT backend
- Deduplication sets to avoid duplicate order/trade events after reconnect
- Sync missed orders/trades upon successful reconnect

```mermaid
sequenceDiagram
participant C as "Client"
participant S as "Server WS"
C->>S : ws_connect
S-->>C : Connected
C->>S : Subscribe/Listen
alt Network Error
C->>C : Detect error
C->>C : Wait with backoff
C->>S : Reconnect
else Server Reconnect
S->>S : Reconnect to QMT
S-->>C : INFO/ERROR events
S->>S : Sync missed orders/trades
end
```

**Diagram sources**
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

**Section sources**
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)

### Graceful Shutdown Procedures
- Signal-driven shutdown: Catch KeyboardInterrupt or SIGTERM
- Set running flag to False to exit loops
- Cancel background tasks and await their completion
- Close sessions and release resources

Example patterns:
- SDK example demonstrates creating a task, catching cancellation, and stopping the listener
- Always ensure the WebSocket connection is closed and tasks are awaited

**Section sources**
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)
- [sdk.py:472-476](file://src/qmt_bridge/sdk.py#L472-L476)

### Performance Optimization Techniques
- Event batching: Aggregate small events into batches before processing or persistence
- Async processing: Offload heavy work to worker tasks or threads to keep the read loop responsive
- Resource pooling: Reuse aiohttp sessions for HTTP calls; for WebSocket, maintain one connection per client
- Concurrency control: Respect server-side rate limits and avoid overwhelming the backend

Server-side optimizations:
- Semaphore limits concurrent requests to protect the Windows VM/QMT terminal
- Short wait windows to fail fast under overload
- Efficient queue polling with minimal CPU usage

**Section sources**
- [api.py:31-53](file://src/qmt_bridge/app/routers/api.py#L31-L53)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

### Testing Strategies for WebSocket Clients
- Mock implementations:
  - Mock WebSocket connect and message stream to simulate events
  - Use pytest-asyncio to run async test functions
  - Validate event routing, error handling, and retry behavior
- Load testing approaches:
  - Simulate many concurrent clients connecting and receiving high-frequency events
  - Measure throughput, latency, and memory usage
  - Verify backpressure handling and queue bounds
- Contract testing:
  - Validate event schema against models
  - Ensure backward compatibility for event fields

[No sources needed since this section provides general guidance]

## Dependency Analysis
High-level dependencies:
- SDK depends on aiohttp for HTTP and WebSocket communication
- API router depends on FastAPI and the QMT service
- QMT service depends on xtquant for market data and trading
- Configuration centralizes timeouts, concurrency, and logging

```mermaid
graph LR
SDK["sdk.py"] --> AIOHTTP["aiohttp"]
API["app/routers/api.py"] --> FASTAPI["FastAPI"]
API --> HANDLER["app/services/qmt_handler.py"]
HANDLER --> XTQ["xtquant"]
MAIN["main.py"] --> API
CONFIG["app/core/config.py"] --> MAIN
CONFIG --> API
CONFIG --> HANDLER
```

**Diagram sources**
- [sdk.py:14-24](file://src/qmt_bridge/sdk.py#L14-L24)
- [api.py:15-27](file://src/qmt_bridge/app/routers/api.py#L15-L27)
- [qmt_handler.py:14-25](file://src/qmt_bridge/app/services/qmt_handler.py#L14-L25)
- [main.py:15-25](file://src/qmt_bridge/main.py#L15-L25)
- [config.py:14-36](file://src/qmt_bridge/app/core/config.py#L14-L36)

**Section sources**
- [sdk.py:14-24](file://src/qmt_bridge/sdk.py#L14-L24)
- [api.py:15-27](file://src/qmt_bridge/app/routers/api.py#L15-L27)
- [qmt_handler.py:14-25](file://src/qmt_bridge/app/services/qmt_handler.py#L14-L25)
- [main.py:15-25](file://src/qmt_bridge/main.py#L15-L25)
- [config.py:14-36](file://src/qmt_bridge/app/core/config.py#L14-L36)

## Performance Considerations
- Use bounded queues to prevent memory growth under high-frequency events
- Batch event processing to reduce overhead
- Keep WebSocket read loop non-blocking; delegate heavy work to workers
- Tune server-side semaphore and timeouts to match environment capabilities
- Monitor latency and throughput; adjust batch sizes and worker counts accordingly

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and remedies:
- WebSocket disconnects:
  - Check network stability and server health endpoint
  - Implement reconnect with backoff
  - Inspect ERROR/INFO events for diagnostics
- Duplicate events after reconnect:
  - Ensure idempotent processing; rely on server deduplication
- Slow event processing:
  - Increase worker concurrency or add more consumers
  - Reduce payload size or defer heavy computations
- Overloaded server:
  - Respect rate limits; implement client-side throttling
  - Use batch operations where available

Relevant server behaviors:
- Health endpoint indicates connectivity
- WebSocket endpoint logs disconnects
- Reconnection thread notifies clients and syncs missed data

**Section sources**
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)

## Conclusion
A robust WebSocket client for QMT Bridge should emphasize resilient connections, efficient event processing, and graceful shutdown. Follow the patterns shown in the SDK and examples, adopt backoff and deduplication strategies, and optimize for throughput and memory usage. Test thoroughly with mocks and load tests to ensure reliability under production conditions.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Best Practices Checklist
- Configure timeouts and retries appropriately
- Use heartbeat-enabled WebSocket connections
- Implement bounded queues and backpressure
- Process events asynchronously and offload heavy work
- Persist critical events for auditability
- Monitor metrics and logs for anomalies
- Test with mocks and perform load testing

[No sources needed since this section provides general guidance]

### Example References
- Basic usage and WebSocket listening example
- SDK guide with configuration and best practices

**Section sources**
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)
- [sdk_guide.md:135-147](file://docs/guides/sdk_guide.md#L135-L147)