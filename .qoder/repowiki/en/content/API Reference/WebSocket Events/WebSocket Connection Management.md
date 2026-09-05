# WebSocket Connection Management

<cite>
**Referenced Files in This Document**
- [main.py](file://src/qmt_bridge/main.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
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
This document explains how the WebSocket connection at /api/v1/ws/events is established, authenticated (if any), and managed throughout its lifecycle. It covers the FastAPI endpoint implementation using websocket.accept(), disconnection handling via WebSocketDisconnect, connection timeout configuration, maximum concurrent connections limits, resource cleanup procedures, and client-side connection examples with reconnection strategies. It also provides guidance on monitoring connection health and connection pooling considerations for robust deployments.

## Project Structure
The WebSocket event stream is implemented as part of a FastAPI application that:
- Exposes HTTP endpoints and a WebSocket endpoint under /api/v1
- Uses a service layer to manage QMT connectivity and event queuing
- Centralizes configuration for timeouts, concurrency limits, and operational settings
- Provides an SDK for clients to connect to REST and WebSocket endpoints

```mermaid
graph TB
Client["Client App"] --> |HTTP| API["FastAPI Router<br/>/api/v1/*"]
Client --> |WebSocket| WS["FastAPI WebSocket Endpoint<br/>/api/v1/ws/events"]
API --> Service["QMTService<br/>Event Queue + Reconnect"]
WS --> Service
Service --> QMT["QMT Terminal<br/>xtquant"]
```

**Diagram sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:35-75](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L75)
- [main.py:62-67](file://src/qmt_bridge/main.py#L62-L67)

**Section sources**
- [main.py:62-67](file://src/qmt_bridge/main.py#L62-L67)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:35-75](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L75)

## Core Components
- FastAPI WebSocket endpoint: Accepts connections, polls a thread-safe queue for events, and sends JSON messages to clients. Disconnections are handled by catching WebSocketDisconnect.
- QMTService: A singleton that manages QMT connection lifecycle, subscribes to account events, pushes events into a shared queue, and implements background reconnection logic.
- Configuration: Centralized settings for timeouts, max concurrent requests, and operational parameters.
- SDK: Client library providing HTTP methods and a WebSocket listener with reconnection support.

Key responsibilities:
- Endpoint: Accept connection, loop until disconnect, send queued events, handle exceptions.
- Service: Bridge between QMT callbacks and WebSocket consumers; ensure resilience through reconnection and deduplication.
- Config: Provide safe defaults and validation for timeouts and concurrency limits.
- SDK: Encapsulate connection details, retries, and event routing for clients.

**Section sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:35-75](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L75)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [sdk.py:62-82](file://src/qmt_bridge/sdk.py#L62-L82)

## Architecture Overview
The WebSocket flow connects clients to real-time order and trade updates from QMT via a simple polling pattern over a shared queue. The service handles QMT connectivity and ensures events are delivered even after transient disconnections.

```mermaid
sequenceDiagram
participant C as "Client"
participant F as "FastAPI WS Endpoint"
participant S as "QMTService"
participant Q as "Queue"
participant X as "QMT Terminal"
C->>F : Connect ws : //host/api/v1/ws/events
F->>F : websocket.accept()
loop Until disconnect
F->>Q : get_nowait()
alt Event available
Q-->>F : event
F->>C : send_json(event)
else No event
F->>F : asyncio.sleep(0.01)
end
end
Note over F,C : On disconnect, catch WebSocketDisconnect and exit loop
X-->>S : Callbacks (order/trade updates)
S->>Q : put(event)
S->>X : subscribe(account)
```

**Diagram sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [qmt_handler.py:76-93](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L93)

## Detailed Component Analysis

### WebSocket Endpoint: /api/v1/ws/events
- Accepts connections using websocket.accept().
- Continuously polls a thread-safe queue for events and sends them as JSON to the client.
- Handles disconnections gracefully by catching WebSocketDisconnect and logging the event.
- Current design uses a small sleep when the queue is empty to avoid busy-waiting.

```mermaid
flowchart TD
Start(["WS Connect"]) --> Accept["websocket.accept()"]
Accept --> Loop{"Queue has event?"}
Loop --> |Yes| Send["send_json(event)"]
Send --> Loop
Loop --> |No| Wait["asyncio.sleep(0.01)"]
Wait --> Loop
Loop --> |Disconnect| End(["Catch WebSocketDisconnect<br/>Exit loop"])
```

**Diagram sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

**Section sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

### QMTService: Connection Lifecycle and Event Queue
- Singleton managing QMT terminal connection, subscription, and event callbacks.
- Maintains a thread-safe queue used by the WebSocket endpoint to push events to clients.
- Implements background reconnection with periodic attempts and post-reconnect synchronization to recover missed orders and trades.
- Tracks pushed order IDs and trade keys to prevent duplicates after reconnection.

```mermaid
classDiagram
class QMTService {
+start()
+stop()
+queue : Queue
+connected : bool
-_reconnect_thread
-_reconnect_stop
-_pushed_order_ids : Set
-_pushed_trade_keys : Set
+on_stock_order(order)
+on_stock_trade(trade)
+on_disconnected()
-_start_reconnect()
-_stop_reconnect()
-_reconnect_loop()
-_sync_missed_orders()
}
```

**Diagram sources**
- [qmt_handler.py:35-75](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L75)
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)

**Section sources**
- [qmt_handler.py:35-75](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L75)
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)

