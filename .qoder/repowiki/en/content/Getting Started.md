# Getting Started

<cite>
**Referenced Files in This Document**
- [README.md](file://README.md)
- [pyproject.toml](file://pyproject.toml)
- [run.ps1](file://run.ps1)
- [src/qmt_bridge/main.py](file://src/qmt_bridge/main.py)
- [src/qmt_bridge/app/core/config.py](file://src/qmt_bridge/app/core/config.py)
- [src/qmt_bridge/app/routers/api.py](file://src/qmt_bridge/app/routers/api.py)
- [src/qmt_bridge/app/services/qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [src/qmt_bridge/sdk.py](file://src/qmt_bridge/sdk.py)
- [examples/client_usage.py](file://examples/client_usage.py)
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
This guide helps you deploy QMT Gate on Windows and connect to it from a Python client using the provided SDK. You will:
- Prepare your Windows environment and install QMT terminal
- Install dependencies with uv sync
- Configure environment variables (ACCOUNT_ID and MINI_QMT_PATH)
- Start the service with run.ps1
- Use the Python SDK to initialize an async client, query assets, and handle errors

The service wraps QMT/xtquant capabilities into HTTP and WebSocket APIs and exposes a Python SDK for easy consumption.

## Project Structure
At a high level:
- The FastAPI server is started via the entry point and script
- Configuration is centralized and loaded from environment variables and .env
- API routes expose trading, market data, and instrument endpoints
- A background QMT adapter manages connection lifecycle and callbacks
- The SDK provides an async client with retry logic and WebSocket event streaming

```mermaid
graph TB
Client["Python SDK Client"] --> API["FastAPI Server<br/>/api/v1/*"]
API --> Router["API Router<br/>/assets, /orders, /market_data, ..."]
Router --> Handler["QMT Adapter<br/>QMTService"]
Handler --> QMT["QMT Terminal<br/>xtquant"]
```

**Diagram sources**
- [src/qmt_bridge/main.py:62-67](file://src/qmt_bridge/main.py#L62-L67)
- [src/qmt_bridge/app/routers/api.py:102-119](file://src/qmt_bridge/app/routers/api.py#L102-L119)
- [src/qmt_bridge/app/services/qmt_handler.py:35-93](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L93)

**Section sources**
- [README.md:11-27](file://README.md#L11-L27)
- [src/qmt_bridge/main.py:62-67](file://src/qmt_bridge/main.py#L62-L67)

## Core Components
- Environment configuration: loads .env and validates required settings like ACCOUNT_ID and MINI_QMT_PATH
- Service entrypoint: starts FastAPI and initializes QMT connection with timeouts
- API router: defines REST endpoints and enforces concurrency and timeout policies
- QMT adapter: connects to QMT terminal, handles orders, market data, and events
- SDK client: async HTTP client with retries and WebSocket event listener

Key configuration variables include ACCOUNT_ID (required), MINI_QMT_PATH (QMT user data path), PORT (default 8001), TRADING_ENABLED (default False), and various timeouts.

**Section sources**
- [src/qmt_bridge/app/core/config.py:53-105](file://src/qmt_bridge/app/core/config.py#L53-L105)
- [src/qmt_bridge/main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [src/qmt_bridge/app/routers/api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [src/qmt_bridge/app/services/qmt_handler.py:35-93](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L93)
- [src/qmt_bridge/sdk.py:37-81](file://src/qmt_bridge/sdk.py#L37-L81)

## Architecture Overview
End-to-end flow from client to QMT:

```mermaid
sequenceDiagram
participant App as "Your App"
participant SDK as "QMTClient (SDK)"
participant API as "FastAPI /api/v1"
participant Router as "API Router"
participant QMTS as "QMTService"
participant QMT as "QMT Terminal"
App->>SDK : Initialize with host/port
App->>SDK : get_assets()
SDK->>API : GET /api/v1/assets
API->>Router : Route to /assets
Router->>QMTS : get_assets()
QMTS->>QMT : Query asset via xtquant
QMT-->>QMTS : Asset object
QMTS-->>Router : Asset object
Router-->>API : JSON {cash, market_value, total_asset}
API-->>SDK : 200 OK + JSON
SDK-->>App : AssetResponse
```

**Diagram sources**
- [src/qmt_bridge/sdk.py:153-159](file://src/qmt_bridge/sdk.py#L153-L159)
- [src/qmt_bridge/app/routers/api.py:120-134](file://src/qmt_bridge/app/routers/api.py#L120-L134)
- [src/qmt_bridge/app/services/qmt_handler.py:129-140](file://src/qmt_bridge/app/services/qmt_handler.py#L129-L140)

## Detailed Component Analysis

### Prerequisites
- Windows environment with PowerShell available
- QMT terminal installed and accessible; ensure MINI_QMT_PATH points to the correct user data directory
- Python 3.11+ (project requires >=3.11)
- uv package manager installed

Verify Python version and uv availability before proceeding.

**Section sources**
- [pyproject.toml:5-12](file://pyproject.toml#L5-L12)
- [run.ps1:14-17](file://run.ps1#L14-L17)

### Installation Steps
1. Clone or open the project directory in PowerShell.
2. Install dependencies:
   - Run uv sync to create and populate the virtual environment.
3. Configure environment:
   - Create a .env file at the repository root.
   - Set ACCOUNT_ID to your QMT account ID.
   - Set MINI_QMT_PATH to your QMT user data directory (e.g., the mini QMT userdata path).
   - Optional: set PORT (default 8001), TRADING_ENABLED (default False), LOG_LEVEL, and other settings documented in configuration.
4. Start the service:
   - Run .\run.ps1 start to launch the FastAPI server on the configured port.
5. Verify health:
   - Run .\run.ps1 health or curl http://127.0.0.1:8001/health to check status and QMT connectivity.

Notes:
- The default port is 8001. If another process uses this port, change PORT in .env or stop the conflicting process.
- Trading is disabled by default; enable TRADING_ENABLED only when ready to place real orders.

**Section sources**
- [README.md:11-27](file://README.md#L11-L27)
- [run.ps1:48-98](file://run.ps1#L48-L98)
- [src/qmt_bridge/app/core/config.py:76-105](file://src/qmt_bridge/app/core/config.py#L76-L105)

### First Connection Example (SDK)
Use the SDK to connect to the running service and query assets:

- Initialize the client with host and port matching your service configuration.
- Call get_assets() asynchronously and print results.
- Handle exceptions for network errors, timeouts, or service unavailability.

You can also explore more examples in the example file, which demonstrates positions, orders, market data, sectors, and WebSocket event listening.

**Section sources**
- [README.md:29-42](file://README.md#L29-L42)
- [src/qmt_bridge/sdk.py:62-81](file://src/qmt_bridge/sdk.py#L62-L81)
- [examples/client_usage.py:11-51](file://examples/client_usage.py#L11-L51)

### SDK Error Handling and Retries
- The SDK automatically retries on transient server errors (5xx) and network issues with linear backoff.
- Order submission requests are not retried to avoid duplicate orders.
- On non-retryable errors (4xx), the SDK raises a runtime error indicating failure details.
- For WebSocket events, the client reconnects with a delay if the connection drops.

Best practices:
- Wrap calls in try/except to catch RuntimeError and log meaningful messages.
- Use reasonable timeouts and max_retries based on your environment.
- For long-running listeners, manage the event loop and stop flags properly.

**Section sources**
- [src/qmt_bridge/sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [src/qmt_bridge/sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

### Service Startup Flow
When you run the service:
- FastAPI app is created and includes routers under /api/v1.
- During startup, the QMT service attempts to connect within a configured timeout.
- Health endpoint reports whether the service is connected to QMT.
- Logs are written to console and optionally to files based on configuration.

```mermaid
flowchart TD
Start(["Start Service"]) --> Init["Create FastAPI App"]
Init --> IncludeRouters["Include /api/v1 Routers"]
IncludeRouters --> ConnectQMT["Connect to QMT (timeout protected)"]
ConnectQMT --> Connected{"Connected?"}
Connected -- Yes --> Ready["Service Ready"]
Connected -- No --> Reconnect["Background Reconnect Loop"]
Ready --> Health["/health returns connected=true"]
Reconnect --> Health
```

**Diagram sources**
- [src/qmt_bridge/main.py:62-67](file://src/qmt_bridge/main.py#L62-L67)
- [src/qmt_bridge/main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [src/qmt_bridge/app/services/qmt_handler.py:605-698](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L698)

**Section sources**
- [src/qmt_bridge/main.py:62-103](file://src/qmt_bridge/main.py#L62-L103)
- [src/qmt_bridge/app/services/qmt_handler.py:605-698](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L698)

## Dependency Analysis
- Python version: >=3.11
- SDK dependencies: aiohttp, pydantic
- Server optional dependencies: fastapi, uvicorn, websockets, python-dotenv, loguru, pandas, numpy, etc.
- The service relies on QMT/xtquant libraries present on Windows; ensure XTQUANT_PATH or MINI_QMT_PATH is correctly set so imports succeed.

```mermaid
graph LR
Py["Python >=3.11"] --> SDK["SDK: aiohttp, pydantic"]
Py --> Server["Server: fastapi, uvicorn, websockets, dotenv, loguru"]
Server --> QMT["QMT/xtquant (Windows)"]
```

**Diagram sources**
- [pyproject.toml:5-45](file://pyproject.toml#L5-L45)
- [src/qmt_bridge/app/core/config.py:76-86](file://src/qmt_bridge/app/core/config.py#L76-L86)

**Section sources**
- [pyproject.toml:5-45](file://pyproject.toml#L5-L45)

## Performance Considerations
- Concurrency limit: The router limits concurrent requests to protect the Windows VM and QMT terminal. Excess requests receive a 429 response; clients should implement backoff.
- Timeouts:
  - QMT operation timeout protects individual calls.
  - API request timeout caps end-to-end latency.
  - Client-side timeout controls SDK request duration.
- Retries:
  - SDK retries on server errors with linear backoff.
  - Avoid retrying order submissions to prevent duplicates.
- Logging:
  - Enable file logging for production to capture structured logs.
  - Adjust LOG_LEVEL for verbosity.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide

Common setup issues and resolutions:

- QMT terminal connectivity fails
  - Ensure ACCOUNT_ID is set and matches a valid QMT account.
  - Verify MINI_QMT_PATH points to the correct user data directory.
  - Check that QMT terminal is installed and accessible on Windows.
  - Review logs for connection errors and reconnection attempts.

- Port conflicts (default 8001)
  - Another process may be using port 8001. Use .\run.ps1 status to check.
  - Stop the conflicting process or change PORT in .env.
  - Restart the service after changes.

- Permission problems
  - Ensure the service has read/write access to the QMT user data directory and logs folder.
  - Run PowerShell as Administrator if necessary to modify system ports or services.

- Trading disabled
  - By default, TRADING_ENABLED is False. Requests to place orders will be rejected.
  - Enable TRADING_ENABLED only when ready to trade and in a controlled environment.

- Missing .env or invalid configuration
  - Create .env at the repository root with ACCOUNT_ID and MINI_QMT_PATH.
  - Validate values and restart the service.

- Health check shows not connected
  - Use .\run.ps1 health to see current status.
  - Inspect logs for connection failures and adjust timeouts if needed.

- SDK connection errors
  - Confirm host and port match the running service.
  - Increase timeout or max_retries if network is slow.
  - Handle exceptions and log detailed error messages.

**Section sources**
- [src/qmt_bridge/app/core/config.py:76-105](file://src/qmt_bridge/app/core/config.py#L76-L105)
- [src/qmt_bridge/app/routers/api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [run.ps1:120-138](file://run.ps1#L120-L138)
- [src/qmt_bridge/main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [src/qmt_bridge/sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)

## Conclusion
You now have the essentials to deploy QMT Gate on Windows, configure it securely, and connect via the Python SDK. Start with reading-only operations (assets, positions, market data) before enabling trading. Use the health endpoint and logs to monitor connectivity and performance. Apply the troubleshooting steps to resolve common issues quickly.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Environment Variables Reference
- ACCOUNT_ID: Required. Your QMT account ID.
- MINI_QMT_PATH: Required. Path to QMT user data directory.
- HOST: Default 127.0.0.1. Bind address for the service.
- PORT: Default 8001. HTTP server port.
- TRADING_ENABLED: Default False. Enables order submission when true.
- LOG_LEVEL: Default INFO. Controls log verbosity.
- LOG_DIR: Default logs. Directory for log files.
- LOG_TO_FILE: Default True. Writes logs to files.
- QMT_CONNECT_TIMEOUT: Default 10 seconds. Timeout for initial QMT connection.
- QMT_OPERATION_TIMEOUT: Default 30 seconds. Timeout per QMT operation.
- API_REQUEST_TIMEOUT: Default 60 seconds. End-to-end API request timeout.
- MAX_RETRY_ATTEMPTS: Default 3. SDK retry count for server errors.
- RETRY_DELAY: Default 1.0 seconds. Base delay between retries.
- MAX_CONCURRENT_REQUESTS: Default 100. Max concurrent requests allowed.

**Section sources**
- [src/qmt_bridge/app/core/config.py:53-157](file://src/qmt_bridge/app/core/config.py#L53-L157)

### Quick Commands
- Install dependencies: uv sync
- Start service: .\run.ps1 start
- Check health: .\run.ps1 health
- View logs: .\run.ps1 logs
- Check status: .\run.ps1 status

**Section sources**
- [run.ps1:26-45](file://run.ps1#L26-L45)
- [run.ps1:48-98](file://run.ps1#L48-L98)
- [run.ps1:108-138](file://run.ps1#L108-L138)