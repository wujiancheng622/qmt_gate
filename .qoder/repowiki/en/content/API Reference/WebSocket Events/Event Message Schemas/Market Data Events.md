# Market Data Events

<cite>
**Referenced Files in This Document**
- [main.py](file://src/qmt_bridge/main.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [reference.md](file://docs/api/reference.md)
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
This document explains the market data and event capabilities exposed by the QMT Bridge service, focusing on:
- Real-time events delivered over WebSocket (order updates, trade reports, asset changes, errors, info)
- On-demand market data endpoints for quotes, ticks, K-lines, and batch market data
- Event structures, timestamps, frequency considerations, freshness guarantees, and session handling
- Instrument/market filtering via HTTP APIs and subscription endpoints
- Performance optimization strategies for high-frequency processing

The system bridges a Windows/QMT environment to standard HTTP and WebSocket interfaces, with an SDK that simplifies client usage.

## Project Structure
At a high level:
- FastAPI application exposes REST and WebSocket endpoints
- A service layer adapts QMT/xtquant calls and emits events into a thread-safe queue
- A WebSocket endpoint fans out queued events to connected clients
- An SDK provides convenient methods including a long-lived WebSocket listener

```mermaid
graph TB
Client["Client App"] --> SDK["QMTClient SDK"]
SDK --> API["FastAPI Router<br/>REST + WS /ws/events"]
API --> Service["QMTService<br/>Order/Market/Data"]
Service --> QMT["QMT/xtquant"]
Service --> Queue["Thread-safe Queue"]
API --> Queue
Queue --> API
API --> Client
```

**Diagram sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:35-75](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L75)
- [sdk.py:62-82](file://src/qmt_bridge/sdk.py#L62-L82)

**Section sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [api.py:102-103](file://src/qmt_bridge/app/routers/api.py#L102-L103)

## Core Components
- QMTService: Central adapter to QMT/xtquant; manages connection lifecycle, trading operations, market data retrieval, and event callbacks that enqueue events.
- API Router: Exposes REST endpoints for market data and order management, plus a WebSocket endpoint that pushes queued events to clients.
- SDK: Provides synchronous-like async methods and a WebSocket listener that routes events to user callbacks.
- Models: Defines shared request/response schemas and event message structure.
- Config: Centralized configuration for timeouts, concurrency limits, and runtime behavior.

Key responsibilities relevant to market data events:
- Enqueueing events from QMT callbacks (orders, trades, assets, errors)
- Streaming events to WebSocket clients
- Providing on-demand tick and market data endpoints

**Section sources**
- [qmt_handler.py:35-75](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L75)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [models.py:78-92](file://src/qmt_bridge/app/schemas/models.py#L78-L92)

## Architecture Overview
The event flow is driven by QMT callbacks, which are translated into standardized messages and pushed through a queue to WebSocket clients. Market data can also be fetched on demand via REST endpoints.

```mermaid
sequenceDiagram
participant QMT as "QMT/xtquant"
participant Svc as "QMTService"
participant Q as "Queue"
participant WS as "WebSocket Endpoint"
participant C as "Client"
QMT->>Svc : Callback (order/trade/asset/error)
Svc->>Q : enqueue(event)
loop Poll
WS->>Q : get_nowait()
alt event available
Q-->>WS : event
WS->>C : send_json(event)
else no event
WS->>WS : sleep(0.01)
end
end
```

**Diagram sources**
- [qmt_handler.py:489-581](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L581)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

## Detailed Component Analysis

### WebSocket Event Stream
- Endpoint: ws://host:port/api/v1/ws/events
- Events are produced by QMT callbacks and enqueued; the WebSocket endpoint polls the queue and forwards events to clients.
- Event envelope follows a consistent structure with type, timestamp, and data fields.

Event types currently supported:
- ORDER_UPDATE: Order status changes
- TRADE_REPORT: Trade execution details
- ASSET_UPDATE: Account asset changes
- ERROR: Errors such as disconnection or operation failures
- INFO: Operational information such as reconnection success

Timestamps:
- Events include a numeric timestamp field representing seconds since epoch at the time of creation.

Example event shapes (described without code):
- ORDER_UPDATE: includes order_id, status, stock_code, volume, strategy_name, order_remark
- TRADE_REPORT: includes order_id, stock_code, traded_price, traded_volume, traded_time
- ASSET_UPDATE: includes account_id, cash, market_value, total_asset
- ERROR/INFO: includes a message describing the condition

SDK integration:
- The SDK connects to the same WebSocket URL and routes events to registered callbacks based on event type.

**Section sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:489-581](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L581)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [models.py:78-92](file://src/qmt_bridge/app/schemas/models.py#L78-L92)
- [reference.md:216-223](file://docs/api/reference.md#L216-L223)

### Tick and Quote Data (On-Demand)
- Latest tick per instrument: GET /api/v1/tick?stock_code=...
- Single-instrument bars (K-lines): GET /api/v1/market_data?stock_code=...&period=...&count=...
- Batch market data: POST /api/v1/market_data/batch with stock_list, field_list, period, time range, count, dividend_type, fill_data
- Full market subscription: POST /api/v1/subscribe/whole_quote with market_list

Tick response:
- Returns the latest tick snapshot for the requested instrument using underlying xtdata fields.

Bar response:
- Returns a list of bars per instrument with fields like time, open, high, low, close, volume, amount, settle, open_interest.

Batch response:
- Returns a mapping from stock_code to a list of bar objects.

Full market subscription:
- Subscribes to full market tick stream for specified markets (requires appropriate permissions).

**Section sources**
- [api.py:144-166](file://src/qmt_bridge/app/routers/api.py#L144-L166)
- [api.py:290-295](file://src/qmt_bridge/app/routers/api.py#L290-L295)
- [api.py:315-329](file://src/qmt_bridge/app/routers/api.py#L315-L329)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:252-263](file://src/qmt_bridge/app/services/qmt_handler.py#L252-L263)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)
- [reference.md:196-213](file://docs/api/reference.md#L196-L213)

### Event Frequency, Freshness, and Session Handling
- Event frequency:
  - Driven by QMT callback cadence. The WebSocket endpoint polls the queue with a short sleep interval, so latency depends on queue size and client consumption speed.
- Data freshness:
  - Tick and bar endpoints return the latest available data from xtdata at call time.
  - For minute-level periods, historical download may be triggered automatically to ensure availability.
- Market session handling:
  - Trading calendar endpoints provide precise trading days for SH/SZ markets.
  - Reconnection logic ensures continuity: on disconnect, the service attempts to reconnect, notifies clients, and syncs missed orders/trades after recovery.

**Section sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)
- [api.py:192-239](file://src/qmt_bridge/app/routers/api.py#L192-L239)

### Event Filtering Mechanisms
- Instrument filtering:
  - Use GET /api/v1/tick?stock_code=... for a specific instrument’s latest tick.
  - Use GET /api/v1/market_data?stock_code=... for a single instrument’s bars.
  - Use POST /api/v1/market_data/batch with stock_list to filter multiple instruments.
- Market filtering:
  - Use POST /api/v1/subscribe/whole_quote with market_list to subscribe to full market streams for selected markets.
- Sector-based selection:
  - Retrieve sector lists and their constituent stocks to build targeted subscriptions or queries.

**Section sources**
- [api.py:144-166](file://src/qmt_bridge/app/routers/api.py#L144-L166)
- [api.py:169-182](file://src/qmt_bridge/app/routers/api.py#L169-L182)
- [api.py:290-295](file://src/qmt_bridge/app/routers/api.py#L290-L295)
- [api.py:315-329](file://src/qmt_bridge/app/routers/api.py#L315-L329)

### Performance Optimization Strategies
- Concurrency control:
  - Requests are limited by a semaphore to protect the underlying QMT environment.
- Timeouts:
  - Per-operation and per-API timeouts prevent blocking and resource exhaustion.
- Queue polling:
  - WebSocket uses non-blocking queue reads with brief sleeps to balance CPU usage and latency.
- Batch operations:
  - Prefer batch market data endpoints to reduce network overhead when retrieving multiple instruments.
- SDK retry and backoff:
  - HTTP requests implement retry with linear backoff for transient server errors.
- Reconnection and deduplication:
  - Service reconnects automatically and syncs missed orders/trades to avoid gaps.

**Section sources**
- [api.py:31-53](file://src/qmt_bridge/app/routers/api.py#L31-L53)
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [qmt_handler.py:617-754](file://src/qmt_bridge/app/services/qmt_handler.py#L617-L754)

## Dependency Analysis
```mermaid
graph LR
Main["main.py"] --> Router["routers/api.py"]
Router --> Handler["services/qmt_handler.py"]
Router --> Models["schemas/models.py"]
Router --> Config["core/config.py"]
SDK["sdk.py"] --> Router
Handler --> QMT["QMT/xtquant"]
```

**Diagram sources**
- [main.py:23-25](file://src/qmt_bridge/main.py#L23-L25)
- [api.py:22-27](file://src/qmt_bridge/app/routers/api.py#L22-L27)
- [qmt_handler.py:14-25](file://src/qmt_bridge/app/services/qmt_handler.py#L14-L25)
- [sdk.py:21-24](file://src/qmt_bridge/sdk.py#L21-L24)

**Section sources**
- [main.py:23-25](file://src/qmt_bridge/main.py#L23-L25)
- [api.py:22-27](file://src/qmt_bridge/app/routers/api.py#L22-L27)
- [qmt_handler.py:14-25](file://src/qmt_bridge/app/services/qmt_handler.py#L14-L25)
- [sdk.py:21-24](file://src/qmt_bridge/sdk.py#L21-L24)

## Performance Considerations
- Use batch endpoints for multi-instrument data to minimize round trips.
- Tune MAX_CONCURRENT_REQUESTS and timeouts according to your environment capacity.
- Avoid excessive WebSocket consumers; each consumer duplicates event delivery.
- Monitor queue depth and client processing time to prevent backpressure.
- Leverage trading calendar to schedule heavy data loads outside active sessions.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and remedies:
- No events received:
  - Verify WebSocket connection and that QMT is connected.
  - Check that QMT callbacks are enabled by subscription and that the service is running.
- Stale or missing tick data:
  - Ensure history data is downloaded for intraday periods if required.
  - Confirm correct stock_code and market context.
- Frequent disconnects:
  - Observe ERROR/INFO events indicating reconnection attempts.
  - Validate network stability and QMT terminal availability.
- High CPU usage:
  - Reduce number of WebSocket clients or increase poll sleep if acceptable.
  - Use batch endpoints instead of many small requests.

**Section sources**
- [qmt_handler.py:605-754](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L754)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

## Conclusion
The QMT Bridge provides a robust bridge between QMT/xtquant and modern HTTP/WebSocket clients. It delivers real-time order/trade/asset events, supports on-demand tick and bar data, and offers batch and subscription endpoints for flexible market data access. With built-in concurrency controls, timeouts, and reconnection logic, it is suitable for production environments where reliability and performance matter.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Event Message Schema
- All events follow a common envelope:
  - type: one of ORDER_UPDATE, TRADE_REPORT, ASSET_UPDATE, ERROR, INFO
  - timestamp: numeric seconds since epoch
  - data: object containing event-specific fields

**Section sources**
- [models.py:78-92](file://src/qmt_bridge/app/schemas/models.py#L78-L92)

### WebSocket Connection Details
- URL: ws://host:port/api/v1/ws/events
- Behavior: persistent connection; events are pushed as they arrive; client should handle reconnections.

**Section sources**
- [sdk.py:71-74](file://src/qmt_bridge/sdk.py#L71-L74)
- [reference.md:216-223](file://docs/api/reference.md#L216-L223)

### Market Data Endpoints Summary
- Latest tick: GET /api/v1/tick?stock_code=...
- Bars: GET /api/v1/market_data?stock_code=...&period=...&count=...
- Batch bars: POST /api/v1/market_data/batch
- Full market subscription: POST /api/v1/subscribe/whole_quote
- Trading calendar: GET /api/v1/trading_calendar?market=SH|SZ&start_time=&end_time=

**Section sources**
- [api.py:144-166](file://src/qmt_bridge/app/routers/api.py#L144-L166)
- [api.py:290-295](file://src/qmt_bridge/app/routers/api.py#L290-L295)
- [api.py:315-329](file://src/qmt_bridge/app/routers/api.py#L315-L329)
- [api.py:192-239](file://src/qmt_bridge/app/routers/api.py#L192-L239)