# Installation and Setup

<cite>
**Referenced Files in This Document**
- [README.md](file://README.md)
- [pyproject.toml](file://pyproject.toml)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [sdk_guide.md](file://docs/guides/sdk_guide.md)
- [client_usage.py](file://examples/client_usage.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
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
This document provides comprehensive installation and setup guidance for the QMT Gate Python SDK (qmt-data-bridge). It covers environment requirements, pip-based installation options, initial configuration using QMTClientConfig, connection parameters (host, port, timeout, retries), and step-by-step instructions to initialize the client, validate connectivity via get_health, and apply common configuration patterns for different deployment scenarios.

The SDK is a lightweight asynchronous HTTP/WebSocket client that connects to a deployed QMT Bridge service. The service runs on Windows/QMT environments and exposes standard HTTP/WS endpoints; the SDK handles URL construction, timeouts, retries, and event streaming.

## Project Structure
At a high level:
- The SDK package is defined under src/qmt_bridge with the client implementation in sdk.py.
- Configuration and models are in app/core/config.py and app/schemas/models.py.
- Examples demonstrate usage patterns in examples/client_usage.py.
- Documentation and guides are in docs/guides/sdk_guide.md and docs/api/reference.md.
- The project metadata and dependencies are declared in pyproject.toml.

```mermaid
graph TB
A["Your Application"] --> B["QMTClient (SDK)"]
B --> C["HTTP / WS Endpoints"]
C --> D["FastAPI Service"]
D --> E["QMT Adapter Layer"]
E --> F["xtquant / QMT"]
```

**Diagram sources**
- [README.md:5-7](file://README.md#L5-L7)
- [sdk.py:62-82](file://src/qmt_bridge/sdk.py#L62-L82)

**Section sources**
- [README.md:57-69](file://README.md#L57-L69)
- [pyproject.toml:5-28](file://pyproject.toml#L5-L28)

## Core Components
- QMTClientConfig: Dataclass holding connection settings such as host, port, timeout, max_retries, retry_delay.
- QMTClient: Asynchronous client that wraps HTTP calls with retry logic and supports WebSocket event listening.
- Models: Pydantic models for requests/responses (e.g., OrderRequest, AssetResponse, Position).

Key responsibilities:
- Build base URLs for REST API and WebSocket endpoints from config.
- Perform HTTP requests with automatic retries for server errors and network issues.
- Provide convenience methods for assets, positions, orders, market data, sectors, instruments, trading calendar, financials, dividends, subscriptions, and downloads.
- Stream order updates and trade reports via WebSocket callbacks.

**Section sources**
- [sdk.py:37-82](file://src/qmt_bridge/sdk.py#L37-L82)
- [models.py:43-76](file://src/qmt_bridge/app/schemas/models.py#L43-L76)

## Architecture Overview
The SDK communicates with a remote QMT Bridge service over HTTP and WebSocket. The client constructs URLs based on QMTClientConfig and uses aiohttp for networking. Health checks, asset queries, and other operations are exposed as async methods. WebSocket events are handled by registering callbacks and running listen_events in a background task.

```mermaid
sequenceDiagram
participant App as "Your App"
participant SDK as "QMTClient"
participant Net as "aiohttp ClientSession"
participant Svc as "QMT Bridge Service"
App->>SDK : create(QMTClientConfig)
App->>SDK : get_health()
SDK->>Net : GET /health
Net-->>SDK : 200 + health payload
SDK-->>App : health dict
App->>SDK : get_assets()
SDK->>Net : GET /api/v1/assets
Net-->>SDK : 200 + assets JSON
SDK-->>App : AssetResponse
```

**Diagram sources**
- [sdk.py:69-82](file://src/qmt_bridge/sdk.py#L69-L82)
- [sdk.py:139-159](file://src/qmt_bridge/sdk.py#L139-L159)

## Detailed Component Analysis

### Environment Requirements
- Python version: The project requires Python >= 3.11.
- Minimum SDK dependencies: aiohttp and pydantic.
- Optional server dependencies are separate and not required for SDK-only usage.

Recommended approach:
- Use a virtual environment with Python 3.11+.
- Install only the SDK when you need the client; install optional server extras only if you run the service.

**Section sources**
- [pyproject.toml:12-28](file://pyproject.toml#L12-L28)

### Installation Methods
- Using uv (recommended in this repository):
  - Sync dependencies and prepare the environment as shown in the quick start.
- Using pip:
  - Install the published package qmt-data-bridge or install from source with pip.
  - For minimal SDK-only installs, ensure aiohttp and pydantic are present.

Notes:
- The README demonstrates a quick start flow including dependency sync and service startup.
- The SDK guide shows how to configure and use the client after installation.

**Section sources**
- [README.md:11-27](file://README.md#L11-L27)
- [sdk_guide.md:1-24](file://docs/guides/sdk_guide.md#L1-L24)

### Initial Configuration with QMTClientConfig
Create a configuration object with:
- host: Service hostname or IP address.
- port: Service port (default 8001).
- timeout: Per-request timeout in seconds.
- max_retries: Maximum number of retries for transient failures.
- retry_delay: Base delay between retries (linear backoff).

Example pattern:
- Define config with your target host/port and desired timeout/retry behavior.
- Instantiate QMTClient with the config.

Reference paths:
- [QMTClientConfig definition:37-59](file://src/qmt_bridge/sdk.py#L37-L59)
- [Usage example in SDK guide:11-24](file://docs/guides/sdk_guide.md#L11-L24)
- [Usage example in examples:17-24](file://examples/client_usage.py#L17-L24)

**Section sources**
- [sdk.py:37-59](file://src/qmt_bridge/sdk.py#L37-L59)
- [sdk_guide.md:11-24](file://docs/guides/sdk_guide.md#L11-L24)
- [client_usage.py:17-24](file://examples/client_usage.py#L17-L24)

### Connection Parameters and Network Considerations
- Host and Port:
  - Set host to the service address (local 127.0.0.1 for local dev, or remote VM/container IP for production).
  - Ensure the service is bound to an accessible interface and firewall rules allow traffic on the configured port.
- Timeout:
  - Configure per-request timeout to avoid hanging calls. Adjust based on expected latency and data volume.
- Retry Behavior:
  - The client automatically retries on 5xx server errors, network errors, and timeouts.
  - Uses linear backoff with retry_delay multiplied by attempt index.
  - POST to /orders disables retries to prevent duplicate submissions.
- WebSocket:
  - Event streaming uses a long-lived WebSocket connection with heartbeat.
  - Reconnection attempts include a short delay to avoid overwhelming the service.

References:
- [Base URL and WebSocket URL construction:69-82](file://src/qmt_bridge/sdk.py#L69-L82)
- [Retry logic and special handling for order POST:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [WebSocket listener and reconnection:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

**Section sources**
- [sdk.py:69-82](file://src/qmt_bridge/sdk.py#L69-L82)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

### Step-by-Step Setup Instructions

1. Prepare your environment
   - Use Python 3.11+.
   - Create and activate a virtual environment.

2. Install the SDK
   - Option A: Use uv as demonstrated in the quick start.
   - Option B: Install via pip (package name qmt-data-bridge).
   - Ensure aiohttp and pydantic are available.

3. Start or connect to the QMT Bridge service
   - For local development, start the service locally and verify it responds at the configured host/port.
   - For remote deployments, ensure network access and correct host/port values.

4. Initialize the client
   - Create QMTClientConfig with your host, port, timeout, retries, and retry_delay.
   - Instantiate QMTClient(config).

5. Validate connectivity
   - Call get_health() to confirm the service is reachable and healthy.

6. Make your first request
   - Example: get_assets() to retrieve account balances and holdings.

7. Run event streaming (optional)
   - Register callbacks for order updates and trade reports.
   - Start listen_events() in a background task.

Reference paths:
- [Quick start snippet](file://README.md:29-42)
- [SDK guide configuration](file://docs/guides/sdk_guide.md:11-24)
- [Examples of basic usage](file://examples/client_usage.py:11-51)

**Section sources**
- [README.md:29-42](file://README.md#L29-L42)
- [sdk_guide.md:11-24](file://docs/guides/sdk_guide.md#L11-L24)
- [client_usage.py:11-51](file://examples/client_usage.py#L11-L51)

### Common Configuration Patterns

- Local development
  - host = "127.0.0.1", port = 8001, moderate timeout (e.g., 60s), retries = 3.
- Remote VM or container
  - host = "<VM_or_container_IP>", port = 8001 (or custom), adjust timeout based on network latency.
- High-latency networks
  - Increase timeout and consider higher retry_delay to reduce pressure.
- Idempotency-sensitive workflows
  - Avoid relying on retries for write operations; the SDK already avoids retries for order submission POSTs.

Reference paths:
- [Configuration fields and defaults](file://src/qmt_bridge/sdk.py:37-59)
- [Environment-driven service settings (for reference)](file://src/qmt_bridge/app/core/config.py:53-155)

**Section sources**
- [sdk.py:37-59](file://src/qmt_bridge/sdk.py#L37-L59)
- [config.py:53-155](file://src/qmt_bridge/app/core/config.py#L53-L155)

## Dependency Analysis
- SDK runtime dependencies:
  - aiohttp: HTTP and WebSocket client.
  - pydantic: Data validation and serialization for models.
- Optional server dependencies are isolated and not required for SDK-only usage.

```mermaid
graph LR
App["Your Application"] --> SDK["qmt-data-bridge (SDK)"]
SDK --> AIO["aiohttp"]
SDK --> PYD["pydantic"]
```

**Diagram sources**
- [pyproject.toml:24-28](file://pyproject.toml#L24-L28)

**Section sources**
- [pyproject.toml:24-28](file://pyproject.toml#L24-L28)

## Performance Considerations
- Timeouts: Tune timeout to balance responsiveness and reliability. Large data requests may require longer timeouts.
- Retries: Automatic retries help with transient failures but can amplify load; set reasonable retry_delay.
- Concurrency: Use asyncio.gather to parallelize independent read-only requests where appropriate.
- Batch APIs: Prefer batch endpoints for multiple instruments to reduce overhead.
- WebSocket: Keep heartbeat enabled; handle reconnections gracefully.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
- Connectivity issues
  - Verify host/port reachability and firewall rules.
  - Use get_health() to quickly validate service availability.
- Timeouts
  - If requests time out, increase timeout or investigate network/service performance.
- Retries
  - Excessive retries may indicate unstable network or overloaded service; adjust retry_delay and max_retries.
- Order submission
  - The SDK does not retry order POSTs to prevent duplicates; if a failure occurs, implement idempotent handling on the application side.
- WebSocket
  - If events stop arriving, check for network interruptions and ensure listen_events is running in a background task.

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

## Conclusion
You now have the essential steps to install the QMT Gate Python SDK, configure QMTClientConfig, and establish a reliable connection to the QMT Bridge service. Use get_health to validate connectivity, tune timeouts and retries for your environment, and leverage batch and WebSocket features for efficient operations. For advanced usage, refer to the SDK guide and examples.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Quick Reference: Key Classes and Methods
- QMTClientConfig
  - Fields: host, port, timeout, max_retries, retry_delay
- QMTClient
  - Methods: get_health, get_assets, get_positions, submit_order, cancel_order, get_orders, get_trades, get_kline, get_tick, get_market_data_batch, get_sectors, get_sector_stocks, get_instrument_info, get_trading_calendar, get_financial_data, get_dividends, subscribe_whole_quote, download_history_data, buy, sell, listen_events, stop

**Section sources**
- [sdk.py:37-82](file://src/qmt_bridge/sdk.py#L37-L82)
- [sdk.py:139-476](file://src/qmt_bridge/sdk.py#L139-L476)