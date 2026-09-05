# Account Operations

<cite>
**Referenced Files in This Document**
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [reference.md](file://docs/api/reference.md)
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
This document provides detailed API documentation for account-related endpoints, focusing on:
- GET /api/v1/assets: retrieving account information including cash, market_value, and total_asset fields with their data types and meanings
- GET /api/v1/positions: querying current holdings with position details, quantities, and valuation information
It also explains the relationship between assets and positions in portfolio management, real-time versus delayed data considerations, integration patterns with trading operations, practical workflows for portfolio monitoring, risk assessment, and performance tracking, and error handling for unavailable QMT connections and data synchronization issues.

## Project Structure
The QMT Bridge exposes a FastAPI HTTP service that wraps the Windows/QMT environment’s xtquant capabilities. The relevant layers for account operations are:
- Router layer: defines REST endpoints under /api/v1
- Service layer: adapts to xtquant and manages connection lifecycle
- Schema models: define request/response contracts
- SDK: client-side wrapper for easy consumption

```mermaid
graph TB
Client["Client App"] --> Router["FastAPI Router<br/>GET /assets, GET /positions"]
Router --> Service["QMTService<br/>get_assets(), get_positions()"]
Service --> XTQuant["xtquant (QMT)"]
Service --> Queue["Event Queue<br/>for WebSocket events"]
Router --> Config["Settings<br/>timeouts, concurrency limits"]
```

**Diagram sources**
- [api.py:120-141](file://src/qmt_bridge/app/routers/api.py#L120-L141)
- [qmt_handler.py:129-166](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L166)
- [config.py:107-137](file://src/qmt_bridge/app/core/config.py#L107-L137)

**Section sources**
- [README.md:1-78](file://README.md#L1-L78)
- [reference.md:1-240](file://docs/api/reference.md#L1-L240)

## Core Components
- Asset response model:
  - cash: float — available cash balance
  - market_value: float — market value of holdings
  - total_asset: float — total asset value; computed as cash + market_value when not provided by the underlying system
- Position model:
  - stock_code: string — security code
  - volume: integer — holding quantity
  - can_use_volume: integer — tradable portion of the holding
  - open_price: float — average open price
  - market_value: float — market value of the position

These models are defined in the schema module and used by both server responses and the Python SDK.

**Section sources**
- [models.py:60-76](file://src/qmt_bridge/app/schemas/models.py#L60-L76)
- [reference.md:60-72](file://docs/api/reference.md#L60-L72)

## Architecture Overview
The account endpoints follow a layered architecture:
- Router validates requests and enforces global concurrency and timeouts
- Service calls xtquant to fetch live account state
- Responses are normalized into JSON-friendly structures

```mermaid
sequenceDiagram
participant C as "Client"
participant R as "Router (/assets)"
participant S as "QMTService.get_assets()"
participant X as "xtquant"
C->>R : GET /api/v1/assets
R->>S : call get_assets()
S->>X : query_stock_asset(account)
X-->>S : asset object or None
alt asset available
S-->>R : asset object
R-->>C : {cash, market_value, total_asset}
else asset unavailable
S-->>R : raises RuntimeError
R-->>C : 503 QMT asset query unavailable
end
```

**Diagram sources**
- [api.py:120-134](file://src/qmt_bridge/app/routers/api.py#L120-L134)
- [qmt_handler.py:129-140](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L140)

```mermaid
sequenceDiagram
participant C as "Client"
participant R as "Router (/positions)"
participant S as "QMTService.get_positions()"
participant X as "xtquant"
C->>R : GET /api/v1/positions
R->>S : call get_positions()
S->>X : query_stock_positions(account)
X-->>S : list of positions or None
alt positions available
S-->>R : list of position dicts
R-->>C : {positions : [...]}
else positions unavailable
S-->>R : raises RuntimeError
R-->>C : 503 QMT position query unavailable
end
```

**Diagram sources**
- [api.py:136-141](file://src/qmt_bridge/app/routers/api.py#L136-L141)
- [qmt_handler.py:142-166](file://src/qmt_bridge/app/services/qmt_handler.py#L142-L166)

## Detailed Component Analysis

### GET /api/v1/assets
- Purpose: Retrieve account snapshot including cash, market_value, and total_asset
- Request: GET /api/v1/assets
- Response fields:
  - cash: float — available cash balance
  - market_value: float — market value of all holdings
  - total_asset: float — total asset value; defaults to cash + market_value if not returned by the underlying system
- Behavior:
  - Calls QMTService.get_assets()
  - If assets is None, returns 503 with detail “QMT asset query unavailable”
  - Normalizes values to float for safe JSON serialization

Error mapping:
- 503: QMT asset query unavailable (when underlying query returns None)
- 504: API request timeout (outer wrapper)
- 500: Internal server error (unhandled exceptions)
- 429: Too many concurrent requests (global semaphore)

Practical usage:
- Use this endpoint to compute daily PnL, track equity curve, and monitor liquidity via cash levels.

**Section sources**
- [api.py:120-134](file://src/qmt_bridge/app/routers/api.py#L120-L134)
- [qmt_handler.py:129-140](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L140)
- [models.py:60-66](file://src/qmt_bridge/app/schemas/models.py#L60-L66)
- [reference.md:60-68](file://docs/api/reference.md#L60-L68)

### GET /api/v1/positions
- Purpose: Query current holdings with per-position details
- Request: GET /api/v1/positions
- Response:
  - positions: array of objects, each containing:
    - stock_code: string
    - volume: integer
    - can_use_volume: integer
    - open_price: float
    - market_value: float
- Behavior:
  - Calls QMTService.get_positions()
  - Returns empty list if no positions exist
  - Raises RuntimeError if underlying query fails; router maps to 503

Error mapping:
- 503: QMT position query unavailable
- 504: API request timeout
- 500: Internal server error
- 429: Too many concurrent requests

Practical usage:
- Aggregate position-level market_value to reconcile with assets.market_value
- Monitor concentration risk by summing exposures per sector or factor

**Section sources**
- [api.py:136-141](file://src/qmt_bridge/app/routers/api.py#L136-L141)
- [qmt_handler.py:142-166](file://src/qmt_bridge/app/services/qmt_handler.py#L142-L166)
- [models.py:68-76](file://src/qmt_bridge/app/schemas/models.py#L68-L76)
- [reference.md:69-72](file://docs/api/reference.md#L69-L72)

### Relationship Between Assets and Positions
- Assets represent the overall financial state:
  - cash: liquid funds available for trading
  - market_value: aggregate market value of all positions
  - total_asset: typically cash + market_value; may be sourced from the broker or derived
- Positions provide granular exposure:
  - Each position includes quantity, cost basis, and individual market value
- Reconciliation:
  - Sum(positions[].market_value) should equal assets.market_value within rounding tolerance
  - Discrepancies indicate timing differences, corporate actions, or data sync delays

Portfolio monitoring workflow:
- Periodically poll /assets and /positions
- Compute realized/unrealized PnL using open_price vs latest prices
- Track turnover and drawdowns over time

Risk assessment workflow:
- Compute per-position VaR or stress scenarios using position volumes and volatilities
- Check concentration thresholds across sectors or single names

Performance tracking workflow:
- Maintain a time series of total_asset to build equity curves
- Attribute returns to positions and trades using order/trade history

**Section sources**
- [qmt_handler.py:129-166](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L166)
- [reference.md:60-72](file://docs/api/reference.md#L60-L72)

### Real-Time vs Delayed Data Considerations
- Assets and positions are fetched on-demand from QMT; they reflect the latest known state at query time
- Market data endpoints support historical K-lines and tick snapshots; minute-level data may trigger background downloads before returning results
- For near-real-time updates, use the WebSocket event stream to receive order updates, trade reports, and asset updates without polling

Integration pattern:
- Combine periodic polling of /assets and /positions with WebSocket events for low-latency reactions to order/trade changes
- Cache recent bars from market data endpoints to avoid repeated downloads

**Section sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [reference.md:75-124](file://docs/api/reference.md#L75-L124)

### Integration Patterns with Trading Operations
- Order submission flow:
  - POST /orders creates an order; subsequent status changes arrive via WebSocket ORDER_UPDATE events
  - Poll GET /orders to retrieve order history and filter cancelable orders
- Trade execution flow:
  - Trades appear via WebSocket TRADE_REPORT events and can be retrieved via GET /trades
- Risk controls:
  - Enforce pre-trade checks against available cash (from /assets) and position limits (from /positions)
  - Use TRADING_ENABLED flag to gate trading endpoints in non-production environments

**Section sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [api.py:252-265](file://src/qmt_bridge/app/routers/api.py#L252-L265)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)
- [reference.md:14-72](file://docs/api/reference.md#L14-L72)

## Dependency Analysis
- Router depends on:
  - Settings for timeouts and concurrency limits
  - QMTService for business logic and data access
- QMTService depends on:
  - xtquant for QMT connectivity
  - Event queue for WebSocket broadcasting
- Models define shared contracts consumed by both server and SDK

```mermaid
graph LR
Router["Router<br/>api.py"] --> Settings["Settings<br/>config.py"]
Router --> Service["QMTService<br/>qmt_handler.py"]
Service --> XT["xtquant"]
Service --> Queue["Queue"]
Router --> Models["Models<br/>models.py"]
SDK["SDK<br/>sdk.py"] --> Models
SDK --> Router
```

**Diagram sources**
- [api.py:15-27](file://src/qmt_bridge/app/routers/api.py#L15-L27)
- [qmt_handler.py:14-26](file://src/qmt_bridge/app/services/qmt_handler.py#L14-L26)
- [models.py:12-14](file://src/qmt_bridge/app/schemas/models.py#L12-L14)
- [sdk.py:21-24](file://src/qmt_bridge/sdk.py#L21-L24)

**Section sources**
- [config.py:107-137](file://src/qmt_bridge/app/core/config.py#L107-L137)
- [qmt_handler.py:35-74](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L74)

## Performance Considerations
- Concurrency control:
  - Global semaphore limits concurrent requests to protect the Windows VM and QMT terminal
  - Excess requests receive 429 Too Many Requests; clients should implement backoff
- Timeouts:
  - Per-operation timeout protects slow QMT calls
  - API-level timeout caps end-to-end latency
- Data freshness:
  - Minute-level K-line data may require initial download; consider pre-downloading via dedicated endpoint
- Batch queries:
  - Use batch market data endpoints to reduce network overhead when fetching multiple instruments

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common errors and resolutions:
- 503 QMT asset query unavailable:
  - Cause: QMT not connected or underlying query returned None
  - Action: Verify QMT connection; check logs; retry after reconnection
- 503 QMT position query unavailable:
  - Cause: Same as above for positions
  - Action: Ensure QMT is connected; retry
- 504 Timeout:
  - Cause: Operation or API exceeded configured timeout
  - Action: Increase timeouts or investigate slow QMT responses
- 429 Too Many Requests:
  - Cause: Concurrent request limit reached
  - Action: Implement client-side backoff and reduce request rate
- WebSocket disconnections:
  - Cause: Network issues or QMT disconnect
  - Action: Reconnect automatically; handle ERROR events; resume event processing

Reconnection and synchronization:
- On disconnect, the service starts a background reconnect loop
- After reconnection, it synchronizes missed orders and trades to ensure consistency
- Clients should handle INFO events indicating successful reconnection and resynchronize state if necessary

**Section sources**
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)
- [qmt_handler.py:605-755](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L755)
- [reference.md:225-240](file://docs/api/reference.md#L225-L240)

## Conclusion
The account endpoints provide a robust interface to monitor and manage portfolios through standardized JSON responses. By combining periodic polling of assets and positions with real-time WebSocket events, systems can achieve accurate portfolio monitoring, timely risk assessment, and reliable performance tracking. Proper error handling and reconnection logic ensure resilience against transient QMT connectivity issues.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### API Reference Summary
- GET /api/v1/assets:
  - Response: {cash: float, market_value: float, total_asset: float}
- GET /api/v1/positions:
  - Response: {positions: [{stock_code, volume, can_use_volume, open_price, market_value}, ...]}

**Section sources**
- [reference.md:60-72](file://docs/api/reference.md#L60-L72)

### SDK Usage Notes
- Use QMTClient methods get_assets() and get_positions() to interact with the endpoints
- Handle retries and timeouts via QMTClientConfig parameters
- Subscribe to WebSocket events for real-time order and trade updates

**Section sources**
- [sdk.py:153-167](file://src/qmt_bridge/sdk.py#L153-L167)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)