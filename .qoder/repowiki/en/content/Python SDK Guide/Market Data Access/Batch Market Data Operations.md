# Batch Market Data Operations

<cite>
**Referenced Files in This Document**
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [reference.md](file://docs/api/reference.md)
- [sdk_guide.md](file://docs/guides/sdk_guide.md)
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
This document explains batch market data operations using the `get_market_data_batch()` method in the QMT Gate SDK. It focuses on efficient multi-stock queries, parameter usage (stock_list, field_list, period, time range, count, dividend_type, fill_data), and practical workflows for portfolio analysis, sector-wide collection, and comparative studies across instruments. It also covers retry strategies, partial failure handling, performance tuning, memory management for large datasets, and best practices for robust batch processing.

## Project Structure
The batch market data capability spans three layers:
- Client SDK layer exposes `get_market_data_batch()` to callers.
- API router defines the `/market_data/batch` endpoint and validates request bodies.
- Service handler performs the actual data retrieval via xtquant and transforms results into JSON-friendly structures.

```mermaid
graph TB
Client["QMTClient.get_market_data_batch()"] --> Router["/market_data/batch"]
Router --> Handler["QMTService.get_market_data_ex()"]
Handler --> XTData["xtdata.get_market_data()"]
Handler --> Transform["DataFrame -> JSON bars"]
```

**Diagram sources**
- [sdk.py:237-263](file://src/qmt_bridge/sdk.py#L237-L263)
- [api.py:298-329](file://src/qmt_bridge/app/routers/api.py#L298-L329)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

**Section sources**
- [sdk.py:237-263](file://src/qmt_bridge/sdk.py#L237-L263)
- [api.py:298-329](file://src/qmt_bridge/app/routers/api.py#L298-L329)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

## Core Components
- QMTClient.get_market_data_batch(): Builds a POST payload with stock_list, field_list, period, start_time, end_time, count, dividend_type, fill_data and calls /market_data/batch.
- API Router /market_data/batch: Validates request body and forwards parameters to the service layer.
- QMTService.get_market_data_ex(): Orchestrates history download per stock, calls xtdata.get_market_data(), and converts DataFrame-style results into per-stock bar arrays suitable for JSON consumption.

Key capabilities:
- Multi-stock query via stock_list.
- Selective fields via field_list; defaults are applied when not provided.
- Time range filtering with start_time and end_time.
- Limiting result size with count.
- Dividend adjustments via dividend_type.
- Handling missing values via fill_data.

**Section sources**
- [sdk.py:237-263](file://src/qmt_bridge/sdk.py#L237-L263)
- [api.py:298-329](file://src/qmt_bridge/app/routers/api.py#L298-L329)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)
- [reference.md:160-194](file://docs/api/reference.md#L160-L194)

## Architecture Overview
End-to-end flow for batch market data requests:

```mermaid
sequenceDiagram
participant App as "Caller"
participant SDK as "QMTClient"
participant API as "FastAPI Router"
participant Svc as "QMTService"
participant XTD as "xtdata"
App->>SDK : get_market_data_batch(stock_list, field_list, period, start_time, end_time, count, dividend_type, fill_data)
SDK->>API : POST /market_data/batch {payload}
API->>Svc : get_market_data_ex(field_list, stock_list, period, start_time, end_time, count, dividend_type, fill_data)
loop For each stock in stock_list
Svc->>XTD : download_history_data(stock, period, start_time, end_time)
end
Svc->>XTD : get_market_data(field_list, stock_list, period, start_time, end_time, count, dividend_type, fill_data)
XTD-->>Svc : DataFrame map by field
Svc-->>API : dict mapping stock_code -> list of bars
API-->>SDK : JSON response
SDK-->>App : batch result
```

**Diagram sources**
- [sdk.py:237-263](file://src/qmt_bridge/sdk.py#L237-L263)
- [api.py:298-329](file://src/qmt_bridge/app/routers/api.py#L298-L329)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

## Detailed Component Analysis

### Batch Request Construction (Client SDK)
- Parameters accepted: stock_list, field_list, period, start_time, end_time, count, dividend_type, fill_data.
- The method constructs a JSON payload and posts it to /market_data/batch.
- Errors from non-200 responses raise runtime errors; 5xx and network issues trigger retries via the client’s retry mechanism.

Use cases:
- Portfolio analysis: pass all holdings in stock_list to fetch uniform historical series.
- Sector-wide collection: retrieve constituents from sectors and batch-fetch their data.
- Comparative studies: select a curated set of instruments and compare metrics derived from returned bars.

**Section sources**
- [sdk.py:237-263](file://src/qmt_bridge/sdk.py#L237-L263)
- [reference.md:160-194](file://docs/api/reference.md#L160-L194)

### Batch Endpoint Validation and Routing
- The router defines a Pydantic model for the batch request with default behaviors for optional fields.
- The endpoint delegates to the service layer through a concurrency limiter and timeout wrapper.

Operational notes:
- Concurrency is limited to protect the underlying QMT environment.
- Timeouts are enforced at both operation and API levels to avoid hanging requests.

**Section sources**
- [api.py:298-329](file://src/qmt_bridge/app/routers/api.py#L298-L329)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)

### Batch Retrieval and Transformation (Service Layer)
- Ensures local cache availability by downloading history per stock before querying.
- Calls xtdata.get_market_data with the specified parameters.
- Converts DataFrame-style results into a dictionary keyed by stock_code, where each value is an ordered list of bar objects containing requested fields.
- Skips stocks that are absent in the returned index or lack time data, returning empty lists for those entries.

Important behaviors:
- Default field_list is used if none is provided.
- Empty stock_list returns an empty result.
- Missing or invalid time data leads to empty bars for affected stocks.

**Section sources**
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

### Parameter Reference and Behavior
- stock_list: Required. List of securities to query.
- field_list: Optional. If omitted, server selects a default set of fields.
- period: K-line period such as daily or intraday.
- start_time/end_time: Date filters in YYYYMMDD format.
- count: Limits number of bars returned per stock; -1 typically means all available within the time window.
- dividend_type: Adjustment type for prices/volumes (e.g., forward-adjusted).
- fill_data: Controls whether missing values are filled during retrieval.

Response shape:
- A mapping from stock_code to a list of bar dictionaries. Each bar contains the requested fields, including time and OHLCV-related fields depending on field_list.

**Section sources**
- [reference.md:160-194](file://docs/api/reference.md#L160-L194)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

### Example Usage Patterns
- Basic batch query across two stocks with daily period and recent date range.
- Demonstrated in example scripts showing how to call the method and iterate over results.

**Section sources**
- [client_usage.py:90-104](file://examples/client_usage.py#L90-L104)
- [sdk_guide.md:68-76](file://docs/guides/sdk_guide.md#L68-L76)

## Dependency Analysis
Batch operations depend on:
- Client SDK for request construction and retry logic.
- API router for validation, concurrency control, and timeouts.
- Service handler for data acquisition and transformation.
- Underlying xtdata for market data access.

```mermaid
graph LR
SDK["QMTClient"] --> Router["/market_data/batch"]
Router --> Handler["QMTService"]
Handler --> XTData["xtdata"]
```

**Diagram sources**
- [sdk.py:237-263](file://src/qmt_bridge/sdk.py#L237-L263)
- [api.py:298-329](file://src/qmt_bridge/app/routers/api.py#L298-L329)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

**Section sources**
- [sdk.py:237-263](file://src/qmt_bridge/sdk.py#L237-L263)
- [api.py:298-329](file://src/qmt_bridge/app/routers/api.py#L298-L329)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

## Performance Considerations
- Concurrency limits: The router enforces a semaphore to prevent overwhelming the QMT environment. Excess requests may receive rate-limit responses; implement backoff and retry on your side.
- Timeouts: Both individual operations and overall API calls have timeouts. Tune client timeout and retry settings to match your workload.
- History downloads: The service downloads history per stock before querying. For large batches, consider pre-downloading data to reduce latency.
- Field selection: Specify field_list to minimize payload sizes and processing overhead.
- Count limits: Use count to cap the number of bars per stock to control memory and response size.
- Memory management: For very large portfolios, process results in chunks and avoid holding entire datasets in memory. Stream or write intermediate results to disk if necessary.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and remedies:
- Empty results: Ensure stock codes are valid and present in the system; check time ranges and periods. Verify that time data exists for the requested period.
- Partial failures: Some stocks may return empty bars if they are not found or lack data for the given period/time range. Inspect per-stock results and handle missing entries gracefully.
- Rate limiting: If you receive too many concurrent requests, reduce concurrency or increase delays between batches.
- Timeouts: Increase client timeout or reduce batch size/time windows. Pre-download data for intraday periods to avoid long initial downloads.
- Retry strategy: The client automatically retries on 5xx and network errors with linear backoff. For persistent failures, implement application-level retries with exponential backoff and circuit breaking.

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)

## Conclusion
The `get_market_data_batch()` method enables efficient, multi-stock market data retrieval with fine-grained control over fields, time ranges, counts, dividend adjustments, and missing value handling. By combining client-side retries, server-side concurrency controls, and careful batching strategies, you can build robust pipelines for portfolio analysis, sector-wide data collection, and comparative studies across instruments.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Best Practices for Large Portfolios
- Chunking: Split large stock lists into manageable batches to avoid oversized payloads and timeouts.
- Pre-download: Trigger history downloads ahead of time for frequently accessed periods.
- Field minimization: Always specify field_list to reduce data volume.
- Backpressure: Respect rate limits and implement exponential backoff with jitter.
- Monitoring: Track per-stock success rates and latency distributions to identify problematic instruments.

[No sources needed since this section provides general guidance]

### Retry and Resilience Patterns
- Client retries: Automatic for 5xx and network errors with linear backoff.
- Application retries: Add idempotency checks and deduplication for critical downstream processing.
- Circuit breaker: Temporarily halt requests to failing segments to allow recovery.

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)

### Example Workflows
- Portfolio analysis: Retrieve daily bars for all holdings, compute aggregate metrics, and store summaries.
- Sector-wide collection: Fetch sector constituents, then batch-query their latest bars for cross-sectional analysis.
- Comparative studies: Select matched pairs or groups of instruments and align timestamps for comparison.

**Section sources**
- [client_usage.py:90-104](file://examples/client_usage.py#L90-L104)
- [sdk_guide.md:68-76](file://docs/guides/sdk_guide.md#L68-L76)