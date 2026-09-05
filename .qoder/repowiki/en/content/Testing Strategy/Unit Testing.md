# Unit Testing

<cite>
**Referenced Files in This Document**
- [conftest.py](file://tests/conftest.py)
- [test_production_contract.py](file://tests/test_production_contract.py)
- [verify_suite.py](file://tests/integration/verify_suite.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [pyproject.toml](file://pyproject.toml)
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
This document explains the unit testing strategy for the QMT Gate project with a focus on safe, deterministic tests that never touch live trading systems. It covers:
- Test environment isolation via pytest configuration to prevent accidental live account access
- Mocking strategies for QMT terminal dependencies and external SDK calls
- Test data management patterns and fixture organization
- Unit testing approaches for API endpoints, business logic services, and data models
- Best practices for writing effective unit tests in financial trading systems (isolation, mocking, assertions)

## Project Structure
The test suite is organized under tests with clear separation between unit-level contract tests and integration verification suites:
- tests/conftest.py sets up a safe environment before any imports or tests run
- tests/test_production_contract.py contains unit tests that validate behavior without connecting to QMT
- tests/integration/verify_suite.py runs against a running server for end-to-end checks (not part of unit tests)

```mermaid
graph TB
A["pytest config<br/>pyproject.toml"] --> B["tests/conftest.py"]
B --> C["Unit tests<br/>test_production_contract.py"]
C --> D["Service layer<br/>qmt_handler.py"]
C --> E["API router<br/>api.py"]
C --> F["Models<br/>models.py"]
C --> G["SDK client<br/>sdk.py"]
H["Integration suite<br/>verify_suite.py"] -. optional .-> I["Running server"]
```

**Diagram sources**
- [pyproject.toml:63-69](file://pyproject.toml#L63-L69)
- [conftest.py:1-14](file://tests/conftest.py#L1-L14)
- [test_production_contract.py:1-206](file://tests/test_production_contract.py#L1-L206)
- [qmt_handler.py:1-759](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L759)
- [api.py:1-377](file://src/qmt_bridge/app/routers/api.py#L1-L377)
- [models.py:1-92](file://src/qmt_bridge/app/schemas/models.py#L1-L92)
- [sdk.py:1-476](file://src/qmt_bridge/sdk.py#L1-L476)

**Section sources**
- [pyproject.toml:63-69](file://pyproject.toml#L63-L69)
- [conftest.py:1-14](file://tests/conftest.py#L1-L14)

## Core Components
- Safe environment isolation: conftest.py ensures importing the server cannot reach a live account by setting environment variables and adjusting module search paths before any application code loads.
- Service layer: qmt_handler.py implements QMTService, which wraps xtquant interactions and exposes methods like submit_order, get_assets, get_positions, query_orders, query_trades, and market data retrieval.
- API router: api.py defines HTTP endpoints, enforces concurrency limits, timeouts, and maps service errors to appropriate HTTP status codes.
- Data models: models.py defines Pydantic schemas for requests and responses, including enums for direction and order status.
- SDK client: sdk.py provides an async client with retry logic, request helpers, and convenience methods like buy/sell and calendar queries.

Key testing implications:
- All tests must avoid real network calls and QMT connections
- Use mocks to replace xtquant components and SDK HTTP calls
- Validate error mapping from service exceptions to HTTP status codes
- Ensure price type selection and order remark formatting are correct

**Section sources**
- [qmt_handler.py:35-127](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L127)
- [api.py:31-118](file://src/qmt_bridge/app/routers/api.py#L31-L118)
- [models.py:17-57](file://src/qmt_bridge/app/schemas/models.py#L17-L57)
- [sdk.py:62-137](file://src/qmt_bridge/sdk.py#L62-L137)

## Architecture Overview
The unit tests exercise the following flow without touching live systems:
- Tests construct minimal service instances or use fixtures to isolate behavior
- API endpoint tests call router functions directly and assert HTTPException mappings
- SDK tests monkeypatch HTTP calls to verify retry behavior and payload construction
- Service tests mock the underlying trader to validate order submission parameters and error handling

```mermaid
sequenceDiagram
participant T as "Test"
participant R as "Router"
participant S as "QMTService"
participant X as "xtquant Trader"
participant M as "Mocked Dependencies"
T->>R : Call endpoint function
R->>S : Invoke service method
S->>M : Check connection / call mocked trader
M-->>S : Return controlled result or raise
S-->>R : Return value or raise RuntimeError
R-->>T : Raise HTTPException with mapped status
T->>T : Assert status code and response shape
```

**Diagram sources**
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)
- [qmt_handler.py:102-140](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L140)
- [test_production_contract.py:61-80](file://tests/test_production_contract.py#L61-L80)

## Detailed Component Analysis

### Test Infrastructure Setup
- Environment isolation: conftest.py sets ACCOUNT_ID, XTQUANT_PATH, and LOG_TO_FILE to ensure no live account usage and suppress file logging during tests.
- Module path adjustment: sys.path includes a local xtquant stub directory so imports succeed without requiring the full QMT installation.
- Pytest configuration: pyproject.toml defines testpaths and addopts for consistent execution across environments.

Guidelines:
- Always rely on conftest.py for environment setup; do not hardcode credentials or paths in tests
- Keep tests import-safe; avoid side effects at import time
- Use environment flags to toggle integration vs unit tests when needed

**Section sources**
- [conftest.py:1-14](file://tests/conftest.py#L1-L14)
- [pyproject.toml:63-69](file://pyproject.toml#L63-L69)

### Mock Strategies for QMT Terminal Dependencies
- FakeTrader pattern: The tests define a minimal FakeTrader class that records calls and returns predictable values, enabling assertions on how service methods invoke the underlying trader.
- Selective attribute mocking: For cases where only specific trader methods are used, a NoneTrader uses __getattr__ to return None for targeted methods, simulating unavailable responses.
- External library patching: The SDK tests use monkeypatch to replace aiohttp.ClientSession and xtdata.get_trading_calendar to control network and data responses deterministically.

Best practices:
- Prefer small, focused mocks over large global patches
- Record interactions to assert call arguments and sequence
- Use parameterized tests to cover multiple input scenarios efficiently

**Section sources**
- [test_production_contract.py:21-35](file://tests/test_production_contract.py#L21-L35)
- [test_production_contract.py:92-107](file://tests/test_production_contract.py#L92-L107)
- [test_production_contract.py:124-151](file://tests/test_production_contract.py#L124-L151)
- [test_production_contract.py:154-190](file://tests/test_production_contract.py#L154-L190)
- [test_production_contract.py:193-206](file://tests/test_production_contract.py#L193-L206)

### Test Data Management Patterns
- In-memory request objects: Tests construct OrderRequest instances with explicit fields to validate routing and service behavior without relying on external data files.
- Controlled responses: Monkeypatched functions return deterministic payloads (e.g., calendar dates, order IDs), ensuring stable assertions.
- Minimal state: Services are constructed with object.__new__ to bypass initialization side effects, then manually set connected/account/trader attributes for isolated tests.

Recommendations:
- Keep test data close to the test case for clarity
- Avoid shared mutable state between tests; reset or recreate mocks per test
- Use fixtures sparingly; prefer inline setup for simple cases to reduce coupling

**Section sources**
- [test_production_contract.py:38-59](file://tests/test_production_contract.py#L38-L59)
- [test_production_contract.py:124-151](file://tests/test_production_contract.py#L124-L151)

### Fixture Organization
- Current state: The test suite does not define reusable pytest fixtures beyond environment setup in conftest.py. Most tests create minimal service instances locally using make_service helper functions.
- Suggested evolution: Introduce fixtures for common scenarios such as connected/disconnected service states, mocked traders, and SDK clients with patched sessions to reduce duplication.

Example fixture ideas:
- connected_service: Returns a QMTService instance with connected=True and a FakeTrader
- disconnected_service: Returns a QMTService instance with connected=False
- mocked_xtdata: Patches xtdata methods to return controlled datasets

**Section sources**
- [test_production_contract.py:30-35](file://tests/test_production_contract.py#L30-L35)

### Unit Testing Approaches for Individual Components

#### API Endpoints
- Endpoint validation: Tests call router functions directly and assert HTTPException status codes for invalid inputs (e.g., trading calendar parameters).
- Error mapping: Tests verify that service-level RuntimeErrors map to 503 for “not connected” or “unavailable” conditions.
- Concurrency and timeout wrappers: While not fully exercised here, the router’s _call_api and _call_qmt provide consistent timeout and exception handling that should be validated in additional tests.

```mermaid
flowchart TD
Start(["Call Router Function"]) --> Validate["Validate Parameters"]
Validate --> Valid{"Valid?"}
Valid --> |No| Raise422["Raise HTTPException 422"]
Valid --> |Yes| CallService["Call Service Method"]
CallService --> Connected{"Connected?"}
Connected --> |No| Raise503["Raise HTTPException 503"]
Connected --> |Yes| Execute["Execute Underlying Call"]
Execute --> Success{"Success?"}
Success --> |No| Raise500["Raise HTTPException 500"]
Success --> |Yes| ReturnData["Return JSON Response"]
```

**Diagram sources**
- [api.py:192-239](file://src/qmt_bridge/app/routers/api.py#L192-L239)
- [api.py:55-100](file://src/qmt_bridge/app/routers/api.py#L55-L100)
- [test_production_contract.py:73-80](file://tests/test_production_contract.py#L73-L80)
- [test_production_contract.py:109-122](file://tests/test_production_contract.py#L109-L122)

**Section sources**
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [api.py:192-239](file://src/qmt_bridge/app/routers/api.py#L192-L239)
- [test_production_contract.py:61-80](file://tests/test_production_contract.py#L61-L80)
- [test_production_contract.py:109-122](file://tests/test_production_contract.py#L109-L122)

#### Business Logic Services
- Price type selection: Tests assert that positive prices map to FIX_PRICE and zero prices map to MARKET_PEER_PRICE_FIRST, validating critical trading semantics.
- Disconnection handling: Tests confirm that account queries fail closed with RuntimeError when the service is not connected.
- Unavailable responses: Tests simulate trader returning None and assert that service raises RuntimeError indicating unavailability.

```mermaid
classDiagram
class QMTService {
+bool connected
+object account
+object trader
+submit_order(order) int
+get_assets() object
+get_positions() list
+query_orders(cancelable_only) list
+query_trades() list
+get_trading_calendar(market,start,end) list
}
class FakeTrader {
+calls list
+order_stock(*args) int
}
QMTService --> FakeTrader : "uses"
```

**Diagram sources**
- [qmt_handler.py:35-127](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L127)
- [test_production_contract.py:21-35](file://tests/test_production_contract.py#L21-L35)

**Section sources**
- [test_production_contract.py:38-59](file://tests/test_production_contract.py#L38-L59)
- [test_production_contract.py:61-70](file://tests/test_production_contract.py#L61-L70)
- [test_production_contract.py:92-107](file://tests/test_production_contract.py#L92-L107)

#### Data Models
- Enum correctness: Direction enum values align with QMT conventions (BUY=23, SELL=24), ensuring compatibility with downstream systems.
- Request/response shapes: Tests construct OrderRequest with required fields and validate that responses conform to expected structures.

Guidelines:
- Validate model constraints (e.g., volume > 0) through Pydantic and assert failures in tests
- Keep enums centralized and referenced consistently across service and API layers

**Section sources**
- [models.py:31-57](file://src/qmt_bridge/app/schemas/models.py#L31-L57)
- [test_production_contract.py:47-59](file://tests/test_production_contract.py#L47-L59)

#### SDK Client
- Retry behavior: Tests verify that POST /orders does not retry on server errors, while other endpoints respect max_retries and linear backoff.
- Payload construction: Tests assert that market codes are normalized (e.g., SH) and order remarks are formatted correctly.
- Calendar passthrough: Tests confirm that get_trading_calendar delegates to xtdata and returns expected results when patched.

```mermaid
sequenceDiagram
participant T as "Test"
participant C as "QMTClient"
participant S as "aiohttp Session"
T->>C : buy(code, volume, ...)
C->>C : Build payload with direction and remark
C->>S : POST /orders with json payload
S-->>C : Status and payload
C-->>T : OrderResponse
T->>T : Assert order_id and payload fields
```

**Diagram sources**
- [sdk.py:374-398](file://src/qmt_bridge/sdk.py#L374-L398)
- [test_production_contract.py:124-151](file://tests/test_production_contract.py#L124-L151)
- [test_production_contract.py:154-190](file://tests/test_production_contract.py#L154-L190)

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [test_production_contract.py:124-151](file://tests/test_production_contract.py#L124-L151)
- [test_production_contract.py:154-190](file://tests/test_production_contract.py#L154-L190)

## Dependency Analysis
The unit tests depend on:
- FastAPI HTTPException for endpoint error mapping
- xtquant constants for price types
- asyncio for asynchronous router calls
- pytest markers and parametrize for scenario coverage

External dependencies are isolated via:
- Monkeypatching aiohttp.ClientSession
- Patching xtdata functions
- Using FakeTrader to avoid real QMT connections

```mermaid
graph TB
T["Unit Tests"] --> R["Router"]
T --> S["Service"]
T --> K["SDK Client"]
R --> S
S --> X["xtquant (mocked)"]
K --> A["aiohttp (mocked)"]
```

**Diagram sources**
- [test_production_contract.py:1-206](file://tests/test_production_contract.py#L1-L206)
- [api.py:1-377](file://src/qmt_bridge/app/routers/api.py#L1-L377)
- [qmt_handler.py:1-759](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L759)
- [sdk.py:1-476](file://src/qmt_bridge/sdk.py#L1-L476)

**Section sources**
- [test_production_contract.py:1-206](file://tests/test_production_contract.py#L1-L206)

## Performance Considerations
- Keep unit tests fast by avoiding real I/O and heavy data transformations
- Use minimal mocks and in-memory data structures
- Parameterize tests to cover edge cases without duplicating setup code
- Avoid global state; reset or recreate mocks per test to maintain isolation

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- Import errors due to missing xtquant: Ensure conftest.py adds the xtquant stub path and environment variables are set before imports
- Unexpected live calls: Verify that all external calls are monkeypatched or replaced with mocks; check that settings.TRADING_ENABLED prevents real orders in production-like flows
- Flaky tests: Ensure deterministic responses from mocks and avoid reliance on system time or network timing

Debugging tips:
- Print or log mock call history to inspect arguments passed to underlying systems
- Use pytest.raises to assert specific exceptions and messages
- Isolate failing tests by reducing scope to the smallest reproducible case

**Section sources**
- [conftest.py:1-14](file://tests/conftest.py#L1-L14)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [test_production_contract.py:61-80](file://tests/test_production_contract.py#L61-L80)

## Conclusion
The QMT Gate test suite demonstrates robust unit testing practices tailored for financial trading systems:
- Safe environment isolation prevents accidental live account access
- Effective mocking strategies replace QMT terminal dependencies and external SDK calls
- Clear separation of concerns between API, service, and SDK layers enables precise testing
- Parameterized tests and focused assertions validate critical trading semantics like price types and error mapping

Adopting these patterns ensures reliable, maintainable tests that protect against regressions in sensitive trading workflows.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Guidelines for Writing Effective Unit Tests
- Mock external dependencies early and explicitly
- Assert both outcomes and side effects (e.g., recorded calls, raised exceptions)
- Keep tests independent; avoid shared mutable state
- Use descriptive test names and organize by component or scenario
- Cover error paths and edge cases, especially for financial operations

[No sources needed since this section provides general guidance]