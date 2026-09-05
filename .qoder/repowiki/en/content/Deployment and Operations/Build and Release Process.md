# Build and Release Process

<cite>
**Referenced Files in This Document**
- [build_release.ps1](file://scripts/windows/build_release.ps1)
- [switch_version.ps1](file://scripts/windows/switch_version.ps1)
- [install_service.ps1](file://scripts/windows/install_service.ps1)
- [watchdog.ps1](file://scripts/windows/watchdog.ps1)
- [run.ps1](file://run.ps1)
- [pyproject.toml](file://pyproject.toml)
- [requirements.txt](file://src/qmt_bridge/requirements.txt)
- [main.py](file://src/qmt_bridge/main.py)
- [verify_suite.py](file://tests/integration/verify_suite.py)
- [test_production_contract.py](file://tests/test_production_contract.py)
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
This document explains the build, packaging, version switching, and release management system for QMT Gate (QMT Bridge). It covers how releases are built and deployed on Windows, how multiple versions are managed via a current symlink/junction, how the service is installed and monitored, and how testing gates validate deployments before promotion to production. It also provides guidance for creating new releases, managing version history, and ensuring backward compatibility.

## Project Structure
The build and release system centers around PowerShell scripts under scripts/windows, a Python project configured via pyproject.toml, and a set of tests that act as deployment validation gates. The runtime entry point is main.py, which exposes a health endpoint used by deployment and monitoring scripts.

```mermaid
graph TB
A["Developer"] --> B["Build Script<br/>scripts/windows/build_release.ps1"]
B --> C["Release Dir<br/>C:\\QMT-bridge\\releases\\{version}"]
C --> D["Current Link<br/>C:\\QMT-bridge\\current"]
D --> E["Service Runner<br/>install_service.ps1"]
E --> F["Process<br/>main.py (FastAPI)"]
F --> G["Health Endpoint<br/>/health"]
H["Version Switcher<br/>scripts/windows/switch_version.ps1"] --> D
I["Watchdog<br/>scripts/windows/watchdog.ps1"] --> F
```

**Diagram sources**
- [build_release.ps1:1-11](file://scripts/windows/build_release.ps1#L1-L11)
- [switch_version.ps1:1-74](file://scripts/windows/switch_version.ps1#L1-L74)
- [install_service.ps1:1-41](file://scripts/windows/install_service.ps1#L1-L41)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)
- [watchdog.ps1:1-42](file://scripts/windows/watchdog.ps1#L1-L42)

**Section sources**
- [README.md:1-78](file://README.md#L1-L78)
- [pyproject.toml:1-69](file://pyproject.toml#L1-L69)

## Core Components
- Build script: packages source, configuration, lock file, and scripts into a versioned directory and updates the active deployment.
- Version switcher: atomically switches the active deployment via a junction and restarts the service with health verification.
- Service installer: creates a startup wrapper and registers a scheduled task to run the service at boot.
- Watchdog: monitors MiniQMT process and bridge health; restarts the service if unhealthy.
- Runtime entrypoint: FastAPI app exposing /health used by switcher and watchdog.
- Tests: integration and contract tests that serve as gates before promotion.

**Section sources**
- [build_release.ps1:1-11](file://scripts/windows/build_release.ps1#L1-L11)
- [switch_version.ps1:1-74](file://scripts/windows/switch_version.ps1#L1-L74)
- [install_service.ps1:1-41](file://scripts/windows/install_service.ps1#L1-L41)
- [watchdog.ps1:1-42](file://scripts/windows/watchdog.ps1#L1-L42)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

## Architecture Overview
The release pipeline moves code from development to production through deterministic packaging and atomic version switching. The build script copies all necessary artifacts into a versioned folder under C:\QMT-bridge\releases. The switch script then points C:\QMT-bridge\current to the chosen version and restarts the service. Health checks ensure the new version is ready before considering it live.

```mermaid
sequenceDiagram
participant Dev as "Developer"
participant Build as "build_release.ps1"
participant FS as "Filesystem"
participant Switch as "switch_version.ps1"
participant Svc as "QMTBridge Service"
participant App as "FastAPI /health"
Dev->>Build : Run with version argument
Build->>FS : Create releases/{version}
Build->>FS : Copy src, pyproject.toml, uv.lock, scripts
Build->>FS : Update current -> releases/{version}
Dev->>Switch : Switch to target version
Switch->>Svc : Stop service (if running)
Switch->>FS : Remove old current link/dir
Switch->>FS : Create junction current -> releases/{version}
Switch->>Svc : Start service (if was running)
Switch->>App : GET /health
App-->>Switch : {status, connected}
Switch-->>Dev : Success or warning
```

**Diagram sources**
- [build_release.ps1:1-11](file://scripts/windows/build_release.ps1#L1-L11)
- [switch_version.ps1:20-73](file://scripts/windows/switch_version.ps1#L20-L73)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

## Detailed Component Analysis

### Build Script: Dependency Management, Packaging, and Version Control Integration
- Purpose: Package the application for a specific version and prepare it for deployment.
- Behavior:
  - Creates a versioned directory under C:\QMT-bridge\releases.
  - Copies src, pyproject.toml, uv.lock, and scripts into the release directory.
  - Updates C:\QMT-bridge\current to point to the newly built version.
- Dependencies:
  - Uses uv.lock to pin dependency versions for reproducible installs.
  - Relies on pyproject.toml metadata for package name and version.
- Version control integration:
  - Versioning is driven by the version parameter passed to the script; commit tags can be used to derive this value externally.
  - Lock file ensures deterministic builds across environments.

Operational notes:
- Ensure the target machine has the same Python environment expectations as defined by pyproject.toml and uv.lock.
- After building, use the version switcher to activate the release.

**Section sources**
- [build_release.ps1:1-11](file://scripts/windows/build_release.ps1#L1-L11)
- [pyproject.toml:1-69](file://pyproject.toml#L1-L69)
- [requirements.txt:1-15](file://src/qmt_bridge/requirements.txt#L1-L15)

### Version Switching Mechanism and Rollback Procedures
- Purpose: Atomically switch the active deployment and restart the service safely.
- Behavior:
  - Validates that the target version directory exists.
  - Stops the service if running.
  - Removes or backs up existing current link/directory.
  - Creates a new junction from current to the target version directory.
  - Restarts the service if it was previously running.
  - Performs a health check against /health to confirm readiness.
- Rollback:
  - To rollback, run the switcher again pointing to a previous version directory under releases.
  - If current was a real directory (not a link), it is renamed to a timestamped backup for safety.

Best practices:
- Always verify health after switching.
- Keep prior versions available in releases for quick rollback.

**Section sources**
- [switch_version.ps1:1-74](file://scripts/windows/switch_version.ps1#L1-L74)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

### Service Installation and Startup
- Purpose: Install the service so it starts automatically and runs reliably.
- Behavior:
  - Generates a wrapper batch file that sets required environment variables and launches the service using the Python interpreter.
  - Registers a scheduled task to run the wrapper at system startup.
  - Starts the task immediately.
- Notes:
  - The wrapper configures PYTHONPATH and working directory to point to the current release.
  - Logs are redirected to a log file path under C:\QMT-bridge\logs.

Operational tips:
- Ensure the user context has permissions to create scheduled tasks and access the release directories.
- Validate that the Python interpreter path matches your environment.

**Section sources**
- [install_service.ps1:1-41](file://scripts/windows/install_service.ps1#L1-L41)

### Monitoring and Self-Healing
- Purpose: Maintain service availability and connectivity to QMT.
- Behavior:
  - Checks whether the MiniQMT process is running.
  - Polls the /health endpoint; if the service is unreachable or not connected to QMT, restarts the service.
  - Writes structured logs to a dedicated log file.

Integration:
- Use Task Scheduler or a system-level watcher to execute the watchdog periodically.

**Section sources**
- [watchdog.ps1:1-42](file://scripts/windows/watchdog.ps1#L1-L42)
- [main.py:89-103](file://src/qmt_bridge/main.py#L89-L103)

### Testing Gates and Deployment Validation
- Integration tests:
  - Verify core API endpoints (assets, positions, market data, orders, sectors, trades, financials, dividends, subscriptions).
  - Require the service to be reachable on localhost:8001.
  - Include optional live order tests gated by an environment variable.
- Contract tests:
  - Validate behavior without connecting to QMT (e.g., error handling, routing, SDK contracts).
  - Confirm that disconnected states return appropriate HTTP status codes.

Deployment gate recommendations:
- Run integration tests against the candidate release before marking it production-ready.
- Run contract tests in CI to catch regressions early.

**Section sources**
- [verify_suite.py:1-338](file://tests/integration/verify_suite.py#L1-L338)
- [test_production_contract.py:1-206](file://tests/test_production_contract.py#L1-L206)

### Local Development and Operational Commands
- The root run.ps1 provides commands to start, stop, restart, check health, install dependencies, view logs, and inspect status.
- Useful for local validation and troubleshooting during development and pre-release checks.

**Section sources**
- [run.ps1:1-145](file://run.ps1#L1-L145)

## Dependency Analysis
- Build-time and runtime dependencies are declared in two places:
  - pyproject.toml defines project metadata, optional extras (server, dev), and entry points.
  - requirements.txt lists server-side dependencies used by the service.
- Reproducibility:
  - uv.lock pins exact dependency versions for deterministic builds.
- Entry point:
  - The qmt-bridge console script maps to the application’s start function.

```mermaid
graph LR
P["pyproject.toml"] --> E["Entry Point<br/>qmt-bridge -> main.start"]
R["requirements.txt"] --> S["Server Dependencies"]
L["uv.lock"] --> D["Pinned Dependencies"]
E --> M["FastAPI App<br/>main.py"]
```

**Diagram sources**
- [pyproject.toml:1-69](file://pyproject.toml#L1-L69)
- [requirements.txt:1-15](file://src/qmt_bridge/requirements.txt#L1-L15)
- [main.py:106-117](file://src/qmt_bridge/main.py#L106-L117)

**Section sources**
- [pyproject.toml:1-69](file://pyproject.toml#L1-L69)
- [requirements.txt:1-15](file://src/qmt_bridge/requirements.txt#L1-L15)

## Performance Considerations
- Health checks are lightweight and suitable for frequent polling by the switcher and watchdog.
- Avoid excessive restarts; rely on watchdog thresholds and logs to diagnose instability.
- Pin dependencies with uv.lock to reduce cold-start variability caused by dependency resolution.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- Version directory not found:
  - Ensure the target version exists under C:\QMT-bridge\releases.
- Junction creation fails:
  - Check permissions for creating links under C:\QMT-bridge.
- Service does not start:
  - Verify the scheduled task exists and the wrapper script paths are correct.
  - Inspect logs under C:\QMT-bridge\logs.
- Health check fails after switch:
  - Review service logs and ensure QMT connectivity; the watchdog may have already attempted a restart.
- Port conflicts:
  - Use run.ps1 status to identify processes on port 8001 and stop them if necessary.

**Section sources**
- [switch_version.ps1:20-73](file://scripts/windows/switch_version.ps1#L20-L73)
- [install_service.ps1:1-41](file://scripts/windows/install_service.ps1#L1-L41)
- [watchdog.ps1:19-42](file://scripts/windows/watchdog.ps1#L19-L42)
- [run.ps1:120-138](file://run.ps1#L120-L138)

## Conclusion
The QMT Gate build and release system uses a simple but robust pattern: deterministic packaging into versioned directories, atomic switching via a junction, automated installation and startup, and continuous health monitoring. Testing gates provide confidence before promoting changes to production. By following the procedures outlined here, teams can create new releases, manage version history, and maintain backward compatibility while minimizing downtime and risk.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Creating a New Release
Steps:
1. Set or update the version in pyproject.toml.
2. Commit changes and tag the release in version control.
3. On the target Windows machine, run the build script with the desired version argument to package artifacts into releases/{version}.
4. Use the version switcher to activate the new version and verify health.
5. Run integration tests against the live endpoint to validate functionality.

**Section sources**
- [pyproject.toml:5-8](file://pyproject.toml#L5-L8)
- [build_release.ps1:1-11](file://scripts/windows/build_release.ps1#L1-L11)
- [switch_version.ps1:20-73](file://scripts/windows/switch_version.ps1#L20-L73)
- [verify_suite.py:1-338](file://tests/integration/verify_suite.py#L1-L338)

### Managing Version History and Backward Compatibility
- Keep all previous versions under C:\QMT-bridge\releases to enable instant rollback.
- Use semantic versioning and ensure API routes remain stable; introduce new features under new route prefixes when necessary.
- Validate backward compatibility with contract tests before promoting changes.

**Section sources**
- [switch_version.ps1:35-55](file://scripts/windows/switch_version.ps1#L35-L55)
- [test_production_contract.py:1-206](file://tests/test_production_contract.py#L1-L206)

### Build Artifacts and Distribution Packages
- Artifacts produced per release:
  - src directory containing the application code.
  - pyproject.toml with project metadata and dependencies.
  - uv.lock for deterministic dependency resolution.
  - scripts directory with operational scripts.
- These are copied into releases/{version} and activated via current.

**Section sources**
- [build_release.ps1:1-11](file://scripts/windows/build_release.ps1#L1-L11)

### Deployment Preparation Checklist
- Ensure uv.lock and pyproject.toml are present and consistent.
- Verify the scheduled task is registered and the wrapper script is accessible.
- Confirm MiniQMT is installed and running.
- Run health check and integration tests.
- Monitor logs for errors post-deployment.

**Section sources**
- [install_service.ps1:1-41](file://scripts/windows/install_service.ps1#L1-L41)
- [watchdog.ps1:1-42](file://scripts/windows/watchdog.ps1#L1-L42)
- [verify_suite.py:1-338](file://tests/integration/verify_suite.py#L1-L338)