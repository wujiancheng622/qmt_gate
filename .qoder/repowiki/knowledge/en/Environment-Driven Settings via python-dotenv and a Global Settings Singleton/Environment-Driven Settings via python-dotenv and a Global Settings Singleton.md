---
kind: configuration_system
name: Environment-Driven Settings via python-dotenv and a Global Settings Singleton
category: configuration_system
scope:
    - '**'
source_files:
    - src/qmt_bridge/app/core/config.py
    - src/qmt_bridge/main.py
    - pyproject.toml
    - tests/conftest.py
---

## What system/approach is used

The QMT Bridge uses a **single-source-of-truth environment variable** configuration pattern implemented as a Python class (`Settings` in `src/qmt_bridge/app/core/config.py`) that is instantiated once at module import time and exposed as a global `settings` object. Configuration values are loaded from:

1. **`.env` file** — resolved relative to the repository root by walking up from `config.py` using `Path(__file__).parent.parent.parent.parent.parent / ".env"`; loaded via `python-dotenv.load_dotenv` when available (optional dependency).
2. **Process environment variables** — every setting falls back to `os.getenv(...)` with documented defaults.
3. **No YAML/JSON/TOML config files** — there are no declarative config files consumed at runtime; all runtime parameters come through environment variables.

The `Settings` class performs three responsibilities beyond reading values: default value assignment, basic validation (positive timeouts, retry counts ≥ 1, etc.), and side effects such as adding `XTQUANT_PATH` to `sys.path`, creating the log directory, attaching a JSON-file `logging.FileHandler`, and printing a masked summary of core settings on startup.

## Key files and packages

- `src/qmt_bridge/app/core/config.py` — defines `Settings`, loads `.env`, validates, initializes logging, exposes the global `settings` singleton.
- `src/qmt_bridge/main.py` — FastAPI entry point that imports `settings` to configure host/port and uses it for QMT connect timeout during lifespan startup.
- `pyproject.toml` — declares `python-dotenv>=1.0.0` as an optional dependency under `[project.optional-dependencies] server = [...]`, so `.env` loading is opt-in.
- `tests/conftest.py` — seeds a test-only `ACCOUNT_ID` via `os.environ.setdefault("ACCOUNT_ID", "test-account")`, demonstrating how tests inject configuration without modifying `.env`.

## Architecture and conventions

- **Global singleton**: `settings = Settings()` is created at import time (line 179). Consumers simply do `from ..core.config import settings` and get a ready-to-use, validated configuration object. There is no DI container or per-request config.
- **Strictly env-var driven**: Every configurable parameter maps one-to-one to an uppercase environment variable name. The `Settings.__init__` docstring enumerates the contract: `ACCOUNT_ID`, `MINI_QMT_PATH`, `TRADING_ENABLED`, `PORT`, `LOG_LEVEL`, `QMT_CONNECT_TIMEOUT`, `QMT_OPERATION_TIMEOUT`, `API_REQUEST_TIMEOUT`, `MAX_RETRY_ATTEMPTS`, plus additional fields discovered in code (`XTQUANT_PATH`, `HOST`, `RETRY_DELAY`, `LOG_DIR`, `LOG_TO_FILE`, `MAX_CONCURRENT_REQUESTS`, `HEALTH_CHECK_INTERVAL`).
- **Defaults + hard failures**: Optional settings have sensible defaults (e.g. `PORT=8001`, `HOST=127.0.0.1`, `LOG_TO_FILE=True`, `TRADING_ENABLED=False`). Required settings like `ACCOUNT_ID` raise `ValueError` at import time if missing, failing fast before the service starts.
- **Validation at construction**: Positive integer checks on timeout fields, minimums on retry/concurrency settings, and boolean normalization via `.strip().lower() == "true"`.
- **Side effects on load**: Loading `.env`, appending `XTQUANT_PATH` to `sys.path`, creating `logs/`, attaching a JSON-formatted `FileHandler` to the root logger, and printing a masked account/trading/host summary.
- **Consumption pattern**: Other modules never read `os.getenv` directly for runtime behavior; they access `settings.<FIELD>` (e.g. `main.py` uses `settings.HOST`, `settings.PORT`, `settings.QMT_CONNECT_TIMEOUT`).

## Conventions and constraints

- **One place to add settings**: New configuration must be added as an attribute on `Settings.__init__`, with a corresponding environment variable name, a default, and any needed validation — keeping the contract centralized.
- **Required vs optional distinction**: Missing required variables cause immediate startup failure; optional ones silently fall back to defaults.
- **Security-by-default defaults**: `HOST` defaults to `127.0.0.1` and `TRADING_ENABLED` defaults to `False`, explicitly preventing accidental exposure or live trading in development.
- **Logging is part of configuration**: Log level, directory, and file output are configured through `LOG_LEVEL`, `LOG_DIR`, and `LOG_TO_FILE` during settings initialization; there is no separate logging config file.
- **Tests override via environment**: Test fixtures use `os.environ.setdefault(...)` to inject values without touching `.env`, keeping production and test configuration sources distinct but compatible.