### Configuration: Timeouts and Concurrency Limits
- QMT_CONNECT_TIMEOUT: Protects startup against slow QMT initialization.
- QMT_OPERATION_TIMEOUT: Caps individual QMT operations.
- API_REQUEST_TIMEOUT: Caps overall API request duration.
- MAX_CONCURRENT_REQUESTS: Limits concurrent requests to protect backend resources.
- These values are validated at startup to ensure sane defaults.

```mermaid
flowchart TD
Init["Load Settings"] --> Validate["Validate timeouts & limits"]
Validate --> Apply["Apply to app & routers"]
Apply --> Run["Run FastAPI server"]
```

**Diagram sources**
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [api.py:31-53](file://src/qmt_bridge/app/routers/api.py#L31-L53)

**Section sources**
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [api.py:31-53](file://src/qmt_bridge/app/routers/api.py#L31-L53)

### Client-Side Connection Examples and Reconnection Logic
- The SDK constructs the WebSocket URL and establishes a long-lived connection with heartbeat.
- It listens for text messages, parses JSON, and routes events to user-provided callbacks.
- On connection failure or error, it waits before reconnecting to avoid overwhelming the server.
- Example usage demonstrates setting up callbacks and running the listener in a task.

```mermaid
sequenceDiagram
participant CL as "Client SDK"
participant WS as "Server WS Endpoint"
CL->>WS : ws_connect(url, heartbeat=30)
WS-->>CL : Connected
loop For each message
WS-->>CL : TEXT(message)
CL->>CL : parse JSON and route to callbacks
end
Note over CL,WS : On error or close, wait and reconnect
```

**Diagram sources**
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)

**Section sources**
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)

## Dependency Analysis
- The WebSocket endpoint depends on QMTService’s queue for event delivery.
- QMTService depends on xtquant to connect to the QMT terminal and receives callbacks that enqueue events.
- Configuration drives timeouts and concurrency limits applied across the application.
- The SDK depends on aiohttp for HTTP and WebSocket communication and exposes a high-level interface for clients.

```mermaid
graph LR
API["FastAPI Router"] --> QMTS["QMTService"]
QMTS --> XTQ["xtquant"]
API --> CFG["Settings"]
SDK["QMTClient SDK"] --> API
SDK --> CFG
```

