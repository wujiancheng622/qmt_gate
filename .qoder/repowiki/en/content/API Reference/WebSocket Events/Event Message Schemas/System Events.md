# System Events

<cite>
**Referenced Files in This Document**
- [main.py](file://src/qmt_bridge/main.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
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
This document describes the system-level WebSocket events exposed by the QMT Bridge service, focusing on error notifications, connection status updates, and service health indicators. It details event structures for ERROR type events, connection errors, rate limiting warnings, and service maintenance notifications. It also explains heartbeat mechanisms, connection health monitoring, graceful disconnection handling, event priority considerations, and retry mechanisms for critical system events.

## Project Structure
The WebSocket event pipeline spans several modules:
- Service lifecycle and health endpoint are defined in the application entrypoint.
- The HTTP/WebSocket router exposes the event stream and enforces concurrency limits.
- The core service handles QMT callbacks, builds events, and manages reconnection logic.
- The SDK provides a client-side listener with heartbeats and reconnect behavior.
- Configuration centralizes timeouts, retries, and operational parameters.

```mermaid
graph TB
Client["Client App"] --> WS["WebSocket /ws/events"]
WS --> Router["FastAPI Router"]
Router --> Queue["QMTService Event Queue"]
Queue --> Router
Router --> Client
QMT["QMT/xtquant"] --> Callbacks["XtQuantTraderCallback"]
Callbacks --> Queue
Reconnect["Reconnect Loop"] --> QMT
Health["/health Endpoint"] --> Client
```

**Diagram sources**
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [qmt_handler.py:489-615](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L615)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

**Section sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [api.py:31-53](file://src/qmt_bridge/app/routers/api.py#L31-L53)
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)

## Core Components
- QMTService: Central singleton that connects to QMT, registers callbacks, emits events into a thread-safe queue, and manages reconnection.
- WebSocket Endpoint: Accepts clients, polls the queue, and forwards events to connected clients.
- SDK Client: Connects via WebSocket with heartbeat, routes events to user callbacks, and implements reconnect backoff.
- Configuration: Defines timeouts, retries, and operational settings used across components.

Key responsibilities:
- Error and status events originate from QMT callbacks and internal state changes.
- Rate limiting is enforced at the HTTP layer; it can surface as warnings or errors to clients.
- Health checks expose connectivity status for external monitoring.

**Section sources**
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [sdk.py:62-81](file://src/qmt_bridge/sdk.py#L62-L81)
- [config.py:107-154](file://src/qmt_bridge/app/core/config.py#L107-L154)

## Architecture Overview
The event flow starts when QMT triggers callbacks (orders, trades, assets, errors). These callbacks build standardized event payloads and enqueue them. The WebSocket endpoint continuously reads from the queue and sends events to all connected clients. On disconnect or failure, the service initiates background reconnection and emits informational or error events accordingly. Clients use the SDK’s WebSocket listener with built-in heartbeat and retry logic.

```mermaid
sequenceDiagram
participant QMT as "QMT/xtquant"
participant CB as "XtQuantTraderCallback"
participant Svc as "QMTService"
participant WS as "WebSocket Endpoint"
participant C as "Client SDK"
QMT->>CB : "on_stock_order/on_stock_trade/on_order_error..."
CB->>Svc : "Build event + timestamp"
Svc->>Svc : "Enqueue event"
WS->>Svc : "Poll queue.get_nowait()"
Svc-->>WS : "Event payload"
WS-->>C : "send_json(event)"
Note over C,WS : "Heartbeat configured on client side"
```

**Diagram sources**
- [qmt_handler.py:489-581](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L581)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [sdk.py:423-452](file://src/qmt_bridge/sdk.py#L423-L452)

## Detailed Component Analysis

### Event Model and Types
Events follow a consistent structure with a type field, timestamp, and data payload. The schema defines standard types including ORDER_UPDATE, TRADE_REPORT, and ERROR. Additional event types may be emitted by the service during connection lifecycle and error conditions.

```mermaid
classDiagram
class EventType {
<<enumeration>>
ORDER_UPDATE
TRADE_REPORT
ERROR
}
class EventMessage {
+EventType type
+float timestamp
+dict data
}
EventMessage --> EventType : "uses"
```

**Diagram sources**
- [models.py:78-92](file://src/qmt_bridge/app/schemas/models.py#L78-L92)

**Section sources**
- [models.py:78-92](file://src/qmt_bridge/app/schemas/models.py#L78-L92)

### Error Notifications (ERROR Type)
Error events are produced in multiple scenarios:
- Order submission failures from QMT.
- Cancel order failures from QMT.
- Disconnection events when QMT loses connectivity.

Each error event includes a type of "ERROR", a timestamp, and a data object containing context such as order identifiers, error codes, and human-readable messages. Clients should inspect the data fields to determine severity and appropriate recovery actions.

Example patterns:
- Order error: Includes order_id, error_id, error_msg, strategy_name, order_remark.
- Cancel error: Includes order_id, order_sysid, error_id, error_msg.
- Disconnection: Includes message indicating disconnection and automatic reconnection initiation.

Recommendations:
- For order errors, validate inputs and account constraints before retrying.
- For cancel errors, check order state and consider re-querying orders.
- For disconnections, rely on service reconnection and monitor INFO events for recovery confirmation.

**Section sources**
- [qmt_handler.py:560-615](file://src/qmt_bridge/app/services/qmt_handler.py#L560-L615)

### Connection Status Updates and Maintenance Notifications
Connection status updates include:
- Disconnection notification with an ERROR event.
- Reconnection success notification with an INFO event containing attempt count.

These events allow clients to maintain accurate connection state and adjust behavior (e.g., pause trading until reconnected).

```mermaid
flowchart TD
Start(["QMT Disconnected"]) --> EmitErr["Emit ERROR event<br/>message='Disconnected, reconnecting...'"]
EmitErr --> ReconnectLoop["Start background reconnect loop"]
ReconnectLoop --> Attempt{"Connect success?"}
Attempt --> |No| Wait["Wait interval"]
Wait --> Attempt
Attempt --> |Yes| EmitInfo["Emit INFO event<br/>message='Reconnected', attempts=N"]
EmitInfo --> SyncMissed["Sync missed orders/trades"]
SyncMissed --> End(["Connected"])
```

**Diagram sources**
- [qmt_handler.py:605-689](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L689)

**Section sources**
- [qmt_handler.py:605-689](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L689)

### Heartbeat Mechanisms and Connection Health Monitoring
- Client-side heartbeat: The SDK configures a WebSocket heartbeat interval to detect dead connections early.
- Server-side health endpoint: A simple GET /health returns a status and a connected flag reflecting QMT connectivity.

Operational guidance:
- Use /health to poll service readiness and underlying QMT connectivity.
- Monitor SDK logs for WebSocket connection closed or error messages.
- Implement client-side timeout and reconnect logic based on heartbeat failures.

**Section sources**
- [sdk.py:423-452](file://src/qmt_bridge/sdk.py#L423-L452)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

### Graceful Disconnection Handling
- WebSocket endpoint catches client disconnects and logs the event.
- Service continues running; queued events remain available for other clients.
- SDK gracefully stops listening when the client sets running=False and cancels tasks.

Best practices:
- Ensure clients handle WebSocketDisconnect and implement exponential backoff on reconnect.
- Avoid tight reconnect loops; respect retry_delay configuration.

**Section sources**
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

### Rate Limiting Warnings and Service Protection
- Concurrency limit: A semaphore restricts concurrent requests to protect backend resources.
- When exceeded, the server responds with 429 Too Many Requests.
- Clients should treat 429 as a signal to back off and retry later.

Note: While 429 is an HTTP response, clients consuming both REST and WebSocket should coordinate backoff strategies to avoid overwhelming the service.

**Section sources**
- [api.py:31-53](file://src/qmt_bridge/app/routers/api.py#L31-L53)

### Event Priority Levels and Retry Mechanisms
- Event priority: The current implementation uses a single queue without explicit priority levels. In high-throughput scenarios, consider prioritizing critical events (e.g., ORDER_ERROR, CANCEL_ERROR) over informational ones.
- Retry mechanisms:
  - HTTP retries: The SDK implements linear backoff retries for 5xx responses and network errors.
  - WebSocket reconnect: The SDK reconnects with configurable delay after connection failures.
  - Service reconnection: The service runs a background loop to reconnect to QMT every fixed interval until successful.

Recommendations:
- For critical events, ensure clients process them promptly and log failures.
- Tune retry_delay and MAX_RETRY_ATTEMPTS based on environment stability.
- Consider adding priority queues if event latency becomes critical.

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:423-452](file://src/qmt_bridge/sdk.py#L423-L452)
- [qmt_handler.py:618-698](file://src/qmt_bridge/app/services/qmt_handler.py#L618-L698)
- [config.py:115-154](file://src/qmt_bridge/app/core/config.py#L115-L154)

## Dependency Analysis
The WebSocket event system depends on:
- QMTService for event generation and reconnection.
- FastAPI router for WebSocket transport and concurrency control.
- SDK for client-side consumption, heartbeat, and retry.
- Configuration for timeouts and operational parameters.

```mermaid
graph LR
Config["Config (timeouts, retries)"] --> API["Router (concurrency, endpoints)"]
Config --> SDK["SDK (HTTP & WS client)"]
QMT["QMT/xtquant"] --> Handler["QMTService"]
Handler --> API
API --> WS["WebSocket /ws/events"]
SDK --> WS
```

**Diagram sources**
- [config.py:107-154](file://src/qmt_bridge/app/core/config.py#L107-L154)
- [api.py:31-53](file://src/qmt_bridge/app/routers/api.py#L31-L53)
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [sdk.py:62-81](file://src/qmt_bridge/sdk.py#L62-L81)

**Section sources**
- [config.py:107-154](file://src/qmt_bridge/app/core/config.py#L107-L154)
- [api.py:31-53](file://src/qmt_bridge/app/routers/api.py#L31-L53)
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)
- [sdk.py:62-81](file://src/qmt_bridge/sdk.py#L62-L81)

## Performance Considerations
- Queue polling: The WebSocket endpoint polls a thread-safe queue with short sleeps; this is simple but not optimal for very high event rates.
- Concurrency limits: Protects backend from overload; tune MAX_CONCURRENT_REQUESTS based on capacity.
- Retries: Linear backoff avoids thundering herds; adjust retry_delay for your environment.
- Heartbeats: Prevent stale connections; tune heartbeat intervals to balance detection speed and overhead.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- No events received: Verify WebSocket connection and SDK heartbeat; check /health for service connectivity.
- Frequent disconnects: Inspect QMT logs and network stability; adjust retry_delay and MAX_RETRY_ATTEMPTS.
- Rate limiting (429): Reduce request frequency or increase MAX_CONCURRENT_REQUESTS cautiously.
- Order/cancel errors: Validate order parameters and account constraints; re-query orders to reconcile state.

Operational tips:
- Log and monitor ERROR and INFO events for connection lifecycle.
- Use SDK examples to test event reception and callback routing.

**Section sources**
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [api.py:31-53](file://src/qmt_bridge/app/routers/api.py#L31-L53)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)

## Conclusion
The QMT Bridge provides a robust WebSocket event system for real-time trading updates, error notifications, and connection status. Errors are clearly structured with contextual data, enabling precise client-side handling. Heartbeats and health endpoints support reliable monitoring. Reconnection logic ensures resilience, while concurrency limits protect service stability. For production deployments, tune timeouts, retries, and queue strategies to match workload characteristics.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Example Event Structures
- ORDER_UPDATE: Contains order_id, status, stock_code, volume, strategy_name, order_remark.
- TRADE_REPORT: Contains order_id, stock_code, traded_price, traded_volume, traded_time.
- ERROR: Contains message or detailed error fields depending on source (order error, cancel error, disconnection).
- INFO: Contains message and metadata such as reconnect attempts.

Clients should parse the type field and branch handling accordingly.

**Section sources**
- [qmt_handler.py:489-581](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L581)
- [qmt_handler.py:605-689](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L689)
- [models.py:78-92](file://src/qmt_bridge/app/schemas/models.py#L78-L92)