# Service Installation and Configuration

<cite>
**Referenced Files in This Document**
- [install_service.ps1](file://scripts/windows/install_service.ps1)
- [watchdog.ps1](file://scripts/windows/watchdog.ps1)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [main.py](file://src/qmt_bridge/main.py)
- [run.ps1](file://run.ps1)
- [README.md](file://README.md)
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
This document explains how to install QMT Gate as a Windows service, with a focus on the PowerShell installation script behavior, environment configuration, permissions, startup procedures, verification steps, and common issues. It covers both automated installation via scripts and manual installation procedures. The service exposes an HTTP API that bridges Python calls to the local QMT trading terminal through xtquant.

## Project Structure
The project provides:
- A FastAPI-based server entry point that starts uvicorn and initializes the QMT bridge.
- A centralized configuration module that reads environment variables and validates settings at import time.
- Windows automation scripts for installing and managing the service or scheduled task.
- A watchdog script to monitor health and restart if needed.

```mermaid
graph TB
subgraph "Windows Scripts"
IS["install_service.ps1"]
WD["watchdog.ps1"]
RUN["run.ps1"]
end
subgraph "Application"
MAIN["main.py (FastAPI app)"]
CFG["config.py (Settings)"]
end
IS --> MAIN
WD --> MAIN
RUN --> MAIN
MAIN --> CFG
```

**Diagram sources**
- [install_service.ps1:1-41](file://scripts/windows/install_service.ps1#L1-L41)
- [watchdog.ps1:1-42](file://scripts/windows/watchdog.ps1#L1-L42)
- [run.ps1:1-145](file://run.ps1#L1-L145)
- [main.py:1-121](file://src/qmt_bridge/main.py#L1-L121)
- [config.py:1-180](file://src/qmt_bridge/app/core/config.py#L1-L180)

**Section sources**
- [README.md:1-78](file://README.md#L1-L78)
- [pyproject.toml:1-69](file://pyproject.toml#L1-L69)

## Core Components
- Service entrypoint: Starts uvicorn and initializes QMT connection with timeouts.
- Settings: Reads environment variables, applies defaults, validates values, and configures logging.
- Windows automation: Creates a wrapper batch file and either registers a Windows Task Scheduler task or attempts NSSM-based service registration.
- Watchdog: Checks MiniQMT process and bridge health; can restart the service when unhealthy.

Key responsibilities:
- Environment-driven configuration ensures consistent deployment across machines.
- Health endpoint supports automated checks and monitoring.
- Scheduled task or service ensures automatic start on boot.

**Section sources**
- [main.py:30-64](file://src/qmt_bridge/main.py#L30-L64)
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [install_service.ps1:1-41](file://scripts/windows/install_service.ps1#L1-L41)
- [watchdog.ps1:1-42](file://scripts/windows/watchdog.ps1#L1-L42)

## Architecture Overview
The service runs on Windows and listens on a configurable port. Clients connect via HTTP to perform QMT operations. On startup, the application connects to the local QMT terminal using configured timeouts. A watchdog monitors health and can restart the service.

```mermaid
sequenceDiagram
participant OS as "Windows"
participant SCH as "Task Scheduler / Service"
participant BAT as "start_service.bat"
participant APP as "main.py (uvicorn)"
participant CFG as "config.py"
participant QMT as "MiniQMT/xtquant"
OS->>SCH : "Start on boot"
SCH->>BAT : "Execute wrapper"
BAT->>APP : "Set env vars and run main.py"
APP->>CFG : "Import settings (read env, validate)"
APP->>QMT : "Connect with timeout"
APP-->>OS : "Listen on HOST : PORT"
```

**Diagram sources**
- [install_service.ps1:10-21](file://scripts/windows/install_service.ps1#L10-L21)
- [main.py:30-64](file://src/qmt_bridge/main.py#L30-L64)
- [config.py:76-125](file://src/qmt_bridge/app/core/config.py#L76-L125)

## Detailed Component Analysis

### PowerShell Installation Script Behavior
- Wrapper creation: Generates a batch file under a fixed directory path that sets required environment variables and launches the service entrypoint.
- Scheduling strategy: If NSSM is not used, the script creates a Windows Task Scheduler task that runs the wrapper at system startup.
- Hardcoded paths and user context: The script references specific directories and a user account; these should be customized for your environment.

Important notes:
- The script comments indicate NSSM is recommended for production due to better service lifecycle handling for Python processes.
- Without NSSM, the fallback uses Task Scheduler to ensure startup on boot.

**Section sources**
- [install_service.ps1:1-41](file://scripts/windows/install_service.ps1#L1-L41)

### Service Configuration Options
Environment variables are loaded from the process environment or a .env file. The configuration module enforces defaults and validation.

- ACCOUNT_ID: Required. Identifies the QMT trading account. Missing value raises a startup error.
- MINI_QMT_PATH: Path to MiniQMT user data directory. Defaults to a typical location if not set.
- TRADING_ENABLED: Boolean flag controlling whether trading endpoints are allowed. Default is disabled for safety.
- PORT: Listening port for the HTTP API. Default is 8001.
- HOST: Bind address. Default is loopback (127.0.0.1). Expose only on trusted networks.
- XTQUANT_PATH: Optional. Adds the specified directory to sys.path so xtquant can be imported.
- Logging: LOG_LEVEL, LOG_DIR, LOG_TO_FILE control log verbosity and output.
- Timeouts and retries: QMT_CONNECT_TIMEOUT, QMT_OPERATION_TIMEOUT, API_REQUEST_TIMEOUT, MAX_RETRY_ATTEMPTS, RETRY_DELAY.
- Concurrency and health: MAX_CONCURRENT_REQUESTS, HEALTH_CHECK_INTERVAL.

Validation highlights:
- Positive integer constraints for timeouts and retry parameters.
- Minimum thresholds for concurrency and retry delay.

Startup behavior:
- On import, settings are read and validated.
- Logs are initialized and may write JSON-formatted entries to a file if enabled.

**Section sources**
- [config.py:21-36](file://src/qmt_bridge/app/core/config.py#L21-L36)
- [config.py:76-125](file://src/qmt_bridge/app/core/config.py#L76-L125)
- [config.py:142-175](file://src/qmt_bridge/app/core/config.py#L142-L175)

### Service Startup Procedures
- Automated via script:
  - The installer generates a wrapper batch file that sets environment variables and runs the service entrypoint.
  - Registers a Task Scheduler task to run the wrapper at startup.
  - Optionally starts the task immediately after registration.
- Manual via console:
  - Use the provided PowerShell helper to start, stop, restart, check health, view logs, and inspect status.
  - The helper invokes the application entrypoint registered in the project manifest.

Verification:
- Health endpoint returns status and connection state.
- Status command shows process and port usage.

**Section sources**
- [install_service.ps1:10-41](file://scripts/windows/install_service.ps1#L10-L41)
- [run.ps1:48-98](file://run.ps1#L48-L98)
- [run.ps1:108-138](file://run.ps1#L108-L138)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [pyproject.toml:51-52](file://pyproject.toml#L51-L52)

### Watchdog and Monitoring
- Monitors MiniQMT process presence and bridge health endpoint.
- Logs warnings/errors and can restart the service if unhealthy.
- Uses a fixed service name reference; ensure this matches your installed service/task name.

**Section sources**
- [watchdog.ps1:1-42](file://scripts/windows/watchdog.ps1#L1-L42)

## Dependency Analysis
- Application depends on FastAPI and uvicorn for HTTP serving.
- Configuration depends on python-dotenv to load .env files if present.
- Windows scripts depend on built-in PowerShell cmdlets for scheduling tasks.
- Entry point is exposed via project scripts for convenient invocation.

```mermaid
graph LR
IS["install_service.ps1"] --> BAT["start_service.bat"]
BAT --> MAIN["main.py"]
MAIN --> CFG["config.py"]
MAIN --> UVI["uvicorn (server)"]
CFG --> DOTENV["python-dotenv"]
```

**Diagram sources**
- [install_service.ps1:10-21](file://scripts/windows/install_service.ps1#L10-L21)
- [main.py:114-116](file://src/qmt_bridge/main.py#L114-L116)
- [config.py:21-30](file://src/qmt_bridge/app/core/config.py#L21-L30)
- [pyproject.toml:31-45](file://pyproject.toml#L31-L45)
- [pyproject.toml:51-52](file://pyproject.toml#L51-L52)

**Section sources**
- [pyproject.toml:31-52](file://pyproject.toml#L31-L52)

## Performance Considerations
- Tune timeouts to match network and QMT responsiveness: QMT_CONNECT_TIMEOUT, QMT_OPERATION_TIMEOUT, API_REQUEST_TIMEOUT.
- Adjust MAX_CONCURRENT_REQUESTS based on expected load and system resources.
- Enable structured logging (LOG_TO_FILE) for observability and performance analysis.
- Ensure the service binds to the correct HOST and PORT to avoid conflicts.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:

- Missing ACCOUNT_ID:
  - Symptom: Startup fails with a configuration error indicating ACCOUNT_ID is required.
  - Resolution: Set ACCOUNT_ID in environment variables or .env file before starting the service.

- Wrong MINI_QMT_PATH:
  - Symptom: QMT connection failures or missing user data.
  - Resolution: Ensure MINI_QMT_PATH points to the correct MiniQMT userdata directory.

- Trading not enabled:
  - Symptom: Trading endpoints are rejected even when connected.
  - Resolution: Set TRADING_ENABLED=True only when necessary; verify in logs.

- Port conflict:
  - Symptom: Service cannot bind to PORT.
  - Resolution: Change PORT or stop other services using the same port.

- Service does not start automatically:
  - Symptom: No process running after reboot.
  - Resolution: Verify Task Scheduler task exists and runs at startup; confirm wrapper path and user context are correct.

- Health endpoint unreachable:
  - Symptom: Health check fails.
  - Resolution: Check logs, ensure HOST and PORT are correct, and confirm MiniQMT is running.

- Watchdog not restarting service:
  - Symptom: Unhealthy service remains down.
  - Resolution: Confirm the service name referenced by the watchdog matches your installed service or task name; review watchdog logs.

**Section sources**
- [config.py:92-105](file://src/qmt_bridge/app/core/config.py#L92-L105)
- [config.py:142-175](file://src/qmt_bridge/app/core/config.py#L142-L175)
- [install_service.ps1:10-41](file://scripts/windows/install_service.ps1#L10-L41)
- [watchdog.ps1:19-41](file://scripts/windows/watchdog.ps1#L19-L41)
- [run.ps1:80-98](file://run.ps1#L80-L98)

## Conclusion
QMT Gate can be installed as a Windows service or scheduled task using the provided PowerShell scripts. The configuration is driven by environment variables, with robust defaults and validation. For production deployments, consider using NSSM for more reliable service lifecycle management. Always verify installation via the health endpoint and maintain logs for troubleshooting.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Step-by-step Installation Instructions

Automated installation via scripts:
1. Prepare environment:
   - Ensure Python and uv are available.
   - Place the project under a known directory and adjust paths in the installer if needed.
2. Run the installer:
   - Execute the PowerShell installer to create the wrapper and register the startup task.
3. Verify:
   - Check the health endpoint and logs to confirm successful startup.

Manual installation:
1. Create a wrapper batch file:
   - Define PYTHONPATH, MINI_QMT_PATH, ACCOUNT_ID, TRADING_ENABLED, PORT, and working directory.
   - Launch the service entrypoint and redirect logs.
2. Register a startup task:
   - Use Task Scheduler to run the wrapper at system startup under the appropriate user context.
3. Start and verify:
   - Use the PowerShell helper to start, check health, and view logs.

**Section sources**
- [install_service.ps1:10-41](file://scripts/windows/install_service.ps1#L10-L41)
- [run.ps1:48-98](file://run.ps1#L48-L98)
- [run.ps1:108-138](file://run.ps1#L108-L138)
- [main.py:106-116](file://src/qmt_bridge/main.py#L106-L116)

### Environment Variable Setup
- Set ACCOUNT_ID and MINI_QMT_PATH explicitly.
- Optionally set XTQUANT_PATH to include xtquant in sys.path.
- Configure TRADING_ENABLED, PORT, HOST, and logging options as needed.
- Use a .env file for convenience; it is loaded automatically if present.

**Section sources**
- [config.py:21-36](file://src/qmt_bridge/app/core/config.py#L21-L36)
- [config.py:76-125](file://src/qmt_bridge/app/core/config.py#L76-L125)

### User Permissions Requirements
- The scheduled task or service must run under a user account that has:
  - Access to the QMT installation and userdata directories.
  - Permission to execute Python and launch the service process.
  - Network access to localhost if binding to loopback.
- Ensure the user context in the installer or task matches your environment.

**Section sources**
- [install_service.ps1:35-40](file://scripts/windows/install_service.ps1#L35-L40)

### Verification Steps
- Health check:
  - Call the health endpoint to confirm status and connection state.
- Process and port:
  - Use the status command to verify the process is running and listening on the expected port.
- Logs:
  - Tail the service log file to observe startup and runtime messages.

**Section sources**
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [run.ps1:80-98](file://run.ps1#L80-L98)
- [run.ps1:108-138](file://run.ps1#L108-L138)