# Platform-Specific Issues

<cite>
**Referenced Files in This Document**
- [README.md](file://README.md)
- [run.ps1](file://run.ps1)
- [pyproject.toml](file://pyproject.toml)
- [requirements.txt](file://src/qmt_bridge/requirements.txt)
- [main.py](file://src/qmt_bridge/main.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [install_service.ps1](file://scripts/windows/install_service.ps1)
- [watchdog.ps1](file://scripts/windows/watchdog.ps1)
- [build_release.ps1](file://scripts/windows/build_release.ps1)
- [switch_version.ps1](file://scripts/windows/switch_version.ps1)
- [vm_headless_validate.py](file://scripts/windows/vm_headless_validate.py)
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
This document focuses on Windows-specific troubleshooting for the QMT Bridge service, including QMT terminal installation issues, PATH and environment configuration problems, Windows service deployment failures, Python environment setup, dependency conflicts, version compatibility, firewall restrictions, antivirus interference, permission issues, PowerShell script execution problems, service startup failures, watchdog process management, registry/system integration issues, and other common Windows errors. It maps each issue to concrete scripts and code paths in this repository so you can quickly locate the relevant logic and fix steps.

## Project Structure
The project is a FastAPI-based bridge that wraps Windows-only QMT capabilities (via xtquant) into HTTP/WebSocket APIs. On Windows, it is typically started via a PowerShell entry script, configured through environment variables or a .env file, and optionally deployed as a Windows Service or Scheduled Task with a watchdog for resilience.

```mermaid
graph TB
A["Windows User"] --> B["PowerShell run.ps1"]
B --> C["FastAPI app (main.py)"]
C --> D["QMTService (qmt_handler.py)"]
D --> E["xtquant / QMT Terminal"]
C --> F["Health / API endpoints"]
G["Watchdog (watchdog.ps1)"] --> C
H["Install/Version Scripts"] --> I["Windows Service / Scheduled Task"]
I --> C
```

**Diagram sources**
- [run.ps1:49-52](file://run.ps1#L49-L52)
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [qmt_handler.py:76-92](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L92)
- [watchdog.ps1:29-41](file://scripts/windows/watchdog.ps1#L29-L41)
- [install_service.ps1:34-40](file://scripts/windows/install_service.ps1#L34-L40)

**Section sources**
- [README.md:11-27](file://README.md#L11-L27)
- [run.ps1:49-52](file://run.ps1#L49-L52)
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)

## Core Components
- FastAPI application lifecycle and health endpoint: initializes QMT connection with timeouts and exposes /health.
- Configuration center: loads .env, validates required settings (ACCOUNT_ID, MINI_QMT_PATH), sets host/port, logging, and adds XTQUANT_PATH to sys.path when present.
- QMT adapter layer: manages XtQuantTrader lifecycle, subscriptions, order/trade queries, market data retrieval, and auto-reconnect.
- Windows orchestration: PowerShell scripts for starting/stopping, installing dependencies, building releases, switching versions, and running a watchdog.

Key responsibilities and failure points on Windows:
- Environment and PATH: missing ACCOUNT_ID/MINI_QMT_PATH, incorrect XTQUANT_PATH, wrong Python executable path in wrapper scripts.
- QMT terminal: MiniQMT not installed or not running; user data directory mismatch; GUI/session context requirements.
- Service deployment: NSSM vs Task Scheduler; service start timeouts; permissions; working directory; PYTHONPATH.
- Watchdog: health checks failing due to firewall/antivirus; incorrect service name; network stack blocked.

**Section sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [config.py:21-101](file://src/qmt_bridge/app/core/config.py#L21-L101)
- [qmt_handler.py:53-92](file://src/qmt_bridge/app/services/qmt_handler.py#L53-L92)
- [run.ps1:93-106](file://run.ps1#L93-L106)
- [install_service.ps1:9-40](file://scripts/windows/install_service.ps1#L9-L40)

## Architecture Overview
The runtime flow on Windows involves PowerShell launching the FastAPI server, which starts the QMT service and connects to the QMT terminal. A watchdog monitors both MiniQMT and the bridge health and can restart the service if needed. Versioning uses a junction link to switch between release directories.

```mermaid
sequenceDiagram
participant U as "User"
participant PS as "PowerShell run.ps1"
participant APP as "FastAPI main.py"
participant QS as "QMTService qmt_handler.py"
participant QMT as "MiniQMT / xtquant"
participant WD as "Watchdog watchdog.ps1"
U->>PS : ".\run.ps1 start"
PS->>APP : uv run qmt-bridge
APP->>QS : lifespan start() -> qmt_service.start()
QS->>QMT : XtQuantTrader.start/connect/subscribe
QMT-->>QS : connected or error
QS-->>APP : connected flag set
Note over APP,QS : Health endpoint returns connected status
WD->>APP : GET /health
WD-->>WD : decide restart if unhealthy
```

**Diagram sources**
- [run.ps1:49-52](file://run.ps1#L49-L52)
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [qmt_handler.py:76-92](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L92)
- [watchdog.ps1:29-41](file://scripts/windows/watchdog.ps1#L29-L41)

## Detailed Component Analysis

### QMT Terminal Installation and PATH Issues
Symptoms:
- Import errors for xtquant or xtdata at startup.
- QMT connection fails immediately or after some time.
- Market data returns empty results.

Root causes and fixes:
- Ensure MINI_QMT_PATH points to the correct MiniQMT userdata directory. The default points to a typical install location; override via environment variable or .env.
- If using a custom xtquant distribution, set XTQUANT_PATH so the config module prepends it to sys.path before imports.
- Verify MiniQMT is installed and launched by the same user account that runs the service/task. Some QMT components require interactive desktop session.
- Confirm the Python interpreter used by the service has access to the same environment where xtquant is installed.

Relevant implementation references:
- Config reads MINI_QMT_PATH and XTQUANT_PATH and adjusts sys.path accordingly.
- QMTService constructs XtQuantTrader with MINI_QMT_PATH and session_id.

**Section sources**
- [config.py:77-101](file://src/qmt_bridge/app/core/config.py#L77-L101)
- [qmt_handler.py:53-72](file://src/qmt_bridge/app/services/qmt_handler.py#L53-L72)

### Windows Service Deployment Failures
Symptoms:
- Service does not start or reports failure immediately.
- Logs are empty or not written.
- Service starts but never becomes healthy.

Root causes and fixes:
- Pure New-Service often fails for Python processes due to stdout buffering and lack of SCM signaling. Prefer NSSM or use Windows Task Scheduler “At startup” with a wrapper batch that sets PYTHONPATH, working directory, and logs output.
- Ensure the wrapper script uses the correct Python executable path and sets all required environment variables (ACCOUNT_ID, MINI_QMT_PATH, TRADING_ENABLED, PORT).
- Check that the task/service runs under an account with permission to access the QMT installation directory and write to log directories.
- Validate that the service listens on the expected port and that the OS firewall allows inbound traffic if exposing beyond localhost.

Relevant implementation references:
- Install script creates a wrapper batch and registers a scheduled task when NSSM is not used.
- Watchdog attempts to restart the service by name.

**Section sources**
- [install_service.ps1:9-40](file://scripts/windows/install_service.ps1#L9-L40)
- [watchdog.ps1:29-41](file://scripts/windows/watchdog.ps1#L29-L41)

### Firewall Restrictions and Antivirus Interference
Symptoms:
- Health check from watchdog or remote clients times out.
- Intermittent connectivity to QMT or external data sources.
- Process killed or blocked during startup.

Checks and mitigations:
- Add inbound rules for the service port (default 8001) if listening on non-loopback interfaces.
- Configure Windows Defender Firewall or third-party firewall to allow the Python interpreter and the service executable.
- Exclude the project directory and logs from real-time scanning or quarantine.
- If using a VM, ensure virtual network adapters and NAT/firewall do not block local loopback or inter-VM communication.

Validation:
- Use the health endpoint and watchdog to confirm reachability.
- Temporarily disable AV or add exclusives to isolate whether AV is interfering.

**Section sources**
- [config.py:98-101](file://src/qmt_bridge/app/core/config.py#L98-L101)
- [watchdog.ps1:29-41](file://scripts/windows/watchdog.ps1#L29-L41)

### Permission Issues and System Integration
Symptoms:
- Junction creation fails when switching versions.
- Log files cannot be created or appended.
- Scheduled task fails to start the service.

Fixes:
- Run PowerShell as Administrator when creating junctions or modifying services/tasks.
- Ensure the target directories exist and are writable by the service account.
- For QMT integration, run under a user account with interactive desktop privileges if QMT requires GUI context.

Relevant implementation references:
- Version switch script removes or backs up existing current directory and creates a new junction.
- Config ensures log directory exists and writes JSON-formatted logs.

**Section sources**
- [switch_version.ps1:35-55](file://scripts/windows/switch_version.ps1#L35-L55)
- [config.py:124-133](file://src/qmt_bridge/app/core/config.py#L124-L133)

### PowerShell Script Execution Problems
Symptoms:
- Scripts fail with execution policy errors.
- Commands like Get-NetTCPConnection or New-ScheduledTaskAction are not recognized.
- Unexpected termination on first error.

Fixes:
- Set execution policy appropriately for the current user scope.
- Ensure required modules are available in the PowerShell session.
- Review $ErrorActionPreference behavior; consider relaxing to Continue for diagnostic runs.

Operational notes:
- The run script uses Stop mode to fail fast; adjust per your operational needs.
- Use the built-in help command to list available commands and options.

**Section sources**
- [run.ps1:14-17](file://run.ps1#L14-L17)
- [run.ps1:19-22](file://run.ps1#L19-L22)
- [run.ps1:26-46](file://run.ps1#L26-L46)

### Service Startup Failures and Watchdog Management
Symptoms:
- Service starts but health endpoint shows not connected.
- Watchdog repeatedly restarts the service.
- MiniQMT process not detected.

Diagnosis:
- Check MiniQMT process presence and bridge health via watchdog.
- Inspect logs generated by the service wrapper or file logging.
- Validate that the service name used by watchdog matches the actual service/task.

Behavior:
- Watchdog checks MiniQMT process and calls the bridge health endpoint; on failure, it attempts to restart the service.
- The bridge’s lifespan starts QMT connection with a timeout to avoid blocking startup indefinitely.

**Section sources**
- [watchdog.ps1:19-41](file://scripts/windows/watchdog.ps1#L19-L41)
- [main.py:30-59](file://src/qmt_bridge/main.py#L30-L59)

### Python Environment Setup and Dependency Conflicts
Symptoms:
- Missing modules at import time (e.g., pandas, numpy, websockets).
- Incompatible binary wheels causing crashes.
- Different Python interpreters across environments.

Guidance:
- Use the provided package manager workflow to install dependencies consistently.
- Ensure the server extras are installed when running the service.
- Keep Python version aligned with project requirements.

Relevant references:
- Entry point registration for the CLI.
- Server optional dependencies declared in project metadata.
- Requirements listing for core libraries.

**Section sources**
- [pyproject.toml:51-52](file://pyproject.toml#L51-L52)
- [pyproject.toml:31-45](file://pyproject.toml#L31-L45)
- [requirements.txt:1-15](file://src/qmt_bridge/requirements.txt#L1-L15)
- [run.ps1:93-106](file://run.ps1#L93-L106)

### Version Compatibility and Release Packaging
Symptoms:
- Switching versions breaks the service.
- Old binaries remain active after upgrade.
- Health checks fail post-switch.

Process:
- Build a release snapshot and create a junction to the current directory.
- Switch versions by updating the junction and restarting the service.
- Validate health after switch; rollback by restoring previous junction if needed.

**Section sources**
- [build_release.ps1:1-11](file://scripts/windows/build_release.ps1#L1-L11)
- [switch_version.ps1:20-73](file://scripts/windows/switch_version.ps1#L20-L73)

### Headless VM Validation
Symptoms:
- Service appears up but APIs return errors.
- Data endpoints return empty lists.

Validation:
- Use the headless validation script to poll health and exercise key endpoints.
- Adjust expectations for features requiring GUI or interactive sessions.

**Section sources**
- [vm_headless_validate.py:7-93](file://scripts/windows/vm_headless_validate.py#L7-L93)

## Dependency Analysis
The service depends on:
- FastAPI and Uvicorn for HTTP serving.
- xtquant/QMT for trading and market data.
- Optional data libraries (pandas, numpy) for market data processing.
- Windows orchestration via PowerShell scripts for deployment and monitoring.

```mermaid
graph LR
A["run.ps1"] --> B["FastAPI main.py"]
B --> C["qmt_handler.py"]
C --> D["xtquant / QMT"]
B --> E["config.py"]
F["install_service.ps1"] --> B
G["watchdog.ps1"] --> B
H["switch_version.ps1"] --> B
I["build_release.ps1"] --> B
```

**Diagram sources**
- [run.ps1:49-52](file://run.ps1#L49-L52)
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [qmt_handler.py:76-92](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L92)
- [config.py:77-101](file://src/qmt_bridge/app/core/config.py#L77-L101)
- [install_service.ps1:34-40](file://scripts/windows/install_service.ps1#L34-L40)
- [watchdog.ps1:29-41](file://scripts/windows/watchdog.ps1#L29-L41)
- [switch_version.ps1:35-73](file://scripts/windows/switch_version.ps1#L35-L73)
- [build_release.ps1:1-11](file://scripts/windows/build_release.ps1#L1-L11)

**Section sources**
- [pyproject.toml:31-45](file://pyproject.toml#L31-L45)
- [requirements.txt:1-15](file://src/qmt_bridge/requirements.txt#L1-L15)

## Performance Considerations
- Connection timeouts: The bridge applies a connect timeout during startup to prevent indefinite hangs. Tune QMT_CONNECT_TIMEOUT based on system responsiveness.
- Request timeouts: API_REQUEST_TIMEOUT bounds end-to-end request duration; adjust for large data requests.
- Logging: File logging is enabled by default when configured; ensure disk space and rotation policies are in place.
- Concurrency: MAX_CONCURRENT_REQUESTS limits throughput; monitor CPU/memory and tune accordingly.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide

### QMT Terminal Not Found or Cannot Connect
- Verify MINI_QMT_PATH points to the correct userdata directory.
- Ensure MiniQMT is installed and running under the same user context.
- Check XTQUANT_PATH if using a custom distribution; the config will prepend it to sys.path.
- Confirm no firewall or AV blocks the QMT process or its IPC channels.

**Section sources**
- [config.py:77-101](file://src/qmt_bridge/app/core/config.py#L77-L101)
- [qmt_handler.py:76-92](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L92)

### Service Does Not Start or Immediately Fails
- Prefer NSSM or Task Scheduler with a wrapper batch that sets PYTHONPATH and working directory.
- Ensure the wrapper uses the correct Python executable path and sets required environment variables.
- Check logs from the wrapper or file logging for startup exceptions.

**Section sources**
- [install_service.ps1:9-40](file://scripts/windows/install_service.ps1#L9-L40)
- [config.py:124-133](file://src/qmt_bridge/app/core/config.py#L124-L133)

### Health Endpoint Unreachable
- Confirm the service is listening on the configured HOST:PORT.
- Validate firewall rules for inbound traffic if not bound to loopback.
- Use the watchdog to probe health and trigger restarts automatically.

**Section sources**
- [config.py:98-101](file://src/qmt_bridge/app/core/config.py#L98-L101)
- [watchdog.ps1:29-41](file://scripts/windows/watchdog.ps1#L29-L41)

### PowerShell Execution Policy or Module Errors
- Set appropriate execution policy for the current user.
- Ensure required cmdlets/modules are available in the session.
- Use the run script’s help command to verify available operations.

**Section sources**
- [run.ps1:14-17](file://run.ps1#L14-L17)
- [run.ps1:26-46](file://run.ps1#L26-L46)

### Version Switch Broken After Upgrade
- Re-run the build and switch scripts as Administrator.
- Verify the junction was created successfully and points to the intended version directory.
- Restart the service and validate health.

**Section sources**
- [build_release.ps1:1-11](file://scripts/windows/build_release.ps1#L1-L11)
- [switch_version.ps1:35-73](file://scripts/windows/switch_version.ps1#L35-L73)

### Headless VM Behavior Differences
- Some QMT features may require interactive desktop; expect limitations in headless VMs.
- Use the headless validation script to confirm basic functionality and identify gaps.

**Section sources**
- [vm_headless_validate.py:7-93](file://scripts/windows/vm_headless_validate.py#L7-L93)

## Conclusion
On Windows, the most common failure modes revolve around environment configuration (ACCOUNT_ID, MINI_QMT_PATH, XTQUANT_PATH), QMT terminal availability and user context, service deployment mechanics (NSSM vs Task Scheduler), and OS-level protections (firewall/AV/permissions). The provided scripts and application logic implement robust defaults, timeouts, and watchdog-driven recovery. Follow the troubleshooting sections above to systematically isolate and resolve issues, and leverage the health endpoint and watchdog to maintain service stability.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Quick Reference: Key Windows Operations
- Start service: use the PowerShell entry script.
- Install dependencies: use the install command to sync and install server extras.
- Check health: use the health command to query the /health endpoint.
- View logs: tail the service log file if file logging is enabled.
- Status: inspect process and port usage.

**Section sources**
- [run.ps1:49-138](file://run.ps1#L49-L138)