# Configuration Management

<cite>
**Referenced Files in This Document**
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [main.py](file://src/qmt_bridge/main.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [pyproject.toml](file://pyproject.toml)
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
This document explains the centralized configuration system for the QMT Bridge service. It covers how environment variables are loaded, validated, and exposed as a type-safe settings object used across the application. It documents all configuration options (QMT connection parameters, service timeouts and retries, logging and operational flags), the configuration hierarchy and defaults, validation rules that protect stability, security considerations for sensitive values, environment-specific setups, and example deployment scenarios.

## Project Structure
The configuration is centralized in a single module that:
- Loads optional .env files
- Reads environment variables with defaults
- Validates critical parameters at startup
- Initializes logging and prints a masked summary
- Exposes a global settings object consumed by the rest of the app

```mermaid
graph TB
A["Environment Variables<br/>and .env"] --> B["Settings Loader<br/>(config.py)"]
B --> C["FastAPI App Startup<br/>(main.py)"]
C --> D["API Router<br/>(api.py)"]
C --> E["QMT Service<br/>(qmt_handler.py)"]
D --> E
E --> F["xtquant / QMT"]
```

**Diagram sources**
- [config.py:21-36](file://src/qmt_bridge/app/core/config.py#L21-L36)
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [api.py:25-33](file://src/qmt_bridge/app/routers/api.py#L25-L33)
- [qmt_handler.py:53-74](file://src/qmt_bridge/app/services/qmt_handler.py#L53-L74)

**Section sources**
- [config.py:1-180](file://src/qmt_bridge/app/core/config.py#L1-L180)
- [main.py:1-121](file://src/qmt_bridge/main.py#L1-L121)

## Core Components
- Settings loader: centralizes environment loading, defaults, validation, and logging initialization.
- Application startup: uses settings to start QMT service with timeout protection and registers routes.
- API router: enforces concurrency limits and request timeouts using settings.
- QMT service: consumes account and path settings to connect to QMT and manage lifecycle.

Key responsibilities:
- Type-safe access via a single global settings object
- Fail-fast validation on startup
- Centralized logging configuration and JSON file output
- Security guard for trading operations

**Section sources**
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [qmt_handler.py:53-74](file://src/qmt_bridge/app/services/qmt_handler.py#L53-L74)

## Architecture Overview
Configuration flows from environment into a single source of truth, then propagates to runtime behavior:

```mermaid
sequenceDiagram
participant Env as "Environment/.env"
participant CFG as "Settings (config.py)"
participant APP as "FastAPI (main.py)"
participant ROUTE as "Router (api.py)"
participant Svc as "QMTService (qmt_handler.py)"
Env->>CFG : Load variables and defaults
CFG-->>APP : Global settings object
APP->>APP : Lifespan start
APP->>Svc : Start QMT with connect timeout
Note over APP,Svc : Uses QMT_CONNECT_TIMEOUT
ROUTE->>ROUTE : Enforce MAX_CONCURRENT_REQUESTS
ROUTE->>Svc : Call with operation timeout
Note over ROUTE,Svc : Uses QMT_OPERATION_TIMEOUT and API_REQUEST_TIMEOUT
```

**Diagram sources**
- [config.py:76-157](file://src/qmt_bridge/app/core/config.py#L76-L157)
- [main.py:44-59](file://src/qmt_bridge/main.py#L44-L59)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [qmt_handler.py:76-92](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L92)

## Detailed Component Analysis

### Settings Loader (config.py)
Responsibilities:
- Optional .env loading
- Environment variable reading with defaults
- Validation of critical numeric settings
- Logging setup (console + JSON file handler)
- Masked logging of sensitive values

Configuration options and behavior:
- QMT connection parameters
  - ACCOUNT_ID: required; raises error if missing
  - MINI_QMT_PATH: default provided for common Windows deployment
  - XTQUANT_PATH: optional; when set, prepends to sys.path so xtquant can be imported
- Service settings
  - HOST: default 127.0.0.1
  - PORT: default 8001
  - TRADING_ENABLED: default False; gate for order submission
  - QMT_CONNECT_TIMEOUT: positive integer seconds
  - QMT_OPERATION_TIMEOUT: positive integer seconds
  - API_REQUEST_TIMEOUT: positive integer seconds
  - MAX_RETRY_ATTEMPTS: >= 1
  - RETRY_DELAY: > 0 seconds
  - MAX_CONCURRENT_REQUESTS: >= 1
  - HEALTH_CHECK_INTERVAL: seconds
- Operational parameters
  - LOG_LEVEL: uppercase level string
  - LOG_DIR: directory for JSON logs
  - LOG_TO_FILE: boolean flag enabling file logging

Validation rules:
- All timeout fields must be positive integers
- Retry attempts must be >= 1
- Retry delay must be > 0
- Max concurrent requests must be >= 1

Security:
- ACCOUNT_ID is required and logged in masked form
- Trading is disabled by default to prevent accidental orders
- Host defaults to loopback; expose only through controlled networks

Hot-reloading:
- The current implementation loads configuration once at import time. There is no built-in hot-reload mechanism. To support dynamic updates, add a reload function that re-reads environment variables, validates, and updates the global settings instance or use a process restart strategy.

**Section sources**
- [config.py:21-36](file://src/qmt_bridge/app/core/config.py#L21-L36)
- [config.py:76-157](file://src/qmt_bridge/app/core/config.py#L76-L157)
- [config.py:159-179](file://src/qmt_bridge/app/core/config.py#L159-L179)

### Application Startup (main.py)
- Creates FastAPI app and includes API router under /api/v1
- Lifespan manager starts QMT service with a connect timeout derived from settings
- Adds middleware to attach trace id and response time headers
- Provides /health endpoint reporting QMT connectivity

Usage of settings:
- QMT_CONNECT_TIMEOUT protects startup
- HOST and PORT control server binding

**Section sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [main.py:70-103](file://src/qmt_bridge/main.py#L70-L103)
- [main.py:106-117](file://src/qmt_bridge/main.py#L106-L117)

### API Router (api.py)
- Enforces concurrency limit via an asyncio semaphore initialized from MAX_CONCURRENT_REQUESTS
- Wraps QMT calls with per-operation timeout (QMT_OPERATION_TIMEOUT) and overall API timeout (API_REQUEST_TIMEOUT)
- Maps errors to HTTP status codes (e.g., 429 for too many requests, 504 for timeouts, 503 for unavailable)
- Protects order submission with TRADING_ENABLED check

Concurrency and timeouts:
- Semaphore acquisition has a short wait window; otherwise returns 429
- Each QMT call runs in a thread and is bounded by operation timeout
- Entire API call bounded by API_REQUEST_TIMEOUT

**Section sources**
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)

### QMT Service (qmt_handler.py)
- Singletons hold account_id and mini_qmt_path from settings
- Manages lifecycle: start, stop, reconnect
- Subscribes to account events and pushes to queue for WebSocket consumers
- Provides data and trading methods wrapped around xtquant

Connection details:
- Uses XtQuantTrader with mini_qmt_path and session_id
- Subscribes to account after successful connect
- Reconnect logic creates new trader instances and syncs missed orders/trades

**Section sources**
- [qmt_handler.py:53-74](file://src/qmt_bridge/app/services/qmt_handler.py#L53-L74)
- [qmt_handler.py:76-92](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L92)
- [qmt_handler.py:605-698](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L698)

### Client SDK (sdk.py)
- Defines QMTClientConfig with host, port, timeout, max_retries, retry_delay
- Implements retry logic with linear backoff for 5xx and network errors
- Provides convenience methods for trading and market data
- WebSocket listener for ORDER_UPDATE and TRADE_REPORT events

Note: SDK-level retries complement server-side timeouts but do not replace them.

**Section sources**
- [sdk.py:37-59](file://src/qmt_bridge/sdk.py#L37-L59)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

## Dependency Analysis
Configuration dependencies across modules:

```mermaid
graph LR
CFG["settings (config.py)"] --> MAIN["FastAPI lifespan (main.py)"]
CFG --> ROUTE["API router (api.py)"]
CFG --> SVC["QMT service (qmt_handler.py)"]
ROUTE --> SVC
MAIN --> SVC
```

- main.py imports settings to bind host/port and enforce connect timeout
- api.py imports settings to initialize concurrency limiter and apply timeouts
- qmt_handler.py imports settings to obtain account_id and mini_qmt_path

**Diagram sources**
- [main.py:23-25](file://src/qmt_bridge/main.py#L23-L25)
- [api.py:25-33](file://src/qmt_bridge/app/routers/api.py#L25-L33)
- [qmt_handler.py:24-25](file://src/qmt_bridge/app/services/qmt_handler.py#L24-L25)

**Section sources**
- [main.py:23-25](file://src/qmt_bridge/main.py#L23-L25)
- [api.py:25-33](file://src/qmt_bridge/app/routers/api.py#L25-L33)
- [qmt_handler.py:24-25](file://src/qmt_bridge/app/services/qmt_handler.py#L24-L25)

## Performance Considerations
- Concurrency: MAX_CONCURRENT_REQUESTS controls maximum simultaneous requests to protect the underlying QMT terminal and VM resources.
- Timeouts:
  - QMT_CONNECT_TIMEOUT prevents long startup hangs
  - QMT_OPERATION_TIMEOUT bounds individual QMT calls
  - API_REQUEST_TIMEOUT bounds entire HTTP request processing
- Retries:
  - Server-side: MAX_RETRY_ATTEMPTS and RETRY_DELAY influence resilience to transient failures
  - Client-side: SDK retries with linear backoff for 5xx and network errors
- Logging:
  - JSON file logging enables structured analysis; ensure log rotation in production
- Health checks:
  - HEALTH_CHECK_INTERVAL can be used by orchestrators to probe readiness

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and diagnostics:
- Missing ACCOUNT_ID: startup fails with explicit error; ensure it is set in environment or .env
- QMT connection failure:
  - Check MINI_QMT_PATH points to correct user data directory
  - Verify QMT_CONNECT_TIMEOUT is sufficient for your environment
  - Review logs for “QMT Connected successfully” or connection errors
- Too many concurrent requests:
  - Increase MAX_CONCURRENT_REQUESTS or reduce client concurrency
  - Observe 429 responses indicating overload
- Timeouts:
  - If you see 504, increase QMT_OPERATION_TIMEOUT or API_REQUEST_TIMEOUT
  - Investigate slow QMT operations or network latency
- Trading disabled:
  - Order endpoints return 403 when TRADING_ENABLED=False; enable only in appropriate environments
- Logs:
  - Enable LOG_TO_FILE and inspect logs directory for JSON entries
  - Adjust LOG_LEVEL for more verbose output during debugging

**Section sources**
- [config.py:92-105](file://src/qmt_bridge/app/core/config.py#L92-L105)
- [config.py:142-157](file://src/qmt_bridge/app/core/config.py#L142-L157)
- [api.py:44-49](file://src/qmt_bridge/app/routers/api.py#L44-L49)
- [api.py:65-100](file://src/qmt_bridge/app/routers/api.py#L65-L100)
- [qmt_handler.py:76-92](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L92)

## Conclusion
The centralized configuration system provides a robust foundation for operating the QMT Bridge service safely and predictably. It enforces strict validation, exposes type-safe settings, and integrates seamlessly with the application’s startup, routing, and service layers. By tuning timeouts, concurrency, and retry policies, operators can balance reliability and performance across diverse deployments. Security is addressed through mandatory credentials, safe defaults, and masked logging. While hot-reloading is not currently implemented, the design allows future extension to support dynamic configuration updates.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Configuration Options Reference
- QMT connection parameters
  - ACCOUNT_ID: Required; identifies the trading account
  - MINI_QMT_PATH: Path to mini QMT user data directory
  - XTQUANT_PATH: Optional; adds xtquant library path to sys.path
- Service settings
  - HOST: Default 127.0.0.1
  - PORT: Default 8001
  - TRADING_ENABLED: Default False; gates order submission
  - QMT_CONNECT_TIMEOUT: Positive integer seconds
  - QMT_OPERATION_TIMEOUT: Positive integer seconds
  - API_REQUEST_TIMEOUT: Positive integer seconds
  - MAX_RETRY_ATTEMPTS: >= 1
  - RETRY_DELAY: > 0 seconds
  - MAX_CONCURRENT_REQUESTS: >= 1
  - HEALTH_CHECK_INTERVAL: Seconds
- Operational parameters
  - LOG_LEVEL: Uppercase log level
  - LOG_DIR: Directory for JSON logs
  - LOG_TO_FILE: Enable file logging

Defaults and validation are enforced at startup; invalid values raise errors before the service becomes ready.

**Section sources**
- [config.py:76-157](file://src/qmt_bridge/app/core/config.py#L76-L157)

### Security Considerations
- Keep ACCOUNT_ID and any secrets out of version control; use .env and restrict file permissions
- TRADING_ENABLED should remain False outside authorized environments
- Bind to 127.0.0.1 unless explicitly exposing via reverse proxy with authentication and TLS
- Use minimal privileges for the process running the service
- Audit logs regularly; avoid logging sensitive data beyond masked identifiers

**Section sources**
- [config.py:92-105](file://src/qmt_bridge/app/core/config.py#L92-L105)
- [config.py:159-179](file://src/qmt_bridge/app/core/config.py#L159-L179)
- [README.md:73-78](file://README.md#L73-L78)

### Deployment Scenarios and Example Setups
- Local development
  - Set ACCOUNT_ID and MINI_QMT_PATH
  - Leave TRADING_ENABLED as False
  - Use default HOST and PORT
  - Enable LOG_TO_FILE and set LOG_LEVEL to DEBUG for detailed logs
- Staging/QA
  - Enable TRADING_ENABLED only if required for testing
  - Tune MAX_CONCURRENT_REQUESTS and timeouts based on load tests
  - Use dedicated MINI_QMT_PATH per environment
- Production
  - Restrict HOST to internal interface or use reverse proxy
  - Ensure TRADING_ENABLED is True only in authorized environments
  - Set conservative timeouts and concurrency limits
  - Configure log rotation and monitoring for health endpoint
  - Back up and secure .env and any secrets management

Example environment variables (conceptual):
- ACCOUNT_ID=your_account
- MINI_QMT_PATH=C:/国金证券QMT交易端/userdata_mini
- TRADING_ENABLED=True|False
- HOST=127.0.0.1
- PORT=8001
- QMT_CONNECT_TIMEOUT=10
- QMT_OPERATION_TIMEOUT=30
- API_REQUEST_TIMEOUT=60
- MAX_RETRY_ATTEMPTS=3
- RETRY_DELAY=1.0
- MAX_CONCURRENT_REQUESTS=100
- LOG_LEVEL=INFO
- LOG_DIR=logs
- LOG_TO_FILE=True
- HEALTH_CHECK_INTERVAL=30

**Section sources**
- [README.md:11-27](file://README.md#L11-L27)
- [config.py:76-157](file://src/qmt_bridge/app/core/config.py#L76-L157)

### Data Models Used by Configuration-Driven APIs
- OrderRequest and related models define the contract between clients and the API; they are independent of server configuration but interact with settings like TRADING_ENABLED and timeouts.

**Section sources**
- [models.py:43-57](file://src/qmt_bridge/app/schemas/models.py#L43-L57)