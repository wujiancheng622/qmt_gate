# Connection Issues

<cite>
**Referenced Files in This Document**
- [main.py](file://src/qmt_bridge/main.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [install_service.ps1](file://scripts/windows/install_service.ps1)
- [watchdog.ps1](file://scripts/windows/watchdog.ps1)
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

## Introduction
This document focuses on connection-related troubleshooting for the QMT Bridge service and its clients. It covers:
- QMT terminal connection failures, including xtquant initialization errors and Windows service connectivity problems
- Network timeout scenarios and retry mechanisms
- Client-to-service issues such as HTTP request failures, WebSocket connection drops, and authentication considerations
- Diagnostic steps for environment variable misconfigurations, missing dependencies, and port conflicts
- Log analysis techniques to identify bottlenecks and step-by-step resolution procedures

The goal is to help operators and developers quickly diagnose and resolve connection issues across the entire stack from client SDK to QMT terminal.

## Project Structure
The system consists of:
- A FastAPI-based HTTP/WebSocket server that wraps QMT/xtquant capabilities
- A Python SDK used by external applications to call the server
- Windows scripts for service installation and health monitoring
- Centralized configuration and logging

```mermaid
graph TB
Client["Client App"] --> SDK["QMTClient (SDK)"]
SDK --> HTTP["FastAPI Server<br/>HTTP /api/v1/*"]
HTTP --> Router["API Router"]
Router --> Service["QMTService (xtquant wrapper)"]
Service --> XTQ["xtquant / QMT Terminal"]
Service --> WS["WebSocket /ws/events"]
Watchdog["Windows Watchdog"] --> Health["/health"]
```

**Diagram sources**
- [main.py:62-103](file://src/qmt_bridge/main.py#L62-L103)
- [api.py:352-377](file://src/qmt_bridge/app/routers/api.py#L352-L377)
- [qmt_handler.py:76-93](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L93)
- [watchdog.ps1:29-41](file://scripts/windows/watchdog.ps1#L29-L41)

**Section sources**
- [README.md:1-78](file://README.md#L1-L78)

## Core Components
- Configuration center: loads environment variables, validates timeouts, sets up logging, and exposes settings globally
- API router: enforces concurrency limits, applies timeouts, maps exceptions to HTTP status codes, and routes requests to the service layer
- QMT service: manages lifecycle of the QMT connection, handles callbacks, implements reconnect logic, and provides data/trading APIs
- SDK: provides a client with retries, timeouts, and WebSocket event listening
- Windows scripts: install service via scheduled task and monitor health/restart if needed

Key responsibilities relevant to connection issues:
- Startup connection with timeout protection
- Operation-level timeouts and API-level timeouts
- Reconnect loop for QMT terminal disconnections
- Client-side retries for transient network/server errors
- Health endpoint for diagnostics

**Section sources**
- [config.py:53-179](file://src/qmt_bridge/app/core/config.py#L53-L179)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [qmt_handler.py:35-93](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L93)
- [sdk.py:37-137](file://src/qmt_bridge/sdk.py#L37-L137)

## Architecture Overview
The connection flow spans multiple layers:
- Client SDK initiates HTTP requests or WebSocket connections to the FastAPI server
- The server enforces timeouts and concurrency limits, then delegates to QMTService
- QMTService connects to xtquant/QMT terminal; on disconnect, it triggers a background reconnect loop
- Logs are written to files and console; health checks expose connection status

```mermaid
sequenceDiagram
participant C as "Client"
participant S as "FastAPI Server"
participant R as "Router"
participant Q as "QMTService"
participant X as "xtquant/QMT"
C->>S : GET /health
S-->>C : {status, connected}
C->>S : POST /api/v1/orders
S->>R : route + validate
R->>Q : submit_order()
Q->>X : connect()/order_stock()
X-->>Q : result/error
Q-->>R : response
R-->>C : HTTP 200/4xx/5xx
```

**Diagram sources**
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [api.py:105-118](file://src/qmt_bridge/app/routers/api.py#L105-L118)
- [qmt_handler.py:76-93](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L93)

## Detailed Component Analysis

### QMT Terminal Connection Failures and xtquant Initialization Errors
Symptoms:
- Service starts but cannot connect to QMT
- xtquant import fails due to missing path
- Initial connect returns non-zero error code

Root causes and indicators:
- Missing or incorrect ACCOUNT_ID or MINI_QMT_PATH
- XTQUANT_PATH not set or invalid directory
- xtquant library not available in sys.path
- QMT terminal process not running or inaccessible

Diagnostics:
- Check startup logs for “QMT service start timed out” or “Failed to start QMT Service”
- Verify environment variables and .env file loading
- Confirm XTQUANT_PATH exists and is added to sys.path
- Ensure xtquant modules can be imported

Resolution steps:
- Set required environment variables: ACCOUNT_ID, MINI_QMT_PATH, optionally XTQUANT_PATH
- Validate paths exist and are accessible
- Start QMT terminal before launching the bridge service
- Increase QMT_CONNECT_TIMEOUT if the terminal is slow to initialize
- Inspect logs for xtquant import errors and adjust XTQUANT_PATH accordingly

```mermaid
flowchart TD
Start(["Service Startup"]) --> LoadEnv["Load Environment Variables"]
LoadEnv --> CheckXTPath{"XTQUANT_PATH valid?"}
CheckXTPath -- No --> AddToSysPath["Add XTQUANT_PATH to sys.path"]
CheckXTPath -- Yes --> InitTrader["Create XtQuantTrader"]
AddToSysPath --> InitTrader
InitTrader --> Connect["Connect to QMT"]
Connect --> Connected{"res == 0?"}
Connected -- Yes --> Subscribe["Subscribe Account"]
Connected -- No --> Reconnect["Start Reconnect Loop"]
Subscribe --> Ready(["Connected"])
Reconnect --> RetryWait["Wait interval"]
RetryWait --> Connect
```

**Diagram sources**
- [config.py:77-90](file://src/qmt_bridge/app/core/config.py#L77-L90)
- [qmt_handler.py:76-93](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L93)
- [qmt_handler.py:618-698](file://src/qmt_bridge/app/services/qmt_handler.py#L618-L698)

**Section sources**
- [config.py:77-179](file://src/qmt_bridge/app/core/config.py#L77-L179)
- [qmt_handler.py:76-93](file://src/qmt_bridge/app/services/qmt_handler.py#L76-L93)
- [qmt_handler.py:618-698](file://src/qmt_bridge/app/services/qmt_handler.py#L618-L698)

### Windows Service Connectivity Problems
Symptoms:
- Service does not start automatically at boot
- Scheduled task runs but service becomes unhealthy
- MiniQMT process not detected by watchdog

Root causes and indicators:
- Incorrect PYTHONPATH or working directory
- Hardcoded paths in service script mismatch actual deployment
- Scheduled task user context lacks permissions or environment
- MiniQMT process name mismatch or not started

Diagnostics:
- Review install_service.ps1 for environment setup and target paths
- Check watchdog logs for MiniQMT process detection and health check results
- Validate scheduled task execution context and log output redirection

Resolution steps:
- Update install_service.ps1 to match your deployment paths and user account
- Ensure MiniQMT process name matches what watchdog expects
- Use NSSM or Task Scheduler consistently; verify logs are written and readable
- Restart service via watchdog or manually when MiniQMT is down

```mermaid
flowchart TD
Boot(["System Boot"]) --> Task["Scheduled Task Runs"]
Task --> Env["Set PYTHONPATH and ENV Vars"]
Env --> Run["Run main.py"]
Run --> Health["Expose /health"]
Watchdog["Watchdog Script"] --> CheckMiniQMT["Check MiniQMT Process"]
Watchdog --> CheckHealth["GET /health"]
CheckHealth --> Healthy{"connected == true?"}
Healthy -- No --> Restart["Restart Service"]
Healthy -- Yes --> OK(["Healthy"])
```

**Diagram sources**
- [install_service.ps1:9-41](file://scripts/windows/install_service.ps1#L9-L41)
- [watchdog.ps1:19-41](file://scripts/windows/watchdog.ps1#L19-L41)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

**Section sources**
- [install_service.ps1:9-41](file://scripts/windows/install_service.ps1#L9-L41)
- [watchdog.ps1:19-41](file://scripts/windows/watchdog.ps1#L19-L41)

### Network Timeout Scenarios and Retry Mechanisms
Symptoms:
- HTTP requests time out or return 504
- WebSocket connections drop intermittently
- Excessive retries causing load spikes

Root causes and indicators:
- Slow QMT operations exceeding operation timeout
- API request total timeout exceeded
- Network blips causing client-side timeouts
- Overload leading to 429 Too Many Requests

Diagnostics:
- Inspect server logs for “QMT operation timeout” and “API request timeout”
- Check response headers for timing information
- Monitor client SDK retry behavior and backoff delays
- Validate MAX_CONCURRENT_REQUESTS setting

Resolution steps:
- Tune QMT_OPERATION_TIMEOUT and API_REQUEST_TIMEOUT based on workload
- Adjust MAX_RETRY_ATTEMPTS and RETRY_DELAY in configuration
- Reduce concurrent requests if server is overloaded
- For WebSocket, ensure heartbeat and socket connect timeouts are appropriate

```mermaid
sequenceDiagram
participant CL as "Client SDK"
participant SRV as "Server"
participant Q as "QMTService"
participant X as "xtquant/QMT"
CL->>SRV : Request
SRV->>SRV : Concurrency limit
SRV->>Q : Call with operation timeout
Q->>X : Underlying call
alt Success
X-->>Q : Result
Q-->>SRV : Response
SRV-->>CL : 200 OK
else Timeout
X-->>Q : Timeout
Q-->>SRV : Exception
SRV-->>CL : 504 Gateway Timeout
CL->>CL : Retry with backoff
end
```

**Diagram sources**
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [config.py:107-117](file://src/qmt_bridge/app/core/config.py#L107-L117)

**Section sources**
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [config.py:107-117](file://src/qmt_bridge/app/core/config.py#L107-L117)

### Client-to-Service Connection Issues: HTTP, WebSocket, Authentication
Symptoms:
- HTTP requests fail with 4xx/5xx
- WebSocket events not received
- Authentication errors (if enabled externally)

Root causes and indicators:
- Wrong host/port or base URL in SDK config
- Firewall blocking ports
- WebSocket handshake failures or heartbeats dropping
- External auth not configured (service has no built-in auth)

Diagnostics:
- Verify SDK base_url and ws_url construction
- Test /health endpoint directly
- Check firewall rules and network reachability
- Inspect SDK logs for connection attempts and errors

Resolution steps:
- Correct SDK configuration (host, port, timeouts)
- Ensure network allows traffic on configured port
- Configure external authentication at reverse proxy or gateway level
- For WebSocket, use heartbeat and handle reconnection gracefully

```mermaid
flowchart TD
Config["SDK Config"] --> BuildURLs["Build base_url and ws_url"]
BuildURLs --> HTTPReq["HTTP Request"]
BuildURLs --> WSConn["WebSocket Connect"]
HTTPReq --> Resp{"Status"}
Resp -- 200 --> Success["Success"]
Resp -- 4xx/5xx --> Retry["Retry with backoff"]
WSConn --> Events["Receive Events"]
Events --> Handle["Dispatch to Callbacks"]
```

**Diagram sources**
- [sdk.py:69-90](file://src/qmt_bridge/sdk.py#L69-L90)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

**Section sources**
- [sdk.py:69-90](file://src/qmt_bridge/sdk.py#L69-L90)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

### Diagnostic Steps for Environment Variables, Missing Dependencies, Port Conflicts
Environment variables:
- ACCOUNT_ID: required; missing raises ValueError during startup
- MINI_QMT_PATH: defaults to common path; must point to valid userdata_mini
- XTQUANT_PATH: optional; adds directory to sys.path for xtquant imports
- PORT/HOST: default 8001 on 127.0.0.1; change HOST to allow remote access
- TRADING_ENABLED: default False; prevents accidental trading
- Timeouts and retries: QMT_CONNECT_TIMEOUT, QMT_OPERATION_TIMEOUT, API_REQUEST_TIMEOUT, MAX_RETRY_ATTEMPTS, RETRY_DELAY

Missing dependencies:
- xtquant module not found: ensure XTQUANT_PATH points to correct directory and sys.path includes it
- python-dotenv not installed: .env loading is optional; environment variables still apply

Port conflicts:
- Default port 8001; if occupied, configure PORT and restart service
- Validate with netstat or equivalent tool

Resolution steps:
- Set all required variables in .env or OS environment
- Validate paths and permissions
- Change PORT if conflict occurs
- Restart service and check /health

**Section sources**
- [config.py:77-179](file://src/qmt_bridge/app/core/config.py#L77-L179)

### Solutions for Common Connection Error Messages, Timeout Configurations, and Retry Mechanisms
Common messages and actions:
- “QMT service start timed out”: increase QMT_CONNECT_TIMEOUT; verify QMT terminal is running
- “QMT not connected” or “unavailable”: service not connected; wait for reconnect or restart
- “Too many concurrent requests”: reduce load or increase MAX_CONCURRENT_REQUESTS
- “QMT operation timeout”: increase QMT_OPERATION_TIMEOUT; investigate slow QMT calls
- “API request timeout”: increase API_REQUEST_TIMEOUT; optimize downstream calls

Timeout configurations:
- QMT_CONNECT_TIMEOUT: controls initial connection attempt duration
- QMT_OPERATION_TIMEOUT: per-call timeout for underlying QMT operations
- API_REQUEST_TIMEOUT: overall request timeout including queueing and execution

Retry mechanisms:
- Client SDK retries on 5xx and network errors with linear backoff
- Order submissions do not retry to avoid duplicate orders
- Server uses semaphore to limit concurrency and fast-fail under overload

**Section sources**
- [main.py:44-54](file://src/qmt_bridge/main.py#L44-L54)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [config.py:107-117](file://src/qmt_bridge/app/core/config.py#L107-L117)

### Log Analysis Techniques to Identify Connection Bottlenecks
Where logs are written:
- Console logs via uvicorn/default handler
- File logs in LOG_DIR/service.log using JSON formatter

What to look for:
- Startup logs showing loaded .env, XTQUANT_PATH, timeouts, and masked account
- “QMT Disconnected, starting auto-reconnect...” indicating terminal disconnect
- “Reconnect attempt N failed...” for repeated failures
- “QMT operation timeout” and “API request timeout” for performance issues
- “Order error” and “Cancel error” for business-side rejections

Steps:
- Enable LOG_TO_FILE=True and set LOG_DIR to a persistent location
- Filter logs by level and keywords like “timeout”, “reconnect”, “error”
- Correlate timestamps with client requests and network events
- Use structured JSON logs for automated parsing and alerting

**Section sources**
- [config.py:33-51](file://src/qmt_bridge/app/core/config.py#L33-L51)
- [config.py:124-133](file://src/qmt_bridge/app/core/config.py#L124-L133)
- [qmt_handler.py:605-698](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L698)

## Dependency Analysis
The connection stack depends on:
- Configuration module for environment and validation
- Router for request handling and timeouts
- QMTService for xtquant integration and reconnect logic
- SDK for client-side retries and WebSocket management
- Windows scripts for service lifecycle and health checks

```mermaid
graph LR
Config["config.py"] --> Main["main.py"]
Config --> Router["api.py"]
Config --> Service["qmt_handler.py"]
Router --> Service
SDK["sdk.py"] --> Router
Scripts["windows scripts"] --> Main
```

**Diagram sources**
- [config.py:177-179](file://src/qmt_bridge/app/core/config.py#L177-L179)
- [main.py:23-25](file://src/qmt_bridge/main.py#L23-L25)
- [api.py:25-27](file://src/qmt_bridge/app/routers/api.py#L25-L27)
- [qmt_handler.py:24-25](file://src/qmt_bridge/app/services/qmt_handler.py#L24-L25)
- [sdk.py:21-23](file://src/qmt_bridge/sdk.py#L21-L23)
- [install_service.ps1:9-41](file://scripts/windows/install_service.ps1#L9-L41)

**Section sources**
- [config.py:177-179](file://src/qmt_bridge/app/core/config.py#L177-L179)
- [main.py:23-25](file://src/qmt_bridge/main.py#L23-L25)
- [api.py:25-27](file://src/qmt_bridge/app/routers/api.py#L25-L27)
- [qmt_handler.py:24-25](file://src/qmt_bridge/app/services/qmt_handler.py#L24-L25)
- [sdk.py:21-23](file://src/qmt_bridge/sdk.py#L21-L23)
- [install_service.ps1:9-41](file://scripts/windows/install_service.ps1#L9-L41)

## Performance Considerations
- Concurrency limiting protects QMT terminal from overload; tune MAX_CONCURRENT_REQUESTS based on VM capacity
- Operation timeouts prevent long-running calls from blocking threads; adjust QMT_OPERATION_TIMEOUT for heavy queries
- API-level timeouts provide end-to-end protection; tune API_REQUEST_TIMEOUT for batch operations
- Client-side retries should be conservative to avoid amplifying load; prefer idempotent reads and cautious writes

[No sources needed since this section provides general guidance]

## Troubleshooting Guide

### Step-by-Step Resolution Procedures

1. Verify environment variables
   - Ensure ACCOUNT_ID and MINI_QMT_PATH are set correctly
   - If using custom xtquant directory, set XTQUANT_PATH and confirm it exists
   - Check .env file loading and logged configuration summary

2. Check service startup and health
   - Start the service and call /health to confirm status and connected flag
   - Review logs for startup timeouts or initialization errors

3. Validate QMT terminal connectivity
   - Confirm MiniQMT process is running
   - If disconnected, observe reconnect logs and attempts
   - Increase QMT_CONNECT_TIMEOUT if terminal is slow to respond

4. Diagnose HTTP issues
   - Test endpoints directly with curl or browser
   - Inspect response headers for timing and trace IDs
   - Adjust timeouts and concurrency settings if necessary

5. Diagnose WebSocket issues
   - Connect to /ws/events and verify event stream
   - Check SDK logs for connection attempts and errors
   - Ensure heartbeat and socket timeouts are appropriate

6. Address authentication and security
   - Service has no built-in authentication; deploy behind a reverse proxy with auth if needed
   - Restrict HOST binding to private networks unless explicitly exposed

7. Resolve port conflicts
   - Change PORT if default 8001 is in use
   - Restart service and verify new port accessibility

8. Analyze logs for bottlenecks
   - Look for timeout and reconnect messages
   - Use structured JSON logs for automated analysis
   - Correlate client requests with server-side processing times

**Section sources**
- [config.py:77-179](file://src/qmt_bridge/app/core/config.py#L77-L179)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [qmt_handler.py:605-698](file://src/qmt_bridge/app/services/qmt_handler.py#L605-L698)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [watchdog.ps1:29-41](file://scripts/windows/watchdog.ps1#L29-L41)

## Conclusion
Connection issues in the QMT Bridge typically stem from environment misconfiguration, xtquant availability, QMT terminal state, network timeouts, or overload. By systematically validating environment variables, checking health endpoints, analyzing logs, and tuning timeouts and retries, most issues can be resolved efficiently. Use the provided diagrams and step-by-step procedures to diagnose and fix problems across the full stack from client SDK to QMT terminal.

[No sources needed since this section summarizes without analyzing specific files]