# Testing Strategy

<cite>
**Referenced Files in This Document**
- [conftest.py](file://tests/conftest.py)
- [test_production_contract.py](file://tests/test_production_contract.py)
- [verify_suite.py](file://tests/integration/verify_suite.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [main.py](file://src/qmt_bridge/main.py)
- [pyproject.toml](file://pyproject.toml)
- [README.md](file://README.md)
</cite>

## Table of Contents
1. Introduction
2. Project Structure
3. Core Components
4. Architecture Overview
5. Detailed Component Analysis
6. Dependency Analysis
7. Performance Considerations
8. Troubleshooting Guide
9. Conclusion
10. Appendices

## Introduction
This document defines the testing strategy for the QMT Gate project, covering unit tests, integration tests, and production contract tests. It explains how pytest is used to validate API behavior, SDK contracts, and service interactions without connecting to live trading systems. It also outlines strategies for mocking QMT terminal dependencies, managing test data, validating WebSocket flows, and designing performance and regression tests suitable for financial trading systems.

## Project Structure
The repository separates application code under src/qmt_bridge and tests under tests. The core layers are:
- Configuration center (settings, environment variables, timeouts)
- FastAPI router layer (HTTP endpoints, concurrency limits, error mapping)
- Service layer (QMT adapter wrapping xtquant calls)
- SDK client (HTTP/WebSocket wrapper with retries and event handling)
- Pydantic models (shared request/response schemas)

```mermaid
graph TB
subgraph "Tests"
T1["Unit & Contract Tests<br/>tests/test_production_contract.py"]
T2["Integration Suite<br/>tests/integration/verify_suite.py"]
T0["Pytest Config & Env<br/>tests/conftest.py"]
end
subgraph "Application"
C["Config<br/>app/core/config.py"]
R["Router/API<br/>app/routers/api.py"]
S["Service/QMT Adapter<br/>app/services/qmt_handler.py"]
M["Models<br/>app/schemas/models.py"]
K["SDK Client<br/>sdk.py"]
A["App Entry<br/>main.py"]
end
T0 --> T1
T1 --> R
T1 --> S
T1 --> K
T2 --> R
T2 --> S
R --> S
R --> C
S --> M
K --> R
A --> R
A --> S
```

**Diagram sources**
- [pyproject.toml:63-68](file://pyproject.toml#L63-L68)
- [main.py:62-67](file://src/qmt_bridge/main.py#L62-L67)
- [api.py:102-377](file://src/qmt_bridge/app/routers/api.py#L102-L377)
- [qmt_handler.py:35-759](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L759)
- [sdk.py:62-476](file://src/qmt_bridge/sdk.py#L62-L476)
- [models.py:17-92](file://src/qmt_bridge/app/schemas/models.py#L17-L92)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)

**Section sources**
- [pyproject.toml:63-68](file://pyproject.toml#L63-L68)
- [README.md:57-69](file://README.md#L57-L69)

## Core Components
- Configuration center: centralizes environment-driven settings, validates critical values, and initializes logging.
- Router/API: exposes HTTP endpoints, enforces concurrency limits, maps errors to HTTP status codes, and delegates to the service layer.
- Service/QMT adapter: encapsulates xtquant calls, manages connection state, handles reconnection, and formats responses.
- SDK client: provides async methods over REST and WebSocket, implements retry logic, and routes events to user callbacks.
- Models: shared Pydantic schemas that define the public contract between server and clients.

Key testing implications:
- Unit tests can target service logic and SDK behavior without touching QMT by using mocks and parameterized inputs.
- Integration tests exercise the full stack via HTTP against a running service instance.
- Production contract tests assert stable behaviors such as price type selection, calendar validation, and SDK request payloads.

**Section sources**
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [qmt_handler.py:102-167](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L167)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [models.py:43-92](file://src/qmt_bridge/app/schemas/models.py#L43-L92)

## Architecture Overview
The system follows a layered architecture:
- Clients call the SDK or HTTP endpoints.
- The router applies concurrency control and timeout protection, then delegates to the service.
- The service interacts with xtquant and returns structured results.
- The SDK wraps HTTP requests with retries and provides WebSocket event streaming.

```mermaid
sequenceDiagram
participant Test as "Test Runner"
participant SDK as "QMTClient"
participant API as "FastAPI Router"
participant SVC as "QMTService"
participant XT as "xtquant"
Test->>SDK : submit_order(...)
SDK->>API : POST /api/v1/orders
API->>API : enforce TRADING_ENABLED, concurrency, timeouts
API->>SVC : submit_order(OrderRequest)
SVC->>XT : order_stock(...)
XT-->>SVC : order_id
SVC-->>API : order_id
API-->>SDK : {order_id}
SDK-->>Test : OrderResponse
```

**Diagram sources**
- [sdk.py:169-175](file://src/qmt_bridge/sdk.py#L169-L175)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)

## Detailed Component Analysis

### Unit Testing Strategy
Focus areas:
- Service-layer behavior: order submission price type mapping, disconnected state handling, query availability checks.
- Router-layer contracts: invalid parameters return 422; disconnected services map to 503.
- SDK contracts: correct URL construction, payload fields, and retry behavior for non-order POSTs.

Mocking approach:
- Use pytest monkeypatch to replace network calls and external modules (e.g., aiohttp.ClientSession, xtdata).
- Construct minimal service instances via object.__new__ to bypass initialization and set attributes directly.
- Avoid importing live QMT by setting environment variables and paths in conftest.

Example patterns covered by existing tests:
- Price type selection based on order price.
- Disconnected service raises RuntimeError, mapped to HTTP 503 by the router.
- Calendar endpoint rejects invalid market/date parameters.
- SDK constructs correct params and does not retry order POST on server errors.

```mermaid
flowchart TD
Start(["Test Entry"]) --> MockEnv["Set env and patch deps"]
MockEnv --> BuildSvc["Build minimal QMTService"]
BuildSvc --> CallSvc["Call service method"]
CallSvc --> CheckResult{"Expected result?"}
CheckResult --> |Yes| AssertContract["Assert response/status/payload"]
CheckResult --> |No| FailTest["Fail test"]
AssertContract --> End(["Exit"])
FailTest --> End
```

**Diagram sources**
- [test_production_contract.py:21-35](file://tests/test_production_contract.py#L21-L35)
- [test_production_contract.py:38-59](file://tests/test_production_contract.py#L38-L59)
- [test_production_contract.py:61-80](file://tests/test_production_contract.py#L61-L80)
- [test_production_contract.py:109-121](file://tests/test_production_contract.py#L109-L121)
- [test_production_contract.py:124-151](file://tests/test_production_contract.py#L124-L151)
- [test_production_contract.py:154-190](file://tests/test_production_contract.py#L154-L190)

**Section sources**
- [conftest.py:1-14](file://tests/conftest.py#L1-L14)
- [test_production_contract.py:21-206](file://tests/test_production_contract.py#L21-L206)
- [api.py:75-100](file://src/qmt_bridge/app/routers/api.py#L75-L100)
- [qmt_handler.py:102-167](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L167)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)

### Integration Testing Strategy
The integration suite uses unittest and requests to call a running service at http://127.0.0.1:8001/api/v1. It verifies:
- Account assets and positions retrieval
- Market data endpoints (tick, kline 1m/1d)
- Sector lists and instrument info
- Trades queries
- Optional live order submission/cancellation guarded by an environment flag

Approach:
- Ensure the service is reachable before running tests.
- Validate response structure and types.
- Log timing and outcomes per interface.
- Guard real order tests behind an explicit environment variable to prevent accidental live trades.

```mermaid
sequenceDiagram
participant Runner as "unittest.runner"
participant Client as "requests"
participant API as "FastAPI Router"
participant SVC as "QMTService"
Runner->>Client : GET /api/v1/assets
Client->>API : GET /assets
API->>SVC : get_assets()
SVC-->>API : assets object
API-->>Client : {cash, market_value, total_asset}
Client-->>Runner : assert 200 and fields
```

**Diagram sources**
- [verify_suite.py:24-57](file://tests/integration/verify_suite.py#L24-L57)
- [api.py:120-134](file://src/qmt_bridge/app/routers/api.py#L120-L134)
- [qmt_handler.py:129-140](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L140)

**Section sources**
- [verify_suite.py:1-338](file://tests/integration/verify_suite.py#L1-L338)
- [api.py:120-190](file://src/qmt_bridge/app/routers/api.py#L120-L190)

### Production Contract Testing Strategy
Production contract tests ensure stable behavior across environments without connecting to QMT:
- Confirm order submission uses documented price type constants based on price.
- Verify account queries fail closed when disconnected or when underlying queries return None.
- Validate calendar endpoint input validation and error codes.
- Ensure SDK builds correct request payloads and respects retry rules.

These tests protect against regressions in API contracts and SDK behavior.

**Section sources**
- [test_production_contract.py:38-121](file://tests/test_production_contract.py#L38-L121)
- [test_production_contract.py:124-206](file://tests/test_production_contract.py#L124-L206)
- [api.py:192-239](file://src/qmt_bridge/app/routers/api.py#L192-L239)
- [qmt_handler.py:284-300](file://src/qmt_bridge/app/services/qmt_handler.py#L284-L300)
- [sdk.py:291-333](file://src/qmt_bridge/sdk.py#L291-L333)

### WebSocket Testing Approach
The router exposes a WebSocket endpoint that pushes events from a queue populated by QMT callbacks. To test this:
- Start the service and connect via a WebSocket client.
- Trigger actions that generate events (e.g., orders/trades) and assert event types and payloads.
- For offline scenarios, verify that disconnect/reconnect events are emitted and that the service remains responsive.

Current implementation uses a simple polling loop to push events; tests should account for small delays when consuming messages.

**Section sources**
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:489-581](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L581)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

### Test Data Management
- Use minimal, deterministic inputs in unit tests (e.g., fixed stock codes, volumes, prices).
- For integration tests, rely on the running service’s data; guard any live trading operations behind environment flags.
- Centralize environment setup in conftest to avoid importing live accounts during test runs.

**Section sources**
- [conftest.py:1-14](file://tests/conftest.py#L1-L14)
- [verify_suite.py:145-198](file://tests/integration/verify_suite.py#L145-L198)

### Mock Strategies for QMT Terminal Dependencies
- Replace network calls in SDK using monkeypatch to substitute aiohttp.ClientSession with a fake session that controls responses and counts attempts.
- Patch xtdata functions to return controlled outputs for calendar and market data tests.
- Construct minimal service instances to isolate logic without initializing a live QMT connection.

**Section sources**
- [test_production_contract.py:154-190](file://tests/test_production_contract.py#L154-L190)
- [test_production_contract.py:193-206](file://tests/test_production_contract.py#L193-L206)
- [qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

### Error Handling and Status Code Mapping
- Disconnected or unavailable QMT states raise RuntimeError, which the router maps to HTTP 503.
- Invalid parameters yield HTTP 422.
- Timeouts produce HTTP 504.
- Internal errors map to HTTP 500.

Tests assert these mappings to ensure consistent client-facing behavior.

**Section sources**
- [api.py:75-100](file://src/qmt_bridge/app/routers/api.py#L75-L100)
- [test_production_contract.py:61-80](file://tests/test_production_contract.py#L61-L80)

## Dependency Analysis
The test suite depends on:
- pytest configuration defined in pyproject.toml
- Application modules for assertions and behavior verification
- External libraries mocked where necessary (aiohttp, xtdata)

```mermaid
graph LR
P["pytest config<br/>pyproject.toml"] --> T["Unit/Contract Tests<br/>test_production_contract.py"]
P --> I["Integration Tests<br/>integration/verify_suite.py"]
T --> R["Router<br/>api.py"]
T --> S["Service<br/>qmt_handler.py"]
T --> K["SDK<br/>sdk.py"]
I --> R
I --> S
```

**Diagram sources**
- [pyproject.toml:63-68](file://pyproject.toml#L63-L68)
- [test_production_contract.py:1-206](file://tests/test_production_contract.py#L1-L206)
- [verify_suite.py:1-338](file://tests/integration/verify_suite.py#L1-L338)
- [api.py:102-377](file://src/qmt_bridge/app/routers/api.py#L102-L377)
- [qmt_handler.py:35-759](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L759)
- [sdk.py:62-476](file://src/qmt_bridge/sdk.py#L62-L476)

**Section sources**
- [pyproject.toml:63-68](file://pyproject.toml#L63-L68)

## Performance Considerations
- Concurrency limit: The router uses a semaphore to cap concurrent requests, protecting the Windows VM and QMT terminal. Tests should validate that excessive load yields 429 responses.
- Timeouts: Both individual QMT operations and overall API requests have timeouts; tests should cover timeout paths by patching or simulating slow responses.
- WebSocket throughput: Current implementation polls a queue; for high-frequency events, consider upgrading to asyncio.Queue or more event-driven mechanisms.

Recommendations:
- Add load tests that send bursts of requests and assert rate-limiting behavior.
- Measure latency distributions for market data endpoints under varying loads.
- Simulate long-running WebSocket sessions to verify stability and memory usage.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- Service unreachable in integration tests: Ensure the service is running on the expected host/port and reachable from the test environment.
- Live order tests accidentally executed: Verify the environment flag is unset unless intentionally enabling live trading.
- Calendar endpoint validation failures: Confirm market and date formats match required constraints.
- SDK retry behavior surprises: Remember order POST requests do not retry; other endpoints retry on 5xx.

**Section sources**
- [verify_suite.py:24-33](file://tests/integration/verify_suite.py#L24-L33)
- [verify_suite.py:145-198](file://tests/integration/verify_suite.py#L145-L198)
- [test_production_contract.py:109-121](file://tests/test_production_contract.py#L109-L121)
- [test_production_contract.py:154-190](file://tests/test_production_contract.py#L154-L190)

## Conclusion
The QMT Gate project employs a layered testing strategy:
- Unit and contract tests validate service logic, router contracts, and SDK behavior without live QMT connections.
- Integration tests exercise the full stack through HTTP endpoints and optional live trading workflows guarded by environment flags.
- Robust mocking and environment isolation ensure safe, repeatable tests.
- Performance and reliability considerations are addressed via concurrency limits, timeouts, and careful WebSocket design.

Adhering to these practices ensures stable behavior in financial trading contexts while minimizing risk to live systems.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Running Tests
- Unit and contract tests: run pytest in the repository root to execute tests under tests/.
- Integration tests: start the service and run the integration suite to call endpoints on http://127.0.0.1:8001/api/v1.

**Section sources**
- [pyproject.toml:63-68](file://pyproject.toml#L63-L68)
- [verify_suite.py:1-33](file://tests/integration/verify_suite.py#L1-L33)

### Environment Variables for Safe Testing
- ACCOUNT_ID: Set to a test value to avoid live accounts.
- XTQUANT_PATH: Point to a local xtquant directory if needed.
- LOG_TO_FILE: Disable file logging in tests to reduce noise.

**Section sources**
- [conftest.py:9-13](file://tests/conftest.py#L9-L13)
- [config.py:76-127](file://src/qmt_bridge/app/core/config.py#L76-L127)

### Continuous Integration Setup Guidelines
- Install dependencies via uv sync or pip.
- Run unit and contract tests first; skip integration tests unless a service fixture is available.
- For integration tests, provision a container or VM with the service running, then execute the suite.
- Record coverage and report results; gate merges on passing tests.

[No sources needed since this section provides general guidance]