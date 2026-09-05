# Sector Information

<cite>
**Referenced Files in This Document**
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [reference.md](file://docs/api/reference.md)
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
This document provides detailed API documentation for sector-related endpoints that expose market sectors and their constituent stocks. It focuses on:
- GET /api/v1/sectors: retrieve available market sectors and metadata
- GET /api/v1/sector_stocks?sector_name=...: retrieve constituent stocks within a specific sector

It also includes usage examples for sector-based portfolio construction, sector rotation strategies, and market analysis, along with response formats, error handling guidance, and integration patterns with other market data endpoints.

## Project Structure
The sector endpoints are implemented as FastAPI routes that delegate to a service layer which interacts with the underlying QMT/xtquant provider. The SDK exposes convenient client methods to call these endpoints from Python applications.

```mermaid
graph TB
Client["Client (SDK or HTTP)"] --> Router["FastAPI Router<br/>GET /sectors, GET /sector_stocks"]
Router --> Service["QMTService<br/>get_sector_list(), get_stock_list_in_sector()"]
Service --> Provider["xtdata (QMT/xtquant)"]
```

**Diagram sources**
- [api.py:169-182](file://src/qmt_bridge/app/routers/api.py#L169-L182)
- [qmt_handler.py:265-275](file://src/qmt_bridge/app/services/qmt_handler.py#L265-L275)

**Section sources**
- [api.py:169-182](file://src/qmt_bridge/app/routers/api.py#L169-L182)
- [qmt_handler.py:265-275](file://src/qmt_bridge/app/services/qmt_handler.py#L265-L275)
- [reference.md:95-124](file://docs/api/reference.md#L95-L124)

## Core Components
- GET /api/v1/sectors
  - Purpose: Retrieve available market sectors and their metadata.
  - Implementation: Route calls qmt_service.get_sector_list(), which returns xtdata.get_sector_list().
  - Response: A JSON object containing a "sectors" key whose value is the sector list/metadata returned by the provider.

- GET /api/v1/sector_stocks?sector_name=...
  - Purpose: Retrieve constituent stocks within a specified sector.
  - Query parameter:
    - sector_name (required): Must be one of the sector names returned by /sectors.
  - Implementation: Route calls qmt_service.get_stock_list_in_sector(sector_name), which returns xtdata.get_stock_list_in_sector(sector_name).
  - Response: A JSON object with keys:
    - sector: the requested sector name
    - stocks: list of stock codes belonging to the sector

Notes:
- The SDK wraps these endpoints with get_sectors() and get_sector_stocks(sector_name), automatically encoding parameters when needed.
- For Chinese sector names, ensure proper URL encoding when using raw HTTP clients; the SDK handles this automatically.

**Section sources**
- [api.py:169-182](file://src/qmt_bridge/app/routers/api.py#L169-L182)
- [qmt_handler.py:265-275](file://src/qmt_bridge/app/services/qmt_handler.py#L265-L275)
- [sdk.py:265-280](file://src/qmt_bridge/sdk.py#L265-L280)
- [reference.md:95-124](file://docs/api/reference.md#L95-L124)

## Architecture Overview
The request flow for sector endpoints follows a layered design:
- HTTP client invokes FastAPI router endpoints
- Router delegates to QMTService via a concurrency-limited wrapper
- QMTService calls xtdata functions to fetch sector lists and stock lists
- Responses are returned as JSON objects

```mermaid
sequenceDiagram
participant C as "Client"
participant R as "FastAPI Router"
participant S as "QMTService"
participant X as "xtdata"
C->>R : GET /api/v1/sectors
R->>S : get_sector_list()
S->>X : get_sector_list()
X-->>S : sectors data
S-->>R : sectors data
R-->>C : {"sectors" : ...}
C->>R : GET /api/v1/sector_stocks?sector_name=...
R->>S : get_stock_list_in_sector(sector_name)
S->>X : get_stock_list_in_sector(sector_name)
X-->>S : stocks list
S-->>R : stocks list
R-->>C : {"sector" : "...", "stocks" : [...]}
```

**Diagram sources**
- [api.py:169-182](file://src/qmt_bridge/app/routers/api.py#L169-L182)
- [qmt_handler.py:265-275](file://src/qmt_bridge/app/services/qmt_handler.py#L265-L275)

## Detailed Component Analysis

### Endpoint: GET /api/v1/sectors
- Description: Returns available market sectors and their metadata.
- Request:
  - Method: GET
  - Path: /api/v1/sectors
  - Headers: None required
- Response:
  - Success (200):
    - Object with key "sectors" containing sector list/metadata from the provider.
  - Error responses may include standard HTTP status codes for timeouts or server errors.

Usage example (via SDK):
- Use client.get_sectors() to retrieve sectors.

Integration pattern:
- After retrieving sectors, select a sector name and pass it to /api/v1/sector_stocks to obtain constituent stocks.

**Section sources**
- [api.py:169-174](file://src/qmt_bridge/app/routers/api.py#L169-L174)
- [qmt_handler.py:265-269](file://src/qmt_bridge/app/services/qmt_handler.py#L265-L269)
- [sdk.py:265-271](file://src/qmt_bridge/sdk.py#L265-L271)
- [reference.md:95-100](file://docs/api/reference.md#L95-L100)

### Endpoint: GET /api/v1/sector_stocks
- Description: Retrieves constituent stocks within a specific sector.
- Request:
  - Method: GET
  - Path: /api/v1/sector_stocks
  - Query parameters:
    - sector_name (required): Must match a sector name from /sectors.
- Response:
  - Success (200):
    - Object with keys:
      - sector: string (the requested sector name)
      - stocks: array of stock codes
  - Error responses may include standard HTTP status codes for invalid parameters or server errors.

Usage example (via SDK):
- Use client.get_sector_stocks(sector_name) to retrieve stocks for a given sector.

Important notes:
- Ensure sector_name is URL-encoded when using raw HTTP clients if it contains non-ASCII characters.
- Validate sector_name against the list returned by /sectors before calling this endpoint.

**Section sources**
- [api.py:177-182](file://src/qmt_bridge/app/routers/api.py#L177-L182)
- [qmt_handler.py:271-275](file://src/qmt_bridge/app/services/qmt_handler.py#L271-L275)
- [sdk.py:273-280](file://src/qmt_bridge/sdk.py#L273-L280)
- [reference.md:101-117](file://docs/api/reference.md#L101-L117)

### Example Workflows

#### Sector-Based Portfolio Construction
- Step 1: Call GET /api/v1/sectors to obtain available sectors.
- Step 2: Choose target sectors based on strategy criteria.
- Step 3: For each selected sector, call GET /api/v1/sector_stocks?sector_name=... to get constituent stocks.
- Step 4: Combine stock lists into a watchlist or portfolio universe.
- Integration:
  - Use GET /api/v1/instrument?stock_code=... to enrich each stock with contract details (e.g., price limits, float volume).
  - Use GET /api/v1/market_data?stock_code=... to fetch historical K-lines for backtesting or risk modeling.

```mermaid
flowchart TD
Start(["Start"]) --> GetSectors["GET /api/v1/sectors"]
GetSectors --> SelectSector{"Select Target Sector(s)"}
SelectSector --> GetStocks["GET /api/v1/sector_stocks?sector_name=..."]
GetStocks --> Enrich["GET /api/v1/instrument?stock_code=..."]
Enrich --> MarketData["GET /api/v1/market_data?stock_code=..."]
MarketData --> BuildPortfolio["Build Sector-Based Portfolio"]
BuildPortfolio --> End(["End"])
```

[No sources needed since this diagram shows conceptual workflow, not actual code structure]

#### Sector Rotation Strategy
- Monitor sector performance over time using batch market data.
- Rebalance holdings periodically by rotating into top-performing sectors.
- Use GET /api/v1/market_data/batch to efficiently retrieve multi-stock K-lines for ranking.

```mermaid
sequenceDiagram
participant S as "Strategy"
participant API as "API"
participant SD as "Sector Data"
participant MD as "Market Data"
S->>API : GET /api/v1/sectors
API-->>S : sectors
loop For each sector
S->>API : GET /api/v1/sector_stocks?sector_name=...
API-->>S : stocks
S->>API : POST /api/v1/market_data/batch (field_list=["close"], period="1d")
API-->>S : bars per stock
end
S->>S : Rank sectors by performance
S->>S : Rebalance portfolio
```

[No sources needed since this diagram shows conceptual workflow, not actual code structure]

#### Market Analysis Using Sector Constituents
- Analyze sector breadth and momentum by aggregating metrics across constituents.
- Combine instrument details and market data to compute indicators like average turnover, volatility, or price changes.

```mermaid
flowchart TD
A["Get Sector List"] --> B["Pick Sector"]
B --> C["Get Constituent Stocks"]
C --> D["Fetch Instrument Details"]
D --> E["Fetch Batch Market Data"]
E --> F["Compute Metrics"]
F --> G["Report Insights"]
```

[No sources needed since this diagram shows conceptual workflow, not actual code structure]

## Dependency Analysis
- Router depends on QMTService for sector operations.
- QMTService depends on xtdata for sector list and stock list retrieval.
- SDK provides convenience methods that wrap the REST endpoints.

```mermaid
graph LR
Router["FastAPI Router"] --> Service["QMTService"]
Service --> Xtdata["xtdata"]
SDK["Python SDK"] --> Router
```

**Diagram sources**
- [api.py:169-182](file://src/qmt_bridge/app/routers/api.py#L169-L182)
- [qmt_handler.py:265-275](file://src/qmt_bridge/app/services/qmt_handler.py#L265-L275)
- [sdk.py:265-280](file://src/qmt_bridge/sdk.py#L265-L280)

**Section sources**
- [api.py:169-182](file://src/qmt_bridge/app/routers/api.py#L169-L182)
- [qmt_handler.py:265-275](file://src/qmt_bridge/app/services/qmt_handler.py#L265-L275)
- [sdk.py:265-280](file://src/qmt_bridge/sdk.py#L265-L280)

## Performance Considerations
- Concurrency control: The router enforces a global semaphore to protect the backend from overload. Excessive concurrent requests may result in 429 Too Many Requests.
- Timeouts: Individual QMT operations and overall API requests have configurable timeouts; exceeding them results in 504 Gateway Timeout.
- Batch operations: Prefer POST /api/v1/market_data/batch for efficient retrieval of multiple stocks’ market data when building portfolios or performing analysis.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- Invalid sector_name:
  - Ensure sector_name matches exactly one of the values returned by GET /api/v1/sectors.
  - If using raw HTTP, URL-encode non-ASCII sector names.
- Empty or missing data:
  - Verify that the sector exists and has constituents.
  - Check network connectivity and QMT service availability.
- Timeouts and rate limiting:
  - Reduce request frequency or use batch endpoints.
  - Adjust timeout settings if necessary.

Error responses:
- 422 Unprocessable Entity: Parameter validation failure (e.g., invalid date formats in other endpoints).
- 429 Too Many Requests: Rate limit exceeded due to high concurrency.
- 504 Gateway Timeout: Operation or API request timed out.
- 503 Service Unavailable: Backend unavailable (e.g., QMT not connected).
- 500 Internal Server Error: Unexpected server-side errors.

**Section sources**
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [reference.md:225-240](file://docs/api/reference.md#L225-L240)

## Conclusion
The sector endpoints provide a straightforward way to discover market sectors and retrieve their constituent stocks. By combining these endpoints with instrument details and market data APIs, you can build robust sector-based portfolios, implement rotation strategies, and perform comprehensive market analysis. Always validate sector names, handle errors gracefully, and leverage batch operations for efficiency.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### API Reference Summary

- GET /api/v1/sectors
  - Response: {"sectors": <provider-specific sector list/metadata>}
  - SDK: client.get_sectors()

- GET /api/v1/sector_stocks?sector_name=...
  - Response: {"sector": "<name>", "stocks": ["code1", "code2", ...]}
  - SDK: client.get_sector_stocks(sector_name)

- Related endpoints for integration:
  - GET /api/v1/instrument?stock_code=...
  - GET /api/v1/market_data?stock_code=...
  - POST /api/v1/market_data/batch

**Section sources**
- [api.py:169-182](file://src/qmt_bridge/app/routers/api.py#L169-L182)
- [sdk.py:265-280](file://src/qmt_bridge/sdk.py#L265-L280)
- [reference.md:95-124](file://docs/api/reference.md#L95-L124)

### Example Usage in SDK
- Demonstrates retrieving sectors and constituent stocks, then fetching instrument details and market data for analysis.

**Section sources**
- [client_usage.py:106-140](file://examples/client_usage.py#L106-L140)