**Diagram sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:35-75](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L75)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [sdk.py:62-82](file://src/qmt_bridge/sdk.py#L62-L82)

**Section sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:35-75](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L75)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [sdk.py:62-82](file://src/qmt_bridge/sdk.py#L62-L82)

## Performance Considerations
- Event delivery uses a tight poll loop with a short sleep to balance latency and CPU usage. For higher throughput, consider an async queue or event-driven architecture to reduce polling overhead.
- Concurrency protection via semaphore prevents overload of the underlying QMT terminal and VM.
- Heartbeat on the client WebSocket helps detect dead connections early.
- Reconnection backoff on the client avoids rapid retry storms during outages.
- Deduplication of events after reconnection reduces duplicate processing on clients.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and remedies:
- Connection failures: Check HOST and PORT configuration and network reachability. Verify ACCOUNT_ID and MINI_QMT_PATH if QMT cannot start.
- No events received: Ensure QMT is connected and subscribed; check logs for “QMT Connected successfully” and confirm the queue is being populated.
- Frequent disconnects: Inspect QMT terminal stability and network conditions; adjust client heartbeat and reconnection delay.
- High CPU usage: Reduce polling frequency or switch to an async queue-based design.
- Duplicate events: Confirm server-side deduplication sets are working; verify client state management for idempotent processing.

Operational checks:
- Use the health endpoint to verify service readiness and QMT connectivity status.
- Monitor logs for reconnection attempts and success messages.
- Track WebSocket client counts and error rates to identify anomalies.

**Section sources**
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)

## Conclusion
The WebSocket endpoint at /api/v1/ws/events provides a straightforward mechanism to stream real-time order and trade updates from QMT to clients. It leverages a shared queue and background reconnection logic to maintain reliability. Clients can use the provided SDK to establish connections, handle events, and implement resilient reconnection strategies. Proper configuration of timeouts and concurrency limits, along with monitoring and troubleshooting practices, ensures robust operation in production environments.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Connection Handshake and Authentication
- Handshake: The endpoint accepts connections using websocket.accept() and begins streaming events immediately.
- Authentication: There is no explicit authentication in the current implementation. Access control should be enforced at the deployment level (e.g., reverse proxy, firewall, or gateway).

**Section sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

### Connection State Management
- Server-side state: QMTService tracks connected status and maintains a queue for event delivery.
- Client-side state: SDK maintains a running flag and handles reconnection loops with delays.

**Section sources**
- [qmt_handler.py:35-75](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L75)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

### Timeout Configurations
- QMT_CONNECT_TIMEOUT: Startup connection timeout to QMT.
- QMT_OPERATION_TIMEOUT: Per-operation timeout for QMT calls.
- API_REQUEST_TIMEOUT: Overall API request timeout.
- Client heartbeat: SDK sets a heartbeat for WebSocket connections to detect dead links.

**Section sources**
- [config.py:107-117](file://src/qmt_bridge/app/core/config.py#L107-L117)
- [sdk.py:423-439](file://src/qmt_bridge/sdk.py#L423-L439)

### Maximum Concurrent Connections and Limits
- MAX_CONCURRENT_REQUESTS: Limits concurrent HTTP requests to protect backend resources.
- WebSocket connections: Not explicitly limited in the current code; consider adding a connection counter and limit enforcement at the router or middleware layer if needed.

**Section sources**
- [config.py:135-138](file://src/qmt_bridge/app/core/config.py#L135-L138)
- [api.py:31-53](file://src/qmt_bridge/app/routers/api.py#L31-L53)

### Resource Cleanup Procedures
- On disconnect: The endpoint catches WebSocketDisconnect and exits the loop cleanly.
- On shutdown: The application lifespan stops QMT service and releases resources.
- Reconnection: Background thread manages reconnection and stops gracefully on service stop.

**Section sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [qmt_handler.py:94-101](file://src/qmt_bridge/app/services/qmt_handler.py#L94-L101)
- [qmt_handler.py:632-639](file://src/qmt_bridge/app/services/qmt_handler.py#L632-L639)

### Monitoring Connection Health
- Health endpoint returns service status and QMT connectivity.
- Logs provide visibility into connection states, reconnection attempts, and errors.
- Client-side metrics: Track connection uptime, reconnection count, and message throughput.

**Section sources**
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)

### Client-Side Reconnection Strategy
- The SDK implements a reconnection loop with a configurable delay after failures.
- For exponential backoff, extend the SDK to multiply the base delay by an exponential factor per attempt, capped by a maximum delay and total retry limit.

**Section sources**
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

### Connection Pooling Strategies
- WebSocket connections are inherently persistent; pooling typically applies to HTTP clients.
- For HTTP APIs, reuse aiohttp ClientSession where appropriate and configure timeouts and connection limits.
- For WebSocket, consider managing multiple client sessions per process with bounded concurrency and graceful teardown.

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)