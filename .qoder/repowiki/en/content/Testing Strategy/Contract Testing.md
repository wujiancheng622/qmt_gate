# Contract Testing

<cite>
**Referenced Files in This Document**
- [README.md](file://README.md)
- [main.py](file://src/qmt_bridge/main.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [reference.md](file://docs/api/reference.md)
- [test_production_contract.py](file://tests/test_production_contract.py)
- [verify_suite.py](file://tests/integration/verify_suite.py)
- [conftest.py](file://tests/conftest.py)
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
This document describes production-grade contract testing for the QMT Gate project, focusing on validating API contracts between the client SDK and server components. It covers request/response schema validation, error code consistency, backward compatibility maintenance, and WebSocket message formats for real-time event streams. It also provides guidelines for maintaining contract stability, versioning strategies, and migration testing procedures tailored to financial APIs where data accuracy and format consistency are critical for trading operations.

The QMT Bridge exposes a FastAPI HTTP service under /api/v1 and a WebSocket endpoint at /api/v1/ws/events. The Python SDK wraps these endpoints with typed models and retry logic. Tests include unit-level contract tests that do not connect to QMT and integration tests that exercise the live API surface.

## Project Structure
The project is organized into:
- Service entrypoint and middleware for tracing and health checks
- Router layer defining REST and WebSocket endpoints
- Service adapter layer wrapping xtquant/QMT calls
- Shared Pydantic schemas defining the public contract
- Client SDK implementing typed methods and retry behavior
- Tests covering both unit contract assertions and integration flows

```mermaid
graph TB
A["Client SDK<br/>sdk.py"] --> B["FastAPI App<br/>main.py"]
B --> C["Routers<br/>api.py"]
C --> D["QMT Adapter<br/>qmt_handler.py"]
D --> E["xtquant/QMT"]
C --> F["Schemas<br/>models.py"]
A --> F
G["Unit Tests<br/>test_production_contract.py"] --> C
G --> D
G --> A
H["Integration Tests<br/>verify_suite.py"] --> B
```

**Diagram sources**
- [main.py:62-67](file://src/qmt_bridge/main.py#L62-L67)
- [api.py:102-377](file://src/qmt_bridge/app/routers/api.py#L102-L377)
- [qmt_handler.py:35-759](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L759)
- [models.py:17-92](file://src/qmt_bridge/app/schemas/models.py#L17-L92)
- [sdk.py:62-476](file://src/qmt_bridge/sdk.py#L62-L476)
- [test_production_contract.py:1-206](file://tests/test_production_contract.py#L1-L206)
- [verify_suite.py:1-338](file://tests/integration/verify_suite.py#L1-L338)

**Section sources**
- [README.md:1-78](file://README.md#L1-L78)
- [main.py:1-121](file://src/qmt_bridge/main.py#L1-L121)
- [api.py:1-377](file://src/qmt_bridge/app/routers/api.py#L1-L377)
- [qmt_handler.py:1-759](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L759)
- [models.py:1-92](file://src/qmt_bridge/app/schemas/models.py#L1-L92)
- [sdk.py:1-476](file://src/qmt_bridge/sdk.py#L1-L476)
- [reference.md:1-240](file://docs/api/reference.md#L1-L240)
- [test_production_contract.py:1-206](file://tests/test_production_contract.py#L1-L206)
- [verify_suite.py:1-338](file://tests/integration/verify_suite.py#L1-L338)
- [conftest.py:1-14](file://tests/conftest.py#L1-L14)

## Core Components
- Schemas define the public contract: order requests/responses, asset/position structures, and WebSocket event envelopes.
- Routers implement HTTP endpoints and WebSocket handling, mapping errors to consistent status codes and enforcing concurrency limits.
- QMT adapter encapsulates all interactions with xtquant/QMT, including connection lifecycle, trading, market data, and event callbacks.
- SDK provides typed client methods, base URL composition, retry semantics, and WebSocket event listening.
- Tests assert contract correctness without requiring live QMT connections and validate end-to-end behavior against the running service.

Key responsibilities by component:
- Schemas: Central source of truth for request/response shapes and enums used by both server and SDK.
- Routers: Validate inputs via Pydantic, enforce trading flags, map exceptions to HTTP status codes, and expose WebSocket events.
- Adapter: Enforce connection state, translate QMT responses to JSON-friendly structures, and publish events to a queue.
- SDK: Build URLs, serialize/deserialize payloads, handle retries (except idempotent POST), and route events to user callbacks.
- Tests: Verify parameter validation, error mapping, SDK behavior, and integration endpoints.

**Section sources**
- [models.py:17-92](file://src/qmt_bridge/app/schemas/models.py#L17-L92)
- [api.py:105-377](file://src/qmt_bridge/app/routers/api.py#L105-L377)
- [qmt_handler.py:102-759](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L759)
- [sdk.py:62-476](file://src/qmt_bridge/sdk.py#L62-L476)
- [test_production_contract.py:21-206](file://tests/test_production_contract.py#L21-L206)
- [verify_suite.py:18-338](file://tests/integration/verify_suite.py#L18-L338)

## Architecture Overview
The system follows a layered architecture:
- Client SDK communicates over HTTP and WebSocket to the FastAPI service.
- FastAPI routes enforce input validation, concurrency limits, timeouts, and error mapping.
- The QMT adapter manages the underlying QMT connection and translates domain calls to xtquant functions.
- Events flow from QMT callbacks through a thread-safe queue to the WebSocket endpoint.

```mermaid
sequenceDiagram
participant SDK as "SDK"
participant API as "FastAPI Router"
participant SVC as "QMT Service"
participant QMT as "xtquant/QMT"
SDK->>API : POST /api/v1/orders (OrderRequest)
API->>API : Validate payload (Pydantic)
API->>SVC : submit_order(order)
SVC->>QMT : order_stock(...)
QMT-->>SVC : order_id or error
SVC-->>API : order_id
API-->>SDK : 200 {order_id}
Note over SDK,API : For 5xx/network errors SDK retries; POST /orders is not retried automatically.
```

**Diagram sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)

```mermaid
sequenceDiagram
participant QMT as "xtquant/QMT"
participant SVC as "QMT Service"
participant WS as "WebSocket Endpoint"
participant Client as "SDK Event Listener"
QMT-->>SVC : on_stock_order/on_stock_trade callbacks
SVC->>SVC : build EventMessage and put into queue
loop Poll queue
WS->>SVC : get_nowait()
SVC-->>WS : EventMessage
WS-->>Client : send_json(EventMessage)
end
```

**Diagram sources**
- [qmt_handler.py:489-581](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L581)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

## Detailed Component Analysis

### Request/Response Schema Validation
- OrderRequest enforces stock_code, volume > 0, price default 0, direction enum values, strategy_id, and order_remark.
- AssetResponse and Position define numeric fields for cash, market_value, total_asset, and position details.
- WebSocket EventMessage standardizes type, timestamp, and data envelope for ORDER_UPDATE, TRADE_REPORT, and ERROR events.

Contract tests verify:
- Price type mapping for limit vs market orders.
- Calendar endpoint rejects invalid parameters with 422.
- SDK constructs correct query params and preserves order remarks.

**Section sources**
- [models.py:17-92](file://src/qmt_bridge/app/schemas/models.py#L17-L92)
- [test_production_contract.py:38-121](file://tests/test_production_contract.py#L38-L121)
- [reference.md:14-73](file://docs/api/reference.md#L14-L73)

### Error Code Consistency
- Disconnected or unavailable QMT states raise RuntimeError in the adapter, mapped to 503 by the router.
- Invalid parameters return 422 via explicit validation in routers.
- Trading disabled returns 403.
- Timeouts return 504; internal errors return 500.
- Concurrency limit exceeded returns 429.

Tests assert:
- Account queries fail closed when disconnected.
- Router maps disconnected state to 503.
- Calendar endpoint returns 422 for invalid inputs.

**Section sources**
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)
- [api.py:105-249](file://src/qmt_bridge/app/routers/api.py#L105-L249)
- [test_production_contract.py:61-121](file://tests/test_production_contract.py#L61-L121)

### Backward Compatibility Maintenance
- All business endpoints are prefixed with /api/v1 to enable future versioning without breaking existing clients.
- Schemas centralize field names and types; changes here must be coordinated across server and SDK.
- Integration tests validate response structure for assets, positions, trades, sectors, instruments, financials, dividends, and subscription endpoints.

Guidelines:
- Preserve existing field names and types; add new optional fields rather than removing or renaming.
- Use deprecation headers or versioned paths when introducing breaking changes.
- Maintain test coverage for each endpoint’s response shape.

**Section sources**
- [main.py:62-67](file://src/qmt_bridge/main.py#L62-L67)
- [reference.md:1-10](file://docs/api/reference.md#L1-L10)
- [verify_suite.py:38-338](file://tests/integration/verify_suite.py#L38-L338)

### WebSocket Message Formats and Real-Time Interfaces
- EventMessage defines a stable envelope with type, timestamp, and data dict.
- Server pushes ORDER_UPDATE, TRADE_REPORT, ASSET_UPDATE, ORDER_ERROR, CANCEL_ERROR, INFO, and ERROR events.
- SDK listens on ws://.../api/v1/ws/events and dispatches events to registered callbacks.

Contract tests and integration coverage:
- Unit tests ensure event routing in SDK handles known types.
- Integration suite exercises subscribe_whole_quote and expects a subscribed status.

**Section sources**
- [models.py:78-92](file://src/qmt_bridge/app/schemas/models.py#L78-L92)
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [verify_suite.py:301-338](file://tests/integration/verify_suite.py#L301-L338)

### Financial Data Accuracy and Format Consistency
- Market data endpoints transform DataFrame-like outputs into JSON-friendly lists of bars with time, open, high, low, close, volume, amount, settle, and open_interest.
- Batch market data returns per-stock arrays of bar objects.
- Financial reports and dividend factors are converted to columns/rows/count structures for safe JSON serialization.

Contract tests should assert:
- Presence and types of key fields in K-line bars.
- Non-negative volumes and numeric prices.
- Consistent field naming across single and batch endpoints.

**Section sources**
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)
- [qmt_handler.py:411-486](file://src/qmt_bridge/app/services/qmt_handler.py#L411-L486)
- [qmt_handler.py:360-403](file://src/qmt_bridge/app/services/qmt_handler.py#L360-L403)
- [reference.md:75-195](file://docs/api/reference.md#L75-L195)

### Versioning Strategies and Migration Testing
- Current API prefix /api/v1 supports future versions like /api/v2.
- When changing schemas:
  - Add new fields as optional to maintain backward compatibility.
  - Introduce versioned endpoints for breaking changes.
  - Update SDK to support both old and new versions during transition.
- Migration testing procedure:
  - Run unit contract tests against mocked services to validate schema changes.
  - Execute integration tests against a staging environment with dual-version support.
  - Validate SDK compatibility by running client-side tests against both versions.

**Section sources**
- [main.py:62-67](file://src/qmt_bridge/main.py#L62-L67)
- [reference.md:1-10](file://docs/api/reference.md#L1-L10)

## Dependency Analysis
The following diagram shows how components depend on each other and where contract boundaries exist.

```mermaid
graph LR
SDK["SDK<br/>sdk.py"] --> ROUTER["Router<br/>api.py"]
ROUTER --> SCHEMA["Schemas<br/>models.py"]
ROUTER --> ADAPTER["Adapter<br/>qmt_handler.py"]
ADAPTER --> XTQ["xtquant/QMT"]
TESTS["Tests<br/>unit + integration"] --> ROUTER
TESTS --> ADAPTER
TESTS --> SDK
```

**Diagram sources**
- [sdk.py:62-476](file://src/qmt_bridge/sdk.py#L62-L476)
- [api.py:102-377](file://src/qmt_bridge/app/routers/api.py#L102-L377)
- [models.py:17-92](file://src/qmt_bridge/app/schemas/models.py#L17-L92)
- [qmt_handler.py:35-759](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L759)
- [test_production_contract.py:1-206](file://tests/test_production_contract.py#L1-L206)
- [verify_suite.py:1-338](file://tests/integration/verify_suite.py#L1-L338)

**Section sources**
- [sdk.py:62-476](file://src/qmt_bridge/sdk.py#L62-L476)
- [api.py:102-377](file://src/qmt_bridge/app/routers/api.py#L102-L377)
- [qmt_handler.py:35-759](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L759)
- [models.py:17-92](file://src/qmt_bridge/app/schemas/models.py#L17-L92)
- [test_production_contract.py:1-206](file://tests/test_production_contract.py#L1-L206)
- [verify_suite.py:1-338](file://tests/integration/verify_suite.py#L1-L338)

## Performance Considerations
- Concurrency control: Requests are limited by a semaphore to protect the Windows VM and QMT terminal; excess requests receive 429.
- Timeouts: Per-operation timeout protects against slow QMT calls; overall API request timeout ensures responsiveness.
- Retry policy: SDK retries transient 5xx and network errors with linear backoff; POST /orders is not retried to avoid duplicate submissions.
- WebSocket polling: Simple queue polling is reliable but can be optimized for high throughput using async queues.

Recommendations:
- Monitor 429 rates and adjust concurrency settings if needed.
- Track 504 occurrences to tune operation timeouts.
- Ensure SDK retry delays align with expected transient failure durations.

**Section sources**
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)

## Troubleshooting Guide
Common issues and their contract-related diagnostics:
- Disconnected QMT: Adapter raises RuntimeError; router maps to 503. Tests assert this mapping.
- Invalid parameters: Router validates inputs and returns 422; calendar endpoint tests cover this.
- Trading disabled: Router returns 403; ensure TRADING_ENABLED setting is configured appropriately.
- WebSocket disconnects: SDK logs warnings and reconnects with delay; monitor reconnection frequency.

Debugging steps:
- Check X-Trace-Id header added by middleware for request correlation.
- Inspect error detail messages returned by the API.
- Use integration tests to reproduce failures against a live service.

**Section sources**
- [main.py:70-86](file://src/qmt_bridge/main.py#L70-L86)
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)
- [test_production_contract.py:61-121](file://tests/test_production_contract.py#L61-L121)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

## Conclusion
The QMT Gate project implements robust contract testing across HTTP and WebSocket interfaces. Schemas define a clear contract enforced by Pydantic; routers map errors consistently; the adapter isolates QMT specifics; and the SDK provides typed, resilient client access. Tests validate schema compliance, error code behavior, and integration flows without relying on live trading. For financial APIs, emphasis on data accuracy, consistent formatting, and careful versioning ensures reliability and backward compatibility.

## Appendices

### API Surface Summary
- REST endpoints under /api/v1: orders, assets, positions, market_data, tick, sectors, sector_stocks, instrument, trading_calendar, trades, financial, dividends, subscribe/whole_quote, market_data/batch, data/download.
- WebSocket endpoint: /api/v1/ws/events with standardized EventMessage envelope.

**Section sources**
- [reference.md:14-240](file://docs/api/reference.md#L14-L240)
- [api.py:105-377](file://src/qmt_bridge/app/routers/api.py#L105-L377)

### Test Strategy Reference
- Unit contract tests: Validate parameter mapping, error codes, SDK behavior, and service method contracts without connecting to QMT.
- Integration tests: Exercise full API surface against a running service, asserting response structures and statuses.

**Section sources**
- [test_production_contract.py:1-206](file://tests/test_production_contract.py#L1-L206)
- [verify_suite.py:1-338](file://tests/integration/verify_suite.py#L1-L338)
- [conftest.py:1-14](file://tests/conftest.py#L1-L14)