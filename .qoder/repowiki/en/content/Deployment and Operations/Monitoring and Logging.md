# Monitoring and Logging

<cite>
**Referenced Files in This Document**
- [watchdog.ps1](file://scripts/windows/watchdog.ps1)
- [main.py](file://src/qmt_bridge/main.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [README.md](file://README.md)
- [run.ps1](file://run.ps1)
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
This document provides comprehensive monitoring and logging guidance for QMT Gate operations. It covers the watchdog script that monitors service health, automatic restart capabilities, alerting mechanisms, log file locations and rotation strategies, log analysis techniques, service health endpoints, performance metrics collection, resource utilization monitoring, external monitoring integration, alert configuration, custom monitoring solutions, debugging techniques, error tracking, and operational dashboards.

## Project Structure
The QMT Bridge exposes a FastAPI HTTP/WebSocket service with built-in health checks, structured JSON logging to files, and request tracing headers. A Windows PowerShell watchdog script periodically probes the service and underlying MiniQMT process, restarting the service when needed.

```mermaid
graph TB
subgraph "Windows Host"
WD["Watchdog (PowerShell)"]
SVC["FastAPI Service<br/>/health endpoint"]
LOGS["Service Logs<br/>logs/service.log"]
WLOG["Watchdog Log<br/>C:\\QMT-bridge\\logs\\watchdog.log"]
end
subgraph "QMT Runtime"
MQ["MiniQMT Process"]
end
WD --> |HTTP GET /health| SVC
WD --> |Process check| MQ
SVC --> |Writes JSON logs| LOGS
WD --> |Appends alerts| WLOG
```

**Diagram sources**
- [watchdog.ps1:7-17](file://scripts/windows/watchdog.ps1#L7-L17)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [config.py:124-133](file://src/qmt_bridge/app/core/config.py#L124-L133)

**Section sources**
- [watchdog.ps1:1-42](file://scripts/windows/watchdog.ps1#L1-L42)
- [main.py:1-121](file://src/qmt_bridge/main.py#L1-L121)
- [config.py:1-180](file://src/qmt_bridge/app/core/config.py#L1-L180)

## Core Components
- Watchdog script: Monitors MiniQMT process presence and calls the service health endpoint; logs critical/warning/error events and triggers service restarts on failure.
- Health endpoint: Returns status and connection state to indicate readiness.
- Structured logging: JSON-formatted logs written to a configurable directory; includes timestamps, levels, logger names, messages, and optional exception details.
- Request tracing: Each response includes trace ID and response time headers for correlation and performance analysis.
- Concurrency and timeouts: API layer enforces concurrency limits and per-operation/API timeouts to protect resources and ensure responsiveness.

**Section sources**
- [watchdog.ps1:19-41](file://scripts/windows/watchdog.ps1#L19-L41)
- [main.py:70-103](file://src/qmt_bridge/main.py#L70-L103)
- [config.py:33-51](file://src/qmt_bridge/app/core/config.py#L33-L51)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)

## Architecture Overview
The monitoring architecture combines an external watchdog with internal service health reporting and structured logging. The watchdog runs on Windows, checks the MiniQMT process and the service’s health endpoint, and restarts the service if unhealthy. The service writes JSON logs to disk and exposes a minimal health endpoint used by both the watchdog and external monitoring systems.

```mermaid
sequenceDiagram
participant WD as "Watchdog"
participant Svc as "FastAPI Service"
participant QMT as "QMT/MiniQMT"
WD->>Svc : GET /health
alt Healthy and connected
Svc-->>WD : {status : "ok", connected : true}
else Not connected or unreachable
Svc-->>WD : {status : "ok", connected : false} or error
WD->>Svc : Restart service (Windows service)
end
Note over WD,QMT : Watchdog also checks MiniQMT process existence
```

**Diagram sources**
- [watchdog.ps1:19-41](file://scripts/windows/watchdog.ps1#L19-L41)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

## Detailed Component Analysis

### Watchdog Script Functionality
- Checks whether the MiniQMT process is running; logs a critical alert if missing.
- Calls the service health endpoint with a timeout; interprets the response to determine connectivity.
- Restarts the Windows service when the service is reachable but not connected to QMT, or when it is unreachable.
- Writes timestamped entries to a dedicated watchdog log file.

```mermaid
flowchart TD
Start(["Start Watchdog Cycle"]) --> CheckProc["Check MiniQMT process"]
CheckProc --> ProcOK{"Process found?"}
ProcOK -- No --> LogCritical["Log CRITICAL alert"]
ProcOK -- Yes --> CheckHealth["GET /health"]
LogCritical --> CheckHealth
CheckHealth --> HealthOK{"Status ok AND connected?"}
HealthOK -- Yes --> EndCycle["Wait next cycle"]
HealthOK -- No --> RestartSvc["Restart Windows service"]
RestartSvc --> EndCycle
```

**Diagram sources**
- [watchdog.ps1:19-41](file://scripts/windows/watchdog.ps1#L19-L41)

**Section sources**
- [watchdog.ps1:1-42](file://scripts/windows/watchdog.ps1#L1-L42)

### Service Health Endpoint
- Exposes a simple GET /health returning a status string and a boolean indicating connection to QMT.
- Used by the watchdog and can be integrated into external monitoring systems for uptime and connectivity checks.

```mermaid
sequenceDiagram
participant M as "Monitor"
participant H as "FastAPI /health"
participant Q as "QMT Service"
M->>H : GET /health
H->>Q : Read connection state
H-->>M : {status : "ok", connected : <bool>}
```

**Diagram sources**
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

**Section sources**
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

### Logging Configuration and File Locations
- Console logging uses default handlers; file logging is enabled via configuration and writes JSON-formatted records to a configured directory.
- Default log directory is logs; the service writes to service.log within that directory.
- JSON format includes timestamp (UTC), level, logger name, message, and optional exception information.

Key behaviors:
- Creates the log directory if it does not exist.
- Attaches a JSON file handler to the root logger when file logging is enabled.
- Supports environment-driven control of log level and output destination.

**Section sources**
- [config.py:33-51](file://src/qmt_bridge/app/core/config.py#L33-L51)
- [config.py:119-133](file://src/qmt_bridge/app/core/config.py#L119-L133)

### Log Rotation Policy
- The current implementation does not include built-in log rotation.
- Recommended approaches:
  - Use OS-level tools (e.g., Windows Scheduled Tasks with logrotate-like behavior or third-party log managers) to rotate logs based on size or schedule.
  - Integrate a Python rotating file handler at startup if you prefer application-managed rotation.
  - Centralize logs to a log aggregation system that handles retention and rotation automatically.

[No sources needed since this section provides general guidance]

### Log Analysis Techniques
- Parse JSON lines from logs using standard tools or log aggregators to filter by level, logger, and message content.
- Correlate requests using X-Trace-Id headers returned by the middleware; match these IDs across client requests and server logs.
- Track slow requests by inspecting X-Response-Time-ms headers and corresponding log entries.
- Search for errors and warnings to identify recurring issues such as timeouts, disconnections, and order errors.

**Section sources**
- [main.py:70-86](file://src/qmt_bridge/main.py#L70-L86)
- [config.py:33-51](file://src/qmt_bridge/app/core/config.py#L33-L51)

### Service Health Endpoints
- GET /health: Minimal health check returning status and connection flag.
- Additional endpoints exposed under /api/v1 provide business functionality; they are not health checks but can be monitored for availability and latency.

**Section sources**
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [api.py:105-377](file://src/qmt_bridge/app/routers/api.py#L105-L377)

### Performance Metrics Collection
- Response time measurement: Middleware calculates request duration and returns X-Response-Time-ms in responses.
- Concurrency protection: A semaphore limits concurrent requests to protect the Windows VM and QMT terminal; excess requests receive 429 responses.
- Timeouts: Per-operation and per-API timeouts prevent long-running calls from blocking resources.

Operational tips:
- Collect response time headers in your monitoring stack to track latency distributions.
- Monitor 429 rates to detect overload conditions and tune MAX_CONCURRENT_REQUESTS accordingly.
- Track 504 occurrences to identify backend bottlenecks or QMT slowness.

**Section sources**
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)
- [main.py:70-86](file://src/qmt_bridge/main.py#L70-L86)

### Resource Utilization Monitoring
- External monitoring should track CPU, memory, and disk usage of the Windows host where the service runs.
- Watchdog logs and service logs can reveal resource pressure symptoms (e.g., frequent timeouts, reconnect loops).
- For deeper insights, integrate OS-level metrics collectors (e.g., Windows Performance Counters, Prometheus node exporter) and correlate with application logs.

[No sources needed since this section provides general guidance]

### Setting Up External Monitoring Systems
- Health checks: Configure your monitoring system to poll GET /health at regular intervals and alert on non-200 responses or connected=false.
- Metrics: Capture X-Response-Time-ms and HTTP status codes to build dashboards for latency and error rates.
- Log aggregation: Ship logs/service.log to a centralized logging platform; parse JSON fields for filtering and alerting.
- Watchdog integration: Ensure the watchdog runs as a scheduled task or Windows service so it continuously protects the bridge.

[No sources needed since this section provides general guidance]

### Configuring Alerts for Critical Events
- Alert on:
  - Watchdog CRITICAL entries indicating MiniQMT process absence.
  - Watchdog WARNING entries indicating service reachable but not connected to QMT.
  - Frequent 504 responses indicating QMT operation timeouts.
  - High 429 rates indicating excessive load.
- Channels: Email, webhook, or incident management integrations supported by your monitoring platform.

**Section sources**
- [watchdog.ps1:19-41](file://scripts/windows/watchdog.ps1#L19-L41)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)

### Implementing Custom Monitoring Solutions
- Extend the health endpoint to include additional diagnostics (e.g., queue depth, last event timestamp) if needed.
- Add counters for key operations (orders submitted, market data fetched) and expose them via a metrics endpoint.
- Integrate with OpenTelemetry or similar libraries to emit traces and metrics consistently.

[No sources needed since this section provides general guidance]

### Debugging Techniques and Error Tracking
- Use X-Trace-Id to correlate client requests with server logs.
- Inspect logs/service.log for structured JSON entries including exceptions and warnings.
- Review WebSocket events for real-time order/trade updates and error notifications.
- Validate MiniQMT process presence and service connectivity via the watchdog log.

**Section sources**
- [main.py:70-86](file://src/qmt_bridge/main.py#L70-L86)
- [config.py:33-51](file://src/qmt_bridge/app/core/config.py#L33-L51)
- [qmt_handler.py:489-603](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L603)

### Operational Dashboards
Recommended panels:
- Uptime and connectivity: % of successful /health checks and connected=true ratio.
- Latency: P50/P95/P99 of X-Response-Time-ms.
- Error rates: 4xx/5xx distribution, especially 429 and 504.
- Watchdog alerts: Count of CRITICAL/WARNING entries per period.
- Queue activity: WebSocket event throughput and backlog indicators (if extended).

[No sources needed since this section provides general guidance]

## Dependency Analysis
The monitoring stack depends on:
- Watchdog script calling the service health endpoint.
- Service exposing /health and writing structured logs.
- Configuration module enabling file logging and defining thresholds.
- API layer enforcing concurrency and timeouts, producing observable signals (status codes, headers).

```mermaid
graph LR
WD["Watchdog"] --> H["/health"]
H --> Cfg["Config (logging, timeouts)"]
H --> API["API Layer (concurrency/timeouts)"]
API --> Logs["JSON Logs (service.log)"]
WD --> WLogs["Watchdog Log"]
```

**Diagram sources**
- [watchdog.ps1:7-17](file://scripts/windows/watchdog.ps1#L7-L17)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [config.py:119-133](file://src/qmt_bridge/app/core/config.py#L119-L133)
- [api.py:31-100](file://src/qmt_bridge/app/routers/api.py#L31-L100)

**Section sources**
- [watchdog.ps1:1-42](file://scripts/windows/watchdog.ps1#L1-L42)
- [main.py:1-121](file://src/qmt_bridge/main.py#L1-L121)
- [config.py:1-180](file://src/qmt_bridge/app/core/config.py#L1-L180)
- [api.py:1-377](file://src/qmt_bridge/app/routers/api.py#L1-L377)

## Performance Considerations
- Tune MAX_CONCURRENT_REQUESTS to balance throughput and stability under load.
- Adjust QMT_OPERATION_TIMEOUT and API_REQUEST_TIMEOUT to reflect expected QMT response times and network conditions.
- Monitor 429 spikes to avoid overwhelming the QMT terminal; consider client-side backoff.
- Use structured logs and trace IDs to pinpoint slow paths and optimize hotspots.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- MiniQMT process not running: Watchdog logs CRITICAL; start or auto-start MiniQMT as appropriate.
- Service reachable but not connected: Watchdog logs WARNING and restarts service; verify QMT installation and credentials.
- Frequent timeouts: Investigate QMT performance, network latency, and adjust timeouts; review 504 counts.
- Overload (429): Reduce client concurrency or increase MAX_CONCURRENT_REQUESTS cautiously; add retries with exponential backoff.
- Log visibility: Ensure LOG_TO_FILE=True and confirm logs/service.log exists; use run.ps1 logs command to tail logs.

**Section sources**
- [watchdog.ps1:19-41](file://scripts/windows/watchdog.ps1#L19-L41)
- [config.py:119-133](file://src/qmt_bridge/app/core/config.py#L119-L133)
- [run.ps1:108-118](file://run.ps1#L108-L118)

## Conclusion
QMT Gate provides robust operational observability through a lightweight health endpoint, structured JSON logging, request tracing, and a Windows watchdog that ensures service resilience. By integrating external monitoring, configuring alerts, and adopting best practices for log rotation and analysis, teams can maintain high availability and quickly diagnose issues in production environments.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Quick Reference: Key Paths and Endpoints
- Health endpoint: GET /health
- Service logs: logs/service.log (JSON lines)
- Watchdog log: C:\QMT-bridge\logs\watchdog.log
- Tail logs: run.ps1 logs

**Section sources**
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [config.py:119-133](file://src/qmt_bridge/app/core/config.py#L119-L133)
- [watchdog.ps1:7-17](file://scripts/windows/watchdog.ps1#L7-L17)
- [run.ps1:108-118](file://run.ps1#L108-L118)