# Deployment and Operations

<cite>
**Referenced Files in This Document**
- [README.md](file://README.md)
- [pyproject.toml](file://pyproject.toml)
- [run.ps1](file://run.ps1)
- [scripts/README.md](file://scripts/README.md)
- [scripts/windows/build_release.ps1](file://scripts/windows/build_release.ps1)
- [scripts/windows/install_service.ps1](file://scripts/windows/install_service.ps1)
- [scripts/windows/switch_version.ps1](file://scripts/windows/switch_version.ps1)
- [scripts/windows/watchdog.ps1](file://scripts/windows/watchdog.ps1)
- [src/qmt_bridge/main.py](file://src/qmt_bridge/main.py)
- [src/qmt_bridge/app/core/config.py](file://src/qmt_bridge/app/core/config.py)
- [src/qmt_bridge/app/routers/api.py](file://src/qmt_bridge/app/routers/api.py)
- [src/qmt_bridge/app/services/qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [src/qmt_bridge/app/schemas/models.py](file://src/qmt_bridge/app/schemas/models.py)
- [docs/api/reference.md](file://docs/api/reference.md)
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
This document provides production deployment and operations guidance for the QMT Bridge service on Windows. It covers installation as a Windows service using PowerShell, configuration options, monitoring setup, build and release processes, version management, rollback procedures, operational lifecycle commands, health checking, log analysis, scaling considerations, resource requirements, performance tuning, backup and recovery, disaster recovery planning, maintenance tasks, and troubleshooting strategies.

The QMT Bridge exposes an HTTP API and WebSocket endpoints to wrap QMT/xtquant capabilities behind a stable interface. The service is configured via environment variables and supports structured JSON logging for observability.

**Section sources**
- [README.md:1-78](file://README.md#L1-L78)
- [docs/api/reference.md:1-240](file://docs/api/reference.md#L1-L240)

## Project Structure
At a high level, the project includes:
- Service entrypoint and FastAPI application
- Configuration center with validation and logging setup
- API routes with concurrency control and timeouts
- QMT adapter layer that manages connection lifecycle and data transformations
- Windows deployment scripts for building releases, installing services, switching versions, and watchdog monitoring
- Documentation and SDK usage guides

```mermaid
graph TB
A["Windows Scripts<br/>build_release / install_service / switch_version / watchdog"] --> B["FastAPI App<br/>main.py"]
B --> C["API Router<br/>api.py"]
C --> D["QMT Adapter<br/>qmt_handler.py"]
B --> E["Config Center<br/>config.py"]
D --> F["QMT/xtquant Runtime"]
A --> G["Logs & Health<br/>service.log / /health"]
```

**Diagram sources**
- [scripts/windows/build_release.ps1:1-11](file://scripts/windows/build_release.ps1#L1-L11)
- [scripts/windows/install_service.ps1:1-41](file://scripts/windows/install_service.ps1#L1-L41)
- [scripts/windows/switch_version.ps1:1-74](file://scripts/windows/switch_version.ps1#L1-L74)
- [scripts/windows/watchdog.ps1:1-42](file://scripts/windows/watchdog.ps1#L1-L42)
- [src/qmt_bridge/main.py:1-121](file://src/qmt_bridge/main.py#L1-L121)
- [src/qmt_bridge/app/routers/api.py:1-377](file://src/qmt_bridge/app/routers/api.py#L1-L377)
- [src/qmt_bridge/app/services/qmt_handler.py:1-759](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L759)
- [src/qmt_bridge/app/core/config.py:1-180](file://src/qmt_bridge/app/core/config.py#L1-L180)

**Section sources**
- [scripts/README.md:1-46](file://scripts/README.md#L1-L46)
- [README.md:57-78](file://README.md#L57-L78)

## Core Components
- Service entrypoint: Initializes FastAPI app, registers routes, sets up lifespan for QMT connection lifecycle, and exposes a health endpoint.
- Configuration: Centralized settings loaded from environment variables with defaults, validation, and JSON file logging setup.
- API router: Defines HTTP endpoints, enforces concurrency limits and timeouts, maps errors to HTTP status codes, and forwards calls to the QMT adapter.
- QMT adapter: Manages connection to QMT, handles trading and market data operations, implements reconnection logic, and pushes events to a queue consumed by WebSocket.
- Windows scripts: Build/release packaging, service installation (via scheduled task or NSSM), version switching with symlink/junction, and watchdog monitoring.

Key operational characteristics:
- Concurrency protection via semaphore to avoid overloading QMT.
- Timeouts at operation and request levels to prevent hangs.
- Structured JSON logs for machine parsing and auditing.
- Health endpoint returns connectivity status to QMT.

**Section sources**
- [src/qmt_bridge/main.py:30-103](file://src/qmt_bridge/main.py#L30-L103)
- [src/qmt_bridge/app/core/config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [src/qmt_bridge/app/routers/api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [src/qmt_bridge/app/services/qmt_handler.py:35-100](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L100)

## Architecture Overview
The runtime architecture consists of a FastAPI server exposing REST and WebSocket endpoints. Requests are throttled and timed out before being dispatched to the QMT adapter, which interacts with the underlying QMT/xtquant runtime. A watchdog script monitors process health and can restart the service if needed.

```mermaid
sequenceDiagram
participant Client as "Client"
participant FastAPI as "FastAPI App"
participant Router as "API Router"
participant Adapter as "QMT Adapter"
participant QMT as "QMT/xtquant"
participant Watchdog as "Watchdog"
Client->>FastAPI : GET /health
FastAPI-->>Client : {status, connected}
Client->>Router : POST /api/v1/orders
Router->>Router : Enforce concurrency & timeout
Router->>Adapter : submit_order(order)
Adapter->>QMT : order_stock(...)
QMT-->>Adapter : result
Adapter-->>Router : order_id
Router-->>Client : OrderResponse
Note over Watchdog,Client : Watchdog polls /health and restarts service if unhealthy
```

**Diagram sources**
- [src/qmt_bridge/main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [src/qmt_bridge/app/routers/api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [src/qmt_bridge/app/services/qmt_handler.py:102-127](file://src/qmt_bridge/app/services/qmt_handler.py#L102-L127)
- [scripts/windows/watchdog.ps1:19-41](file://scripts/windows/watchdog.ps1#L19-L41)

## Detailed Component Analysis

### Windows Service Installation and Lifecycle
- Install service: The installer creates a wrapper batch file and either uses NSSM or falls back to a Scheduled Task triggered at startup. It sets required environment variables and launches the service process with output redirected to logs.
- Start/stop/restart: Use the provided run script for interactive sessions; for production, rely on the installed service or scheduled task.
- Health check: The health endpoint reports whether the service is running and connected to QMT.

Operational commands:
- Start service: Use the installed service or scheduled task.
- Stop service: Use service manager or kill process listening on port 8001.
- Restart service: Use service manager or run script restart command.
- Health check: Call GET http://localhost:8001/health.

**Section sources**
- [scripts/windows/install_service.ps1:9-41](file://scripts/windows/install_service.ps1#L9-L41)
- [run.ps1:48-90](file://run.ps1#L48-L90)
- [src/qmt_bridge/main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

### Version Management and Rollback
- Build release: Copies source, configuration, lock file, and scripts into a versioned directory under releases, then updates current symlink/junction to point to the new version.
- Switch version: Validates target version directory, stops service if running, updates junction to target version, and restarts service. Includes a post-switch health check.
- Rollback: Re-run switch_version pointing to a previous version directory to revert.

```mermaid
flowchart TD
Start(["Start"]) --> Validate["Validate target version exists"]
Validate --> |Exists| StopSvc["Stop service if running"]
Validate --> |Missing| Error["Exit with error"]
StopSvc --> UpdateLink["Update 'current' junction to target version"]
UpdateLink --> RestartSvc{"Service was running?"}
RestartSvc --> |Yes| StartSvc["Start service"]
RestartSvc --> |No| Done["Version switched (not started)"]
StartSvc --> HealthCheck["Call /health"]
HealthCheck --> Success["Switch complete"]
```

**Diagram sources**
- [scripts/windows/switch_version.ps1:20-73](file://scripts/windows/switch_version.ps1#L20-L73)
- [scripts/windows/build_release.ps1:1-11](file://scripts/windows/build_release.ps1#L1-L11)

**Section sources**
- [scripts/windows/build_release.ps1:1-11](file://scripts/windows/build_release.ps1#L1-L11)
- [scripts/windows/switch_version.ps1:1-74](file://scripts/windows/switch_version.ps1#L1-L74)

### Monitoring and Health Checking
- Health endpoint: Returns status and QMT connectivity flag.
- Watchdog: Periodically checks MiniQMT process presence and bridge health; restarts service when unhealthy; logs alerts.
- Logs: Service writes JSON-formatted logs to a configurable directory; run script can tail logs.

```mermaid
sequenceDiagram
participant WD as "Watchdog"
participant Svc as "Bridge Service"
participant QMT as "MiniQMT/QMT"
WD->>WD : Check MiniQMT process
WD->>Svc : GET /health
alt Healthy and connected
WD-->>WD : No action
else Not connected or unreachable
WD->>Svc : Restart service
WD-->>WD : Log alert
end
```

**Diagram sources**
- [scripts/windows/watchdog.ps1:19-41](file://scripts/windows/watchdog.ps1#L19-L41)
- [src/qmt_bridge/main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

**Section sources**
- [scripts/windows/watchdog.ps1:1-42](file://scripts/windows/watchdog.ps1#L1-L42)
- [src/qmt_bridge/main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [run.ps1:108-118](file://run.ps1#L108-L118)

### Build and Release Process
- Packaging: Copies src, pyproject.toml, uv.lock, and scripts into a versioned release directory.
- Current link: Updates the current symlink/junction atomically to the new release directory for zero-downtime switches.

```mermaid
flowchart TD
A["Run build_release.ps1 <version>"] --> B["Create releases/<version>"]
B --> C["Copy src, pyproject.toml, uv.lock, scripts"]
C --> D["Remove old 'current' if exists"]
D --> E["Create 'current' -> releases/<version>"]
```

**Diagram sources**
- [scripts/windows/build_release.ps1:1-11](file://scripts/windows/build_release.ps1#L1-L11)

**Section sources**
- [scripts/windows/build_release.ps1:1-11](file://scripts/windows/build_release.ps1#L1-L11)

### Operational Procedures
- Start service: Use installed service or scheduled task; alternatively use run.ps1 start for interactive sessions.
- Stop service: Use service manager or run.ps1 stop to terminate process on port 8001.
- Restart service: Use service manager or run.ps1 restart.
- Health check: Call GET /health; verify status ok and connected true.
- Logs: Tail service.log using run.ps1 logs; ensure LOG_TO_FILE is enabled.

**Section sources**
- [run.ps1:48-90](file://run.ps1#L48-L90)
- [src/qmt_bridge/main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [run.ps1:108-118](file://run.ps1#L108-L118)

### Scaling Considerations and Resource Requirements
- Concurrency limit: MAX_CONCURRENT_REQUESTS controls maximum simultaneous requests to protect QMT and VM resources.
- Timeouts: Tune QMT_CONNECT_TIMEOUT, QMT_OPERATION_TIMEOUT, and API_REQUEST_TIMEOUT to balance responsiveness and stability.
- Retries: Adjust MAX_RETRY_ATTEMPTS and RETRY_DELAY for resilience without overload.
- Logging: Enable LOG_TO_FILE and set LOG_LEVEL appropriately for production; consider rotating logs externally.
- Network: Default HOST binds to loopback; expose only within trusted networks or configure reverse proxy with access controls.

**Section sources**
- [src/qmt_bridge/app/core/config.py:107-157](file://src/qmt_bridge/app/core/config.py#L107-L157)
- [src/qmt_bridge/app/routers/api.py:31-52](file://src/qmt_bridge/app/routers/api.py#L31-L52)

### Backup and Recovery
- Data scope: Primary state resides in QMT/MiniQMT user data directories and local caches downloaded by xtdata.
- Backup strategy: Regularly snapshot the MiniQMT user data path and any local data directories used by xtdata.
- Recovery: Restore user data and caches to the same paths; ensure ACCOUNT_ID and MINI_QMT_PATH match restored environment; restart service to reconnect.

[No sources needed since this section provides general guidance]

### Disaster Recovery Planning
- Failover: If QMT/MiniQMT becomes unavailable, watchdog will detect unhealthiness and attempt restart; ensure external monitoring triggers alerts.
- RTO/RPO: Define acceptable recovery time and data loss windows based on business needs; schedule backups accordingly.
- Validation: Post-recovery, validate connectivity via /health and perform sample queries to confirm data integrity.

[No sources needed since this section provides general guidance]

### Maintenance Tasks
- Rotate logs: Configure external log rotation for service.log to manage disk usage.
- Update dependencies: Rebuild releases with updated dependencies; switch versions using switch_version script.
- Monitor health: Ensure watchdog runs continuously; integrate with central monitoring/alerting systems.
- Security review: Keep TRADING_ENABLED off unless explicitly required; restrict network exposure.

**Section sources**
- [src/qmt_bridge/app/core/config.py:119-133](file://src/qmt_bridge/app/core/config.py#L119-L133)
- [scripts/windows/watchdog.ps1:1-42](file://scripts/windows/watchdog.ps1#L1-L42)

## Dependency Analysis
The service depends on:
- FastAPI and Uvicorn for HTTP serving
- xtquant/xtdata for QMT integration
- Environment-driven configuration and optional python-dotenv
- Windows scripts for deployment and monitoring

```mermaid
graph LR
Main["main.py"] --> Config["config.py"]
Main --> Router["routers/api.py"]
Router --> Handler["services/qmt_handler.py"]
Handler --> XTQ["xtquant/xtdata"]
Scripts["Windows Scripts"] --> Main
Scripts --> Config
```

**Diagram sources**
- [src/qmt_bridge/main.py:21-25](file://src/qmt_bridge/main.py#L21-L25)
- [src/qmt_bridge/app/routers/api.py:22-27](file://src/qmt_bridge/app/routers/api.py#L22-L27)
- [src/qmt_bridge/app/services/qmt_handler.py:20-25](file://src/qmt_bridge/app/services/qmt_handler.py#L20-L25)
- [scripts/windows/build_release.ps1:1-11](file://scripts/windows/build_release.ps1#L1-L11)

**Section sources**
- [pyproject.toml:24-52](file://pyproject.toml#L24-L52)
- [src/qmt_bridge/app/core/config.py:21-36](file://src/qmt_bridge/app/core/config.py#L21-L36)

## Performance Considerations
- Concurrency control: The router enforces a tight semaphore window; exceeding capacity returns 429 to encourage client-side retry/backoff.
- Timeouts: Operation-level and request-level timeouts prevent long-running calls from blocking resources.
- Throttling clients: Clients should implement exponential backoff and respect 429 responses.
- Data downloads: Minute-level K-line data may trigger downloads; pre-warm caches using download endpoints during off-peak hours.

**Section sources**
- [src/qmt_bridge/app/routers/api.py:31-52](file://src/qmt_bridge/app/routers/api.py#L31-L52)
- [src/qmt_bridge/app/routers/api.py:55-101](file://src/qmt_bridge/app/routers/api.py#L55-L101)
- [src/qmt_bridge/app/services/qmt_handler.py:168-250](file://src/qmt_bridge/app/services/qmt_handler.py#L168-L250)

## Troubleshooting Guide
Common issues and resolutions:
- Service not reachable: Verify process is listening on port 8001; use run.ps1 status and health commands.
- Trading disabled: Ensure TRADING_ENABLED is set to True for order endpoints; otherwise expect 403.
- QMT connection failures: Check MINI_QMT_PATH and ACCOUNT_ID; monitor /health connected flag; watchdog will attempt restarts.
- Too many requests: Observe 429 responses; reduce concurrency or increase MAX_CONCURRENT_REQUESTS cautiously.
- Timeouts: Increase QMT_OPERATION_TIMEOUT or API_REQUEST_TIMEOUT if legitimate operations exceed defaults.
- Logs: Inspect service.log for JSON entries; search for ERROR/WARNING levels and trace IDs from response headers.

**Section sources**
- [run.ps1:48-90](file://run.ps1#L48-L90)
- [src/qmt_bridge/app/routers/api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [src/qmt_bridge/app/core/config.py:107-157](file://src/qmt_bridge/app/core/config.py#L107-L157)
- [src/qmt_bridge/main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

## Conclusion
The QMT Bridge provides a robust, observable HTTP/WS interface to QMT capabilities with built-in protections against overload and timeouts. Production deployments should leverage the provided Windows scripts for building releases, installing services, switching versions, and continuous monitoring. Proper configuration of environment variables ensures secure and reliable operation. Adopt structured logging and centralized monitoring to maintain high availability and rapid incident response.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Configuration Reference
Environment variables controlling service behavior:
- ACCOUNT_ID: Required account identifier
- MINI_QMT_PATH: Path to MiniQMT user data
- TRADING_ENABLED: Toggle trading operations
- PORT: Service listen port
- HOST: Bind address (default loopback)
- LOG_LEVEL: Logging verbosity
- LOG_DIR: Directory for JSON logs
- LOG_TO_FILE: Enable file logging
- QMT_CONNECT_TIMEOUT: Connection timeout on startup
- QMT_OPERATION_TIMEOUT: Timeout per QMT operation
- API_REQUEST_TIMEOUT: Overall API request timeout
- MAX_RETRY_ATTEMPTS: Retry count for transient errors
- RETRY_DELAY: Delay between retries
- MAX_CONCURRENT_REQUESTS: Concurrency cap
- HEALTH_CHECK_INTERVAL: Interval for internal health checks

**Section sources**
- [src/qmt_bridge/app/core/config.py:64-157](file://src/qmt_bridge/app/core/config.py#L64-L157)

### API Endpoints Summary
- Health: GET /health
- Orders: POST /api/v1/orders, DELETE /api/v1/orders/{order_id}, GET /api/v1/orders
- Assets: GET /api/v1/assets
- Positions: GET /api/v1/positions
- Market data: GET /api/v1/market_data, GET /api/v1/tick, POST /api/v1/market_data/batch
- Calendar: GET /api/v1/trading_calendar
- Instruments: GET /api/v1/instrument
- Sectors: GET /api/v1/sectors, GET /api/v1/sector_stocks
- Extended: GET /api/v1/financial, GET /api/v1/dividends
- Subscription: POST /api/v1/subscribe/whole_quote
- WebSocket: ws://host:port/api/v1/ws/events

**Section sources**
- [docs/api/reference.md:14-223](file://docs/api/reference.md#L14-L223)
- [src/qmt_bridge/app/routers/api.py:105-377](file://src/qmt_bridge/app/routers/api.py#L105-L377)