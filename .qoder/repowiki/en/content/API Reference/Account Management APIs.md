# Account Management APIs

<cite>
**Referenced Files in This Document**
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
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

## Introduction
This document provides API documentation for account management endpoints that expose portfolio monitoring, asset tracking, and position management capabilities via a QMT bridge service. It focuses on:
- GET /api/v1/assets: retrieve account assets including cash, market_value, and total_asset fields
- GET /api/v1/positions: retrieve current holdings information

It also explains response schemas, data types, field meanings, example workflows, and error handling for unavailable QMT connections and timeout scenarios.

## Project Structure
The account management functionality is implemented across three layers:
- Router layer: defines HTTP endpoints and maps them to service calls with unified error handling and timeouts
- Service layer: interacts with the underlying QMT client to fetch assets and positions
- Schema layer: defines request/response models used by the router and SDK

```mermaid
graph TB
Client["Client"] --> Router["FastAPI Router<br/>GET /assets, /positions"]
Router --> Service["QMTService<br/>get_assets(), get_positions()"]
Service --> QMT["xtquant/QMT"]
Router --> Models["Pydantic Models<br/>AssetResponse, Position"]
```

**Diagram sources**
- [api.py:120-141](file://src/qmt_bridge/app/routers/api.py#L120-L141)
- [qmt_handler.py:129-166](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L166)
- [models.py:60-76](file://src/qmt_bridge/app/schemas/models.py#L60-L76)

**Section sources**
- [api.py:1-101](file://src/qmt_bridge/app/routers/api.py#L1-L101)
- [qmt_handler.py:1-75](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L75)
- [models.py:1-92](file://src/qmt_bridge/app/schemas/models.py#L1-L92)

## Core Components
- Asset retrieval endpoint: GET /api/v1/assets returns cash, market_value, and total_asset as floats
- Position retrieval endpoint: GET /api/v1/positions returns a list of positions with stock_code, volume, can_use_volume, open_price, and market_value
- Unified call wrapper: enforces concurrency limits, per-operation timeouts, and API-level timeouts; maps runtime errors to appropriate HTTP status codes

Key behaviors:
- If QMT connection is unavailable or asset query fails, the assets endpoint returns 503
- Timeouts return 504; generic server errors return 500
- Positions endpoint returns an empty list when there are no holdings

**Section sources**
- [api.py:120-141](file://src/qmt_bridge/app/routers/api.py#L120-L141)
- [api.py:55-101](file://src/qmt_bridge/app/routers/api.py#L55-L101)
- [qmt_handler.py:129-166](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L166)
- [models.py:60-76](file://src/qmt_bridge/app/schemas/models.py#L60-L76)

## Architecture Overview
The account management flow uses a layered architecture:
- The FastAPI router exposes REST endpoints
- Each endpoint delegates to QMTService methods
- QMTService calls xtquant to interact with QMT
- Responses are normalized into JSON-friendly structures

```mermaid
sequenceDiagram
participant C as "Client"
participant R as "Router (/assets)"
participant W as "_call_api()"
participant S as "QMTService.get_assets()"
participant X as "xtquant/QMT"
C->>R : GET /api/v1/assets
R->>W : invoke with timeout and concurrency guard
W->>S : call get_assets()
S->>X : query_stock_asset(account)
X-->>S : asset object or None
alt success
S-->>W : asset object
W-->>R : asset object
R-->>C : {cash, market_value, total_asset}
else unavailable
S-->>W : raises RuntimeError("QMT not connected" or "asset query unavailable")
W-->>R : HTTP 503
R-->>C : {"detail" : "..."}
end
```

**Diagram sources**
- [api.py:120-134](file://src/qmt_bridge/app/routers/api.py#L120-L134)
- [api.py:55-101](file://src/qmt_bridge/app/routers/api.py#L55-L101)
- [qmt_handler.py:129-140](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L140)

## Detailed Component Analysis

### GET /api/v1/assets
Purpose: Retrieve account assets snapshot.

Request:
- Method: GET
- Path: /api/v1/assets
- Query parameters: none

Response schema (JSON):
- cash: number (float) — available cash balance
- market_value: number (float) — market value of holdings
- total_asset: number (float) — total asset value; defaults to cash + market_value if not provided

Data types and field meanings:
- All values are floating-point numbers representing monetary amounts
- total_asset may be computed from cash and market_value if the underlying source does not provide it directly

Example workflow:
- Portfolio monitoring: periodically poll /api/v1/assets to track changes in cash and total asset over time
- Risk checks: compare total_asset against thresholds to trigger alerts

Error handling:
- 503 Service Unavailable: QMT not connected or asset query unavailable
- 504 Gateway Timeout: operation or API request timed out
- 500 Internal Server Error: unexpected server-side exception

Notes:
- Concurrency is limited to protect the Windows VM and QMT terminal
- Per-operation timeout and overall API timeout are enforced

**Section sources**
- [api.py:120-134](file://src/qmt_bridge/app/routers/api.py#L120-L134)
- [qmt_handler.py:129-140](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L140)
- [reference.md:60-68](file://docs/api/reference.md#L60-L68)

### GET /api/v1/positions
Purpose: Retrieve current holdings for the configured account.

Request:
- Method: GET
- Path: /api/v1/positions
- Query parameters: none

Response schema (JSON):
- positions: array of objects, each containing:
  - account_id: string — account identifier
  - stock_code: string — security code (e.g., "600000.SH")
  - volume: integer — total holding quantity
  - can_use_volume: integer — tradable quantity
  - open_price: number (float) — average open price
  - market_value: number (float) — market value of this position

Data types and field meanings:
- volume and can_use_volume are integers representing share counts
- open_price and market_value are floating-point monetary values
- An empty array indicates no current holdings

Example workflow:
- Position management: iterate through positions to compute exposure per sector or strategy
- Rebalancing: use market_value to determine allocation weights

Error handling:
- 504 Gateway Timeout: operation or API request timed out
- 500 Internal Server Error: unexpected server-side exception

Notes:
- The service normalizes QMT position objects into a consistent dictionary structure for JSON responses

**Section sources**
- [api.py:136-141](file://src/qmt_bridge/app/routers/api.py#L136-L141)
- [qmt_handler.py:142-166](file://src/qmt_bridge/app/services/qmt_handler.py#L142-L166)
- [models.py:68-76](file://src/qmt_bridge/app/schemas/models.py#L68-L76)

### Error Handling and Timeouts
Unified error mapping and timeouts are applied to all endpoints:
- Concurrency limit: requests exceeding the configured maximum concurrent limit receive 429 Too Many Requests
- Operation timeout: individual QMT operations are wrapped with a short timeout; exceeded operations return 504 Gateway Timeout
- API request timeout: the entire endpoint execution is wrapped with an overall timeout; exceeded requests return 504 Gateway Timeout
- Connection/unavailable errors: runtime errors indicating “not connected” or “unavailable” are mapped to 503 Service Unavailable
- Other exceptions: mapped to 500 Internal Server Error

Configuration:
- MAX_CONCURRENT_REQUESTS: maximum concurrent requests allowed
- QMT_OPERATION_TIMEOUT: per-operation timeout in seconds
- API_REQUEST_TIMEOUT: overall API request timeout in seconds

**Section sources**
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [config.py:107-117](file://src/qmt_bridge/app/core/config.py#L107-L117)

## Dependency Analysis
The account management endpoints depend on:
- Router layer for HTTP definition and error mapping
- QMTService for actual data retrieval from QMT
- Pydantic models for response schema definitions
- Configuration for timeouts and concurrency limits

```mermaid
graph LR
A["GET /assets"] --> B["_call_api()"]
A --> C["QMTService.get_assets()"]
D["GET /positions"] --> B
D --> E["QMTService.get_positions()"]
B --> F["Timeouts & Error Mapping"]
C --> G["xtquant/QMT"]
E --> G
A --> H["AssetResponse schema"]
D --> I["Position schema"]
```

**Diagram sources**
- [api.py:120-141](file://src/qmt_bridge/app/routers/api.py#L120-L141)
- [api.py:55-101](file://src/qmt_bridge/app/routers/api.py#L55-L101)
- [qmt_handler.py:129-166](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L166)
- [models.py:60-76](file://src/qmt_bridge/app/schemas/models.py#L60-L76)

**Section sources**
- [api.py:120-141](file://src/qmt_bridge/app/routers/api.py#L120-L141)
- [qmt_handler.py:129-166](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L166)
- [models.py:60-76](file://src/qmt_bridge/app/schemas/models.py#L60-L76)

## Performance Considerations
- Concurrency control prevents overwhelming the Windows VM and QMT terminal; clients should implement retry with backoff on 429 responses
- Short per-operation timeouts avoid long blocking calls; clients should handle 504 gracefully and retry after a delay
- For frequent asset snapshots, consider caching at the client side to reduce load
- Batch operations are not used for account endpoints; keep polling intervals reasonable to minimize overhead

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- 503 Service Unavailable:
  - Cause: QMT not connected or asset query unavailable
  - Action: verify QMT service is running and connected; check logs for connection status; ensure ACCOUNT_ID and MINI_QMT_PATH are correctly set
- 504 Gateway Timeout:
  - Cause: QMT operation or API request exceeded configured timeouts
  - Action: increase QMT_OPERATION_TIMEOUT or API_REQUEST_TIMEOUT if necessary; investigate slow QMT responses; retry with exponential backoff
- 429 Too Many Requests:
  - Cause: too many concurrent requests
  - Action: reduce client concurrency; implement rate limiting and backoff

Operational checks:
- Confirm TRADING_ENABLED setting does not affect read-only endpoints (it only gates order submission)
- Validate environment variables for timeouts and concurrency limits
- Monitor logs for connection events and reconnection attempts

**Section sources**
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [config.py:107-117](file://src/qmt_bridge/app/core/config.py#L107-L117)
- [qmt_handler.py:76-93](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L93)

## Conclusion
The account management APIs provide reliable access to asset and position data through a robust bridge layer that enforces concurrency limits, timeouts, and clear error semantics. Clients can build portfolio monitoring, asset tracking, and position management workflows using these endpoints while handling 503 and 504 errors appropriately.

[No sources needed since this section summarizes without analyzing specific files]