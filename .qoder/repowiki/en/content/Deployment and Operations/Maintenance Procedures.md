# Maintenance Procedures

<cite>
**Referenced Files in This Document**
- [README.md](file://README.md)
- [main.py](file://src/qmt_bridge/main.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [run.ps1](file://run.ps1)
- [install_service.ps1](file://scripts/windows/install_service.ps1)
- [watchdog.ps1](file://scripts/windows/watchdog.ps1)
- [build_release.ps1](file://scripts/windows/build_release.ps1)
- [switch_version.ps1](file://scripts/windows/switch_version.ps1)
- [vm_headless_validate.py](file://scripts/windows/vm_headless_validate.py)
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
This document provides routine maintenance procedures for the QMT Gate services. It covers service lifecycle management (start, stop, restart, status), configuration and environment updates, parameter tuning, backup and recovery for configurations and logs, cache and disk space management, scheduled maintenance windows, update and rollback procedures, post-maintenance validation, and emergency recovery steps. The guidance is derived from the repository’s scripts, service entry points, configuration center, and health endpoints.

## Project Structure
The QMT Bridge exposes a FastAPI HTTP/WebSocket server that wraps QMT/xtquant capabilities. Lifecycle control, configuration, and operational scripts are implemented across Python modules and PowerShell utilities.

```mermaid
graph TB
A["Operator / Admin"] --> B["PowerShell run.ps1"]
B --> C["FastAPI app (main.py)"]
C --> D["Config (config.py)"]
C --> E["Routers (api.py)"]
E --> F["QMT Service (qmt_handler.py)"]
F --> G["xtquant/QMT"]
H["Watchdog (watchdog.ps1)"] --> I["Windows Task Scheduler"]
H --> C
J["Versioning (build_release.ps1, switch_version.ps1)"] --> K["C:\\QMT-bridge\\current"]
L["Validation (vm_headless_validate.py)"] --> C
```

**Diagram sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [qmt_handler.py:35-100](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L100)
- [run.ps1:24-90](file://run.ps1#L24-L90)
- [watchdog.ps1:1-42](file://scripts/windows/watchdog.ps1#L1-L42)
- [build_release.ps1:1-11](file://scripts/windows/build_release.ps1#L1-L11)
- [switch_version.ps1:1-74](file://scripts/windows/switch_version.ps1#L1-L74)
- [vm_headless_validate.py:1-97](file://scripts/windows/vm_headless_validate.py#L1-L97)

**Section sources**
- [README.md:1-78](file://README.md#L1-L78)
- [main.py:1-121](file://src/qmt_bridge/main.py#L1-L121)
- [config.py:1-180](file://src/qmt_bridge/app/core/config.py#L1-L180)
- [run.ps1:1-145](file://run.ps1#L1-L145)

## Core Components
- Service entrypoint and lifespan: initializes QMT connection with timeout protection and graceful shutdown.
- Configuration center: loads .env, validates parameters, sets logging to file, and prints masked startup diagnostics.
- API layer: enforces concurrency limits, timeouts, and maps errors to HTTP status codes; exposes health endpoint.
- QMT adapter: manages connection lifecycle, order/trade queries, market data retrieval, callbacks, and auto-reconnect.
- Operational scripts: start/stop/restart/health/status via PowerShell; Windows service installation via scheduled task; watchdog monitoring; versioned releases and switching.

**Section sources**
- [main.py:30-103](file://src/qmt_bridge/main.py#L30-L103)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [qmt_handler.py:35-100](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L100)
- [run.ps1:24-138](file://run.ps1#L24-L138)
- [watchdog.ps1:1-42](file://scripts/windows/watchdog.ps1#L1-L42)

## Architecture Overview
The service follows a layered architecture:
- Entry and lifecycle: FastAPI lifespan starts/stops QMT connection safely.
- Routing and policy: API router applies concurrency and timeout policies, then delegates to service.
- Business logic: QMT handler encapsulates xtquant calls, event queues, and reconnect logic.
- Operations: PowerShell scripts manage process lifecycle, health checks, and version rollouts.

```mermaid
sequenceDiagram
participant Ops as "Operator"
participant PS as "run.ps1"
participant App as "FastAPI main.py"
participant Router as "api.py"
participant Svc as "qmt_handler.py"
participant QMT as "xtquant/QMT"
Ops->>PS : start
PS->>App : uv run qmt-bridge
App->>Svc : start() on lifespan
Svc->>QMT : connect()
QMT-->>Svc : connected or error
App-->>Ops : listening on configured host/port
Ops->>PS : health
PS->>App : GET /health
App->>Svc : read connected flag
Svc-->>App : connected
App-->>PS : {status, connected}
```

**Diagram sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [qmt_handler.py:76-100](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L100)
- [run.ps1:49-90](file://run.ps1#L49-L90)

## Detailed Component Analysis

### Service Lifecycle Management
- Start: Use the provided PowerShell script to launch the service. The FastAPI lifespan will initialize and connect to QMT with a configurable timeout. If connection fails, background reconnection is started by the QMT service.
- Stop: The script terminates processes bound to the service port.
- Restart: The script stops then starts the service with a short delay.
- Status: The script reports whether a process is listening on the configured port and shows environment presence checks.
- Health check: The service exposes a minimal health endpoint returning status and QMT connectivity.

Operational commands:
- Start: use the start command from the PowerShell launcher.
- Stop: use the stop command from the PowerShell launcher.
- Restart: use the restart command from the PowerShell launcher.
- Health: use the health command from the PowerShell launcher or call the HTTP health endpoint directly.

```mermaid
flowchart TD
Start(["Start Command"]) --> Launch["Launch FastAPI app"]
Launch --> Lifespan["Initialize lifespan"]
Lifespan --> Connect["Connect to QMT with timeout"]
Connect --> |Success| Ready["Service ready"]
Connect --> |Timeout/Fail| Reconnect["Background reconnect loop"]
Ready --> Health["Health endpoint returns connected=true"]
Reconnect --> Health
```

**Diagram sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [qmt_handler.py:617-698](file://src/qmt_bridge/app/services/qmt_handler.py#L617-L698)

**Section sources**
- [run.ps1:49-90](file://run.ps1#L49-L90)
- [run.ps1:120-138](file://run.ps1#L120-L138)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [qmt_handler.py:617-698](file://src/qmt_bridge/app/services/qmt_handler.py#L617-L698)

### Configuration Management and Environment Updates
- Configuration source: centralized settings module loads environment variables and an optional .env file, validates critical values, configures JSON file logging, and prints masked startup diagnostics.
- Key environment variables include account identity, QMT paths, trading safety switch, host/port, timeouts, retry behavior, log level, log directory, and concurrency limits.
- To update configuration:
  - Edit the .env file at the project root or set environment variables before starting the service.
  - Ensure required variables are present; otherwise, startup will fail fast with clear errors.
  - After changes, restart the service to apply new settings.

Parameter tuning guidelines:
- Increase QMT operation and API request timeouts if underlying operations are slow.
- Adjust MAX_CONCURRENT_REQUESTS to protect the VM and QMT terminal under load.
- Tune RETRY_DELAY and MAX_RETRY_ATTEMPTS for transient failures.
- Set LOG_LEVEL and LOG_TO_FILE appropriately; ensure LOG_DIR has sufficient disk space.

**Section sources**
- [config.py:21-36](file://src/qmt_bridge/app/core/config.py#L21-L36)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [run.ps1:92-106](file://run.ps1#L92-L106)

### Backup and Recovery
- Configuration backup:
  - Back up the .env file used by the service to preserve credentials and runtime settings.
  - Keep copies of pyproject.toml and uv.lock to reproduce environments.
- Logs backup:
  - When LOG_TO_FILE is enabled, the service writes JSON-formatted logs to the configured log directory. Rotate and archive these files regularly based on retention policy.
- Persistent data:
  - QMT stores user data and history in the configured Mini QMT path. Back up this directory according to your organization’s data protection policy.
- Recovery procedure:
  - Restore .env and any modified configuration files.
  - Restore logs if needed for audit or troubleshooting.
  - Restore Mini QMT data if corruption or loss occurs; verify connectivity afterward using the health endpoint.

Note: The repository ignores sensitive directories such as userdata and trading logs in version control; ensure backups are stored securely outside version control.

**Section sources**
- [config.py:119-133](file://src/qmt_bridge/app/core/config.py#L119-L133)
- [README.md:73-78](file://README.md#L73-L78)
- [.gitignore:159-185](file://.gitignore#L159-L185)

### Database Maintenance Tasks
- There is no embedded database in this service. Data persistence is handled by QMT/xtquant through the configured Mini QMT path. Maintain that storage area per vendor guidance and organizational policies.

[No sources needed since this section provides general guidance]

### Cache Cleanup Procedures
- Market data caching:
  - Historical data downloads are triggered by market data requests and batch download endpoints. Over time, cached data can grow.
  - Periodically review the Mini QMT data directories and remove stale or unnecessary historical datasets to free disk space.
- Log rotation:
  - Implement log rotation for the JSON service logs to prevent unbounded growth.

[No sources needed since this section provides general guidance]

### Disk Space Management
- Monitor disk usage for:
  - Log directory configured by LOG_DIR.
  - Mini QMT data directories referenced by MINI_QMT_PATH.
- Establish thresholds and alerts to trigger cleanup or expansion before capacity issues arise.

[No sources needed since this section provides general guidance]

### Scheduled Maintenance Windows
- Plan updates during low-traffic periods or closed markets when possible.
- Use the versioning workflow to prepare a release, switch to it, and validate before opening traffic.
- Leverage the watchdog to automatically recover from unexpected failures during maintenance.

[No sources needed since this section provides general guidance]

### Update Procedures and Rollback
- Build a release package:
  - Use the build script to copy source, configuration, lockfile, and scripts into a versioned directory under the releases folder.
- Switch versions:
  - Use the version switch script to point the current symlink/junction to the target version and restart the service. It also performs a basic health check after restart.
- Rollback:
  - Re-run the version switch script pointing to a previous known-good version directory. The script handles stopping the service, updating the junction, and restarting.

```mermaid
sequenceDiagram
participant Dev as "Developer"
participant Build as "build_release.ps1"
participant Switch as "switch_version.ps1"
participant App as "FastAPI main.py"
participant Health as "Health Endpoint"
Dev->>Build : Create release vX.Y.Z
Build-->>Dev : Release directory created
Dev->>Switch : Switch to vX.Y.Z
Switch->>App : Stop service (if running)
Switch->>Switch : Update current -> vX.Y.Z
Switch->>App : Start service
Switch->>Health : GET /health
Health-->>Switch : {status, connected}
Switch-->>Dev : Version switched and validated
```

**Diagram sources**
- [build_release.ps1:1-11](file://scripts/windows/build_release.ps1#L1-L11)
- [switch_version.ps1:20-74](file://scripts/windows/switch_version.ps1#L20-L74)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

**Section sources**
- [build_release.ps1:1-11](file://scripts/windows/build_release.ps1#L1-L11)
- [switch_version.ps1:1-74](file://scripts/windows/switch_version.ps1#L1-L74)

### Post-Maintenance Validation
- Run the headless validation script to confirm service availability and basic API functionality after updates or configuration changes.
- Verify health endpoint returns connected=true and expected status.
- Optionally exercise key endpoints (e.g., assets, positions, market data) to validate end-to-end behavior.

**Section sources**
- [vm_headless_validate.py:1-97](file://scripts/windows/vm_headless_validate.py#L1-L97)
- [run.ps1:80-90](file://run.ps1#L80-L90)

### Emergency Procedures for Service Recovery and Data Restoration
- Watchdog automation:
  - The watchdog monitors MiniQMT process presence and bridge health. On failure, it attempts to restart the service and logs alerts.
- Manual recovery steps:
  - Check service status and health endpoint.
  - Review logs for errors and connectivity issues.
  - Restart the service if necessary.
  - If MiniQMT is down, ensure it is running and logged in; the watchdog will alert but may not auto-start GUI-dependent components.
- Data restoration:
  - Restore Mini QMT data from backups if corrupted.
  - Restore .env and configuration files if altered incorrectly.
  - Validate with health and validation scripts.

```mermaid
sequenceDiagram
participant WD as "Watchdog"
participant OS as "Windows Task Scheduler"
participant App as "FastAPI main.py"
participant Health as "Health Endpoint"
WD->>WD : Check MiniQMT process
WD->>App : GET /health
alt Unhealthy
WD->>OS : Restart service
OS->>App : Start
App->>Health : GET /health
Health-->>App : {status, connected}
else Healthy
WD->>WD : No action
end
```

**Diagram sources**
- [watchdog.ps1:1-42](file://scripts/windows/watchdog.ps1#L1-L42)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

**Section sources**
- [watchdog.ps1:1-42](file://scripts/windows/watchdog.ps1#L1-L42)
- [install_service.ps1:32-40](file://scripts/windows/install_service.ps1#L32-L40)

## Dependency Analysis
- Runtime dependencies:
  - FastAPI and Uvicorn for HTTP serving.
  - Websockets for event streaming.
  - pandas/numpy for data handling.
  - python-dotenv for loading .env.
  - Optional logging libraries.
- External integration:
  - xtquant/QMT via the configured Mini QMT path.
- Operational dependencies:
  - PowerShell scripts for lifecycle and versioning.
  - Windows Task Scheduler for startup automation.

```mermaid
graph LR
Py["Python App"] --> FA["FastAPI/Uvicorn"]
Py --> WS["WebSockets"]
Py --> PD["pandas/numpy"]
Py --> DOT["python-dotenv"]
Py --> XT["xtquant/QMT"]
Ops["PowerShell Scripts"] --> Py
Ops --> Sched["Task Scheduler"]
```

**Diagram sources**
- [pyproject.toml:24-45](file://pyproject.toml#L24-L45)
- [config.py:21-36](file://src/qmt_bridge/app/core/config.py#L21-L36)
- [install_service.ps1:32-40](file://scripts/windows/install_service.ps1#L32-L40)

**Section sources**
- [pyproject.toml:24-45](file://pyproject.toml#L24-L45)
- [config.py:21-36](file://src/qmt_bridge/app/core/config.py#L21-L36)

## Performance Considerations
- Concurrency control:
  - The API layer uses a semaphore to limit concurrent requests to protect the VM and QMT terminal. Tune MAX_CONCURRENT_REQUESTS based on observed load.
- Timeouts:
  - Configure QMT operation and API request timeouts to balance responsiveness and reliability.
- Logging overhead:
  - JSON file logging is efficient for machine parsing; ensure adequate disk space and rotate logs.
- Data downloads:
  - Historical data downloads can be heavy; schedule during off-peak hours and monitor disk usage.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and remediation:
- Service not reachable:
  - Use the status command to check if a process is listening on the configured port.
  - Use the health command to verify the HTTP health endpoint.
- QMT not connected:
  - The health endpoint will show connected=false. Check logs for connection errors and allow background reconnection to proceed.
- Too many concurrent requests:
  - The API returns a specific status code when concurrency limits are exceeded. Reduce load or increase MAX_CONCURRENT_REQUESTS.
- Operation timeouts:
  - Increase QMT_OPERATION_TIMEOUT or API_REQUEST_TIMEOUT if underlying operations are slow.
- Missing .env or required variables:
  - Startup will fail with clear errors indicating missing required variables. Add them to .env or environment.

**Section sources**
- [run.ps1:80-90](file://run.ps1#L80-L90)
- [run.ps1:120-138](file://run.ps1#L120-L138)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [config.py:92-97](file://src/qmt_bridge/app/core/config.py#L92-L97)

## Conclusion
The QMT Gate services provide a robust, configurable bridge to QMT with built-in health checks, concurrency controls, timeouts, and automated recovery via a watchdog. Routine maintenance should focus on lifecycle management, configuration updates, log and data backups, disk space monitoring, and controlled version rollouts with validation. Emergency procedures leverage both automated watchdog actions and manual recovery steps to restore service and data integrity.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Appendix A: Quick Reference Commands
- Start service: use the start command from the PowerShell launcher.
- Stop service: use the stop command from the PowerShell launcher.
- Restart service: use the restart command from the PowerShell launcher.
- Health check: use the health command from the PowerShell launcher or call the HTTP health endpoint.
- View logs: use the logs command from the PowerShell launcher to tail the service log file.
- Install service: use the Windows install script to register a scheduled task for startup.

**Section sources**
- [run.ps1:24-138](file://run.ps1#L24-L138)
- [install_service.ps1:32-40](file://scripts/windows/install_service.ps1#L32-L40)

### Appendix B: Configuration Variables Summary
- Required: ACCOUNT_ID, MINI_QMT_PATH.
- Networking: HOST, PORT.
- Safety: TRADING_ENABLED.
- Timeouts: QMT_CONNECT_TIMEOUT, QMT_OPERATION_TIMEOUT, API_REQUEST_TIMEOUT.
- Reliability: MAX_RETRY_ATTEMPTS, RETRY_DELAY.
- Observability: LOG_LEVEL, LOG_DIR, LOG_TO_FILE.
- Capacity: MAX_CONCURRENT_REQUESTS.

**Section sources**
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)