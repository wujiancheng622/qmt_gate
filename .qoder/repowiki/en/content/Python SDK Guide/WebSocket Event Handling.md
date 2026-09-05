# WebSocket Event Handling

<cite>
**Referenced Files in This Document**
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [client_usage.py](file://examples/client_usage.py)
- [main.py](file://src/qmt_bridge/main.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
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
This document explains how the QMT Gate SDK handles real-time events via WebSocket. It focuses on:
- Establishing and maintaining a long-lived connection with listen_events()
- Registering callbacks for order updates and trade reports
- Understanding event message formats
- Handling connection errors, automatic reconnection, and graceful shutdown
- Implementing async callbacks and integrating with trading strategies
- Monitoring connections, heartbeat behavior, and troubleshooting common issues

The system consists of:
- A FastAPI server that exposes HTTP APIs and a WebSocket endpoint for event streaming
- A service layer that bridges to the QMT/xtquant engine and pushes events into a thread-safe queue
- An SDK client that connects to the server’s WebSocket stream and dispatches events to user-defined handlers

## Project Structure
At a high level:
- The server exposes a WebSocket endpoint at /api/v1/ws/events
- The QMT service pushes events (orders, trades, errors, info) into a shared queue
- The server reads from the queue and sends JSON messages to connected clients
- The SDK client opens a WebSocket connection, listens for messages, and invokes registered callbacks

```mermaid
graph TB
Client["Client App<br/>SDK listener"] --> WS["FastAPI WebSocket<br/>/api/v1/ws/events"]
WS --> Queue["Thread-safe Queue<br/>in QMTService"]
Queue --> QMT["QMT Service<br/>XtQuantTrader callbacks"]
QMT --> Engine["QMT/xtquant Engine"]
```

**Diagram sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:489-581](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L581)
- [qmt_handler.py:605-689](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L689)

**Section sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:489-581](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L581)
- [qmt_handler.py:605-689](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L689)

## Core Components
- QMTClient.listen_events(): Opens a persistent WebSocket connection to the server and processes incoming messages. It supports both synchronous and asynchronous callback functions.
- Callbacks:
  - on_order_update(data): Receives order status changes
  - on_trade_report(data): Receives trade execution reports
- Server WebSocket endpoint: Reads events from a queue and forwards them to clients
- QMTService: Bridges QMT/xtquant callbacks into a queue; includes auto-reconnect and missed-data sync

Key responsibilities:
- Connection lifecycle management (connect, reconnect, stop)
- Event routing by type
- Error handling and logging
- Heartbeat configuration for connection health

