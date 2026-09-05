---
kind: logging_system
name: Python stdlib logging with JSON file sink and structured fields
category: logging_system
scope:
    - '**'
source_files:
    - src/qmt_bridge/app/core/config.py
    - src/qmt_bridge/main.py
    - src/qmt_bridge/app/routers/api.py
    - src/qmt_bridge/app/services/qmt_handler.py
    - src/qmt_bridge/sdk.py
---

## What system/approach is used

The project uses Python's built-in `logging` module — no third-party logging framework (structlog, loguru, etc.) is imported. Configuration happens at import time in `src/qmt_bridge/app/core/config.py`, which calls `logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')` to set up a default console handler. A custom `_JsonLogFormatter` class then formats records as JSON for the file sink.

## Key files and packages

- `src/qmt_bridge/app/core/config.py` — central configuration; initializes logging, defines `_JsonLogFormatter`, sets root logger level from `LOG_LEVEL`, and attaches a `FileHandler` writing to `logs/service.log` when `LOG_TO_FILE=True`.
- `src/qmt_bridge/main.py` — FastAPI entry point; creates per-module loggers via `logging.getLogger(__name__)`; logs startup/teardown errors.
- `src/qmt_bridge/app/routers/api.py` — HTTP route layer; logs unhandled exceptions via `logger.exception(...)` inside the shared `_call_api` wrapper.
- `src/qmt_bridge/app/services/qmt_handler.py` — core QMT adapter; logs asset updates, order/cancel errors, disconnect events, reconnect attempts, and sync results using contextual keyword arguments.
- `src/qmt_bridge/sdk.py` — SDK client; also uses `logging.getLogger(__name__)`.
- `logs/service.log` — runtime file output location.

## Architecture and conventions

**Logger creation**: Every module that emits logs follows the same pattern: `import logging` followed by `logger = logging.getLogger(__name__)`. This produces hierarchical logger names (`qmt_bridge.main`, `qmt_bridge.app.routers.api`, `qmt_bridge.app.services.qmt_handler`, `qmt_bridge.sdk`) so consumers can filter by package.

**Log levels**: The root logger level is read from the `LOG_LEVEL` environment variable (default `INFO`) and applied via `logging.getLogger().setLevel(...)`. Call sites use `logger.info` for operational status (asset updates, reconnection progress), `logger.warning` for recoverable problems (order errors, cancel errors, reconnect failures), and `logger.error` / `logger.exception` for failures (sync errors, unexpected exceptions). There are no explicit `DEBUG` or `CRITICAL` call sites in the production code paths.

**Structured fields**: Business log messages are written as positional-format strings with named semantic fields, e.g.:
- `logger.info("Asset update: account=%s, cash=%s, total_asset=%s", ...)`
- `logger.warning("Order error: order_id=%s, error_id=%s, error_msg=%s", ...)`
- `logger.info("Reconnect attempt %d (waiting %ss)...", attempt, reconnect_interval)`

These are not keyword-argument logs (e.g. `logger.info("...", account=...)`); they are positional `%s` placeholders embedded in a human-readable message string. Structured data is only emitted as JSON through the file sink formatter, which serializes the fixed fields `ts`, `level`, `logger`, `message`, and optionally `exc_info`.

**Sinks**:
- **Console**: handled by `basicConfig` with a plain text format (`%(asctime)s - %(name)s - %(levelname)s - %(message)s`).
- **File**: a single `FileHandler` attached to the root logger writes to `logs/service.log` using `_JsonLogFormatter`. The directory is created automatically if it does not exist. Console and file handlers coexist because `basicConfig` adds a `StreamHandler` to the root logger and the file handler is added afterwards.

**Trace correlation**: The FastAPI middleware `add_trace_id_and_timing` generates a UUID per request and injects it into the response header `X-Trace-Id`. However, the current log messages do not include this trace id in their payload — tracing is exposed only via HTTP headers, not in log lines.

**Sensitive data handling**: Account identifiers are masked before being logged. The helper `_mask_account` in `qmt_handler.py` (and an equivalent inline mask in `config.py`) replaces middle characters with `***`, producing outputs like `XX***YY`. This is applied to asset update logs and configuration printouts.

## Conventions and constraints

- All loggers are obtained via `logging.getLogger(__name__)`; no global singleton logger instances are used outside of the root logger.
- Log level is controlled exclusively through the `LOG_LEVEL` environment variable; there is no per-module level override.
- File logging is opt-in via `LOG_TO_FILE=True` (default) and writes to a configurable `LOG_DIR` (default `logs`); the path is resolved relative to the process working directory.
- JSON file output is produced only by the dedicated `_JsonLogFormatter`; all other sinks remain plain-text.
- Exceptions are logged with full stack traces via `logger.exception(...)` in the API wrapper for both `RuntimeError` and generic `Exception` cases.
- No log rotation, filtering, or external aggregation (e.g. ELK, Loki) is implemented in-code; those concerns are left to deployment scripts and the host environment.