**Section sources**
- [sdk.py:62-82](file://src/qmt_bridge/sdk.py#L62-L82)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:489-581](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L581)

## Architecture Overview
The end-to-end flow for real-time events:

```mermaid
sequenceDiagram
participant QMT as "QMT/xtquant"
participant Svc as "QMTService"
participant API as "FastAPI WS Endpoint"
participant SDK as "QMTClient"
participant User as "User Callbacks"
QMT->>Svc : "on_stock_order / on_stock_trade"
Svc->>Svc : "Build event dict"
Svc->>API : "Put event into queue"
API->>API : "Poll queue.get_nowait()"
API-->>SDK : "Send JSON event"
SDK->>SDK : "_handle_event(event)"
alt ORDER_UPDATE
SDK->>User : "on_order_update(data)"
else TRADE_REPORT
SDK->>User : "on_trade_report(data)"
else ERROR/INFO
SDK->>User : "Ignore or handle generic"
end
```

**Diagram sources**
- [qmt_handler.py:489-581](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L581)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [sdk.py:454-470](file://src/qmt_bridge/sdk.py#L454-L470)

## Detailed Component Analysis

### QMTClient.listen_events()
Purpose:
- Establish a long-lived WebSocket connection to ws://{host}:{port}/api/v1/ws/events
- Continuously read messages and route them to registered callbacks
- Support both sync and async callbacks
- Manage connection lifecycle with running flag and retry logic

Behavior:
- Sets self.running = True before connecting
- Uses aiohttp with no total timeout but socket connect timeout
- Configures a 30-second heartbeat for connection liveness
- On TEXT messages, parses JSON and calls _handle_event
- On ERROR messages, logs and breaks out of the loop
- On exceptions, logs and retries after a delay based on retry_delay

Graceful shutdown:
- Call stop() to set self.running = False, which exits the while loop
- In examples, tasks are cancelled and running is cleared to ensure clean exit

Error handling:
- Logs warnings on connection failures
- Implements exponential backoff-like delay using retry_delay

Heartbeat:
- Heartbeat is configured at the WebSocket session level to detect dead connections early

Practical usage:
- Register on_order_update and on_trade_report before starting listen_events()
- Run listen_events() in a background task

**Section sources**
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)

### Callback Registration and Event Routing
Registration:
- Assign callable functions to client.on_order_update and client.on_trade_report
- Both sync and async callables are supported; async results are awaited

Routing:
- _handle_event inspects event.type
- For ORDER_UPDATE, invokes on_order_update with data
- For TRADE_REPORT, invokes on_trade_report with data
- Other types (e.g., ERROR, INFO) are ignored by default

Example patterns:
- Simple print-based handlers for debugging
- Strategy integration where callbacks update positions, trigger orders, or log metrics

**Section sources**
- [sdk.py:454-470](file://src/qmt_bridge/sdk.py#L454-L470)
- [client_usage.py:241-249](file://examples/client_usage.py#L241-L249)

### Server WebSocket Endpoint
Responsibilities:
- Accepts WebSocket connections at /api/v1/ws/events
- Polls the shared queue for events and sends them as JSON
- Handles disconnects gracefully

Implementation notes:
- Uses queue.get_nowait() to avoid blocking
- Sleeps briefly when queue is empty to reduce CPU usage
- Logs disconnections

Connection monitoring:
- The endpoint relies on the underlying WebSocket transport and heartbeat configured by the client

**Section sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

### QMTService Event Generation and Auto-Reconnect
Event generation:
- on_stock_order builds an ORDER_UPDATE event and enqueues it
- on_stock_trade builds a TRADE_REPORT event and enqueues it
- on_order_error and on_cancel_error produce error events
- on_asset_update produces asset change events
- All events include type, timestamp, and structured data

Auto-reconnect:
- on_disconnected triggers a background reconnect thread
- Reconnect attempts every 5 seconds until successful
- On success, subscribes again, replaces trader instance, sets connected = True
- Emits an INFO event with reconnection details
- Syncs missed orders and trades after reconnect using query methods and deduplication sets

Deduplication:
- Tracks pushed order IDs and trade keys to avoid duplicates after reconnect

Graceful shutdown:
- stop() stops reconnect thread and underlying trader

**Section sources**
- [qmt_handler.py:489-581](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L581)
- [qmt_handler.py:605-689](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L689)
- [qmt_handler.py:699-754](file://src/qmt_bridge/app/services/qmt_handler.py#L699-L754)

### Event Message Formats
Standard structure:
- type: One of ORDER_UPDATE, TRADE_REPORT, ERROR, INFO, ASSET_UPDATE
- timestamp: Float time value
- data: Object containing fields relevant to the event type

ORDER_UPDATE data fields:
- order_id, status, stock_code, volume, strategy_name, order_remark

TRADE_REPORT data fields:
- order_id, stock_code, traded_price, traded_volume, traded_time

ERROR data fields:
- message describing the issue (e.g., disconnected, reconnecting)

INFO data fields:
- message and attempt count after reconnect

ASSET_UPDATE data fields:
- account_id, cash, market_value, total_asset

These structures are produced by QMTService and consumed by the SDK client.

**Section sources**
- [qmt_handler.py:500-512](file://src/qmt_bridge/app/services/qmt_handler.py#L500-L512)
- [qmt_handler.py:523-534](file://src/qmt_bridge/app/services/qmt_handler.py#L523-L534)
- [qmt_handler.py:548-558](file://src/qmt_bridge/app/services/qmt_handler.py#L548-L558)
- [qmt_handler.py:570-581](file://src/qmt_bridge/app/services/qmt_handler.py#L570-L581)
- [qmt_handler.py:612-615](file://src/qmt_bridge/app/services/qmt_handler.py#L612-L615)
- [qmt_handler.py:681-685](file://src/qmt_bridge/app/services/qmt_handler.py#L681-L685)
- [models.py:78-92](file://src/qmt_bridge/app/schemas/models.py#L78-L92)

### Error Handling During Connection Failures
Client-side:
- listen_events catches exceptions during connection and logs warnings
- Retries after a delay derived from retry_delay
- Breaks on WebSocket-level errors and exits the loop

Server-side:
- WebSocketDisconnect handled gracefully
- Errors from QMT operations mapped to appropriate HTTP status codes for REST endpoints
- Health endpoint exposes connected status for monitoring

Recovery:
- QMTService automatically reconnects and emits INFO events
- Missed orders/trades are synced post-reconnect

**Section sources**
- [sdk.py:449-452](file://src/qmt_bridge/sdk.py#L449-L452)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:605-689](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L689)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

### Automatic Reconnection Logic
Mechanism:
- Background thread attempts reconnection every 5 seconds
- Creates new XtQuantTrader instance per attempt
- Subscribes to account upon success
- Emits INFO event with attempt count
- Syncs missed orders and trades using query methods and deduplication sets

Controls:
- Stop signal via threading.Event to terminate reconnect loop
- Safe replacement of trader instance with minimal downtime

**Section sources**
- [qmt_handler.py:618-689](file://src/qmt_bridge/app/services/qmt_handler.py#L618-L689)
- [qmt_handler.py:699-754](file://src/qmt_bridge/app/services/qmt_handler.py#L699-L754)

### Graceful Shutdown Procedures
Client-side:
- Set running = False to exit listen_events loop
- Cancel listening task and await cancellation to release resources

Server-side:
- FastAPI lifespan stops QMTService on shutdown
- Health endpoint indicates connection state

Best practices:
- Ensure all tasks are cancelled properly
- Avoid leaving open sessions or threads

**Section sources**
- [sdk.py:472-476](file://src/qmt_bridge/sdk.py#L472-L476)
- [client_usage.py:255-270](file://examples/client_usage.py#L255-L270)
- [main.py:30-59](file://src/qmt_bridge/main.py#L30-L59)

### Practical Examples and Integration Patterns
Examples:
- Basic registration of on_order_update and on_trade_report
- Running listen_events in a background task
- Stopping the listener cleanly on application exit

Integration tips:
- Use async callbacks for non-blocking processing
- Update strategy state inside callbacks (positions, signals)
- Debounce or batch updates if needed to avoid excessive work
- Log and monitor event throughput for performance tuning

**Section sources**
- [client_usage.py:228-270](file://examples/client_usage.py#L228-L270)

### Connection Monitoring and Heartbeats
Monitoring:
- Health endpoint returns connected status
- INFO events indicate reconnection progress
- Logs capture connection states and errors

Heartbeats:
- Client configures a 30-second heartbeat for the WebSocket session
- Helps detect dead connections quickly and allows timely reconnection

**Section sources**
- [sdk.py:436-440](file://src/qmt_bridge/sdk.py#L436-L440)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [qmt_handler.py:681-685](file://src/qmt_bridge/app/services/qmt_handler.py#L681-L685)

## Dependency Analysis
High-level dependencies:
- SDK depends on aiohttp for WebSocket and HTTP requests
- Server depends on FastAPI for routing and WebSocket handling
- QMTService depends on xtquant for QMT connectivity and callbacks
- Models define shared contracts for requests/responses and events

Coupling:
- QMTService centralizes QMT interactions and event production
- API layer decouples event transport from QMT internals
- SDK abstracts WebSocket details from business logic

Potential circular dependencies:
- None observed; layers are clearly separated

External integrations:
- xtquant/QMT engine for trading and market data
- Environment configuration via settings

```mermaid
graph TB
SDK["QMTClient (sdk.py)"] --> API["FastAPI WS (api.py)"]
API --> QMTS["QMTService (qmt_handler.py)"]
QMTS --> XTQ["xtquant/QMT"]
SDK --> Models["Models (models.py)"]
API --> Models
```

**Diagram sources**
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:489-581](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L581)
- [models.py:78-92](file://src/qmt_bridge/app/schemas/models.py#L78-L92)

**Section sources**
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:489-581](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L581)
- [models.py:78-92](file://src/qmt_bridge/app/schemas/models.py#L78-L92)

## Performance Considerations
- WebSocket polling uses short sleeps to avoid busy-waiting
- Queue-based decoupling prevents blocking QMT callbacks
- Heartbeat helps detect stalled connections early
- Consider upgrading to asyncio.Queue for higher throughput if needed
- Monitor CPU usage and adjust sleep intervals based on event volume
- Batch or throttle strategy logic in callbacks to avoid overload

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- No events received:
  - Verify WebSocket URL and host/port configuration
  - Check health endpoint for connected status
  - Inspect logs for connection errors and reconnection attempts
- Frequent disconnects:
  - Increase heartbeat interval if necessary
  - Review network stability and firewall rules
  - Check QMT service logs for disconnect reasons
- Duplicate events after reconnect:
  - Ensure deduplication sets are working (order IDs and trade keys)
  - Validate that sync_missed_orders runs post-reconnect
- Callback not invoked:
  - Confirm on_order_update/on_trade_report are assigned before listen_events starts
  - Ensure callbacks do not raise unhandled exceptions
- High CPU usage:
  - Adjust queue polling sleep duration
  - Reduce event frequency or implement batching in strategy logic

Operational checks:
- Use health endpoint to verify service readiness
- Monitor INFO and ERROR events for reconnection status
- Enable file logging for detailed diagnostics

**Section sources**
- [sdk.py:449-452](file://src/qmt_bridge/sdk.py#L449-L452)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:605-689](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L689)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

## Conclusion
The QMT Gate SDK provides a robust WebSocket-based event system for real-time order and trade updates. Key strengths include:
- Clear separation between transport (WebSocket), event production (QMTService), and consumption (SDK callbacks)
- Reliable auto-reconnection with missed-data synchronization
- Flexible callback support for both sync and async processing
- Operational visibility through health checks and informative events

For production use, ensure proper configuration of timeouts, heartbeats, and logging, and integrate callbacks carefully to maintain low latency and high reliability.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Configuration Options Relevant to WebSocket and Events
- Host and port determine the WebSocket endpoint address
- Timeouts control connection and request behavior
- Retry delay affects reconnection cadence
- Logging level and file output aid diagnostics

**Section sources**
- [config.py:76-155](file://src/qmt_bridge/app/core/config.py#L76-L155)