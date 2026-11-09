"""Process-wide backend selection; each case runs in a disposable process.

Selection happens at import time, so the parent test process (already holding
the legacy SDK) cannot exercise it. No case starts the service or opens a pipe.
"""
import os
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest

ROOT = Path(__file__).resolve().parents[1]
PINNED = ROOT / "data/upstream_0.3.71/src"


def run(code, tmp_path, **env):
    config_dir = tmp_path / "cfg"
    config_dir.mkdir(exist_ok=True)
    (config_dir / "offline_core_client_config.py").write_text(
        "BIGQMT_ACCOUNT_ID = '12345678'\nBIGQMT_REDIS_CONFIG = {}\n", encoding="utf-8")
    base = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "COMSPEC", "TEMP", "TMP", "PATH")
            if k in os.environ}
    base.update(ACCOUNT_ID="12345678", LOG_TO_FILE="False", TRADING_ENABLED="False",
                SHARED_ACCOUNT_MODE="off", PYTHONIOENCODING="utf-8",
                PYTHONPATH=os.pathsep.join([str(ROOT / "src"), str(config_dir)]))
    base.update(env)
    return subprocess.run([sys.executable, "-c", textwrap.dedent(code)], cwd=tmp_path,
                          env=base, capture_output=True, text=True, encoding="utf-8",
                          timeout=60)


CORE_ENV = dict(QMT_BACKEND="core_readonly", QMT_CORE_PIPE_NAME="offline_pipe",
                BIGQMT_CLIENT_CONFIG_MODULE="offline_core_client_config")


def test_legacy_is_default(tmp_path):
    r = run("""
        from qmt_bridge.app.services import qmt_handler as h
        from qmt_bridge.app.core.config import settings
        assert settings.QMT_BACKEND == 'legacy'
        assert not h.qmt_service._uses_core_readonly()
        print('LEGACY_OK')
    """, tmp_path)
    assert "LEGACY_OK" in r.stdout, r.stderr


@pytest.mark.parametrize("drop,message", [
    ("QMT_CORE_SDK_PATH", "QMT_CORE_SDK_PATH"),
    ("QMT_CORE_PIPE_NAME", "QMT_CORE_PIPE_NAME"),
    ("BIGQMT_CLIENT_CONFIG_MODULE", "BIGQMT_CLIENT_CONFIG_MODULE"),
])
def test_core_requires_explicit_inputs(tmp_path, drop, message):
    env = dict(CORE_ENV, QMT_CORE_SDK_PATH=str(PINNED))
    env.pop(drop)
    r = run("import qmt_bridge.app.services.qmt_handler", tmp_path, **env)
    assert r.returncode != 0 and message in r.stderr


TOKENS = '{"policy": "offline-policy-token-0123456789"}'


@pytest.mark.parametrize("mode,key,message", [
    ("off", True, "SHARED_ACCOUNT_MODE=enforced"),
    ("enforced", False, "QMT_CORE_KEY_FILE"),
])
def test_writable_core_requires_key_and_enforced_boundary(tmp_path, mode, key, message):
    key_file = tmp_path / "k.txt"
    if key:
        key_file.write_text("offline-test-secret-0123456789abcdef", encoding="ascii")
    r = run("import qmt_bridge.app.core.config", tmp_path, QMT_BACKEND="core",
            QMT_CORE_SDK_PATH=str(PINNED), QMT_CORE_PIPE_NAME="offline_pipe",
            BIGQMT_CLIENT_CONFIG_MODULE="offline_core_client_config",
            QMT_CORE_KEY_FILE=str(key_file), SHARED_ACCOUNT_MODE=mode,
            SHARED_ACCOUNT_TOKENS_JSON=TOKENS)
    assert r.returncode != 0 and message in r.stderr


def test_writable_core_builds_keyed_provider_unarmed_until_start(tmp_path):
    if not (PINNED / "bigqmt_signal_trader/xtquant_compat.py").exists():
        pytest.skip("pinned .65 SDK is not available")
    key_file = tmp_path / "k.txt"
    key_file.write_text("offline-test-secret-0123456789abcdef", encoding="ascii")
    r = run("""
        from qmt_bridge import main
        from qmt_bridge.app.services import qmt_handler as h
        s = h.qmt_service
        p = s._core_provider
        assert s._core_writable and p._has_key and not p.read_only and not p._armed
        assert s._update_write_ready() is False and 'not armed' in s.write_block_reason
        p.stop()
        print('CORE_WRITABLE_OK')
    """, tmp_path, QMT_BACKEND="core", QMT_CORE_SDK_PATH=str(PINNED),
        QMT_CORE_PIPE_NAME="offline_pipe", BIGQMT_CLIENT_CONFIG_MODULE="offline_core_client_config",
        QMT_CORE_KEY_FILE=str(key_file), SHARED_ACCOUNT_MODE="enforced",
        SHARED_ACCOUNT_TOKENS_JSON=TOKENS)
    assert "CORE_WRITABLE_OK" in r.stdout, r.stdout + r.stderr


def test_unknown_backend_rejected(tmp_path):
    r = run("import qmt_bridge.app.core.config", tmp_path, QMT_BACKEND="redis65")
    assert r.returncode != 0 and "QMT_BACKEND" in r.stderr


def test_core_refuses_when_legacy_sdk_already_imported(tmp_path):
    r = run("""
        import bigqmt_signal_trader
        import qmt_bridge.app.core.config
    """, tmp_path, QMT_CORE_SDK_PATH=str(PINNED), **CORE_ENV)
    assert r.returncode != 0 and "already imported" in r.stderr


def test_core_rejects_wrong_sdk_version_without_legacy_fallback(tmp_path):
    fake = tmp_path / "fake_sdk" / "bigqmt_signal_trader"
    fake.mkdir(parents=True)
    (fake / "__init__.py").write_text("__version__ = '0.3.53'\n", encoding="utf-8")
    (fake / "xtquant_compat.py").write_text(textwrap.dedent("""
        class XtQuantTraderCallback: pass
        class StockAccount:
            def __init__(self, *a): pass
        class XtQuantTrader:
            def __init__(self, *a): raise AssertionError('legacy trader constructed')
    """), encoding="utf-8")
    r = run("import qmt_bridge.app.services.qmt_handler", tmp_path,
            QMT_CORE_SDK_PATH=str(fake.parent), **CORE_ENV)
    assert r.returncode != 0
    assert "other than the configured business SDK 0.3.71" in r.stderr
    assert "legacy trader constructed" not in r.stderr


def test_core_selects_pinned_keyless_readonly_provider(tmp_path):
    if not (PINNED / "bigqmt_signal_trader/xtquant_compat.py").exists():
        pytest.skip("pinned .65 SDK is not available")
    r = run("""
        import asyncio
        from qmt_bridge import main
        import bigqmt_signal_trader as pkg
        from qmt_bridge.app.routers import api
        from qmt_bridge.app.services import qmt_handler as h
        s = h.qmt_service
        assert pkg.__version__ == '0.3.71', pkg.__version__
        assert api.qmt_service is s and main.qmt_service is s
        assert s._uses_core_readonly() and h.QMTService._instance is None
        p = s._core_provider
        assert p.read_only and p._has_key is False and p._armed is False
        assert p.pipe_name == 'offline_pipe' and not p._started
        assert s._update_write_ready() is False
        health = asyncio.run(main.health())
        assert health['backend'] == 'core_readonly' and health['connected'] is False
        assert health['write_ready'] is False
        try:
            s._assert_write_ready()
            raise SystemExit('financial gate open')
        except RuntimeError as exc:
            assert 'read-only' in str(exc)
        import os
        assert os.environ['BIGQMT_REDIS_ENABLED'] == 'false'
        p.stop()
        print('CORE_OK')
    """, tmp_path, QMT_CORE_SDK_PATH=str(PINNED), **CORE_ENV)
    assert "CORE_OK" in r.stdout, r.stdout + r.stderr


def test_market_role_serves_only_market_routes_and_cannot_trade(tmp_path):
    key = tmp_path / "key.txt"
    key.write_text("offline-test-secret-0123456789abcdef", encoding="utf-8")
    r = run("""
        import os
        from qmt_bridge.app.core.config import settings
        assert settings.QMT_ROLE == 'market'
        assert settings.TRADING_ENABLED is False and settings.SHARED_ACCOUNT_MODE == 'off'
        from qmt_bridge.main import app
        paths = {r.path for r in app.routes}
        assert '/api/v1/market_data' in paths and '/api/v1/tick' in paths
        assert not any(p.startswith('/api/v1/strategy-accounts') or p in ('/api/v1/orders', '/api/v1/assets', '/api/v1/positions') for p in paths), paths
        print('MARKET_ROLE_OK')
    """, tmp_path, **dict(CORE_ENV, QMT_BACKEND="core", QMT_ROLE="market", TRADING_ENABLED="True",
                          SHARED_ACCOUNT_MODE="enforced", QMT_CORE_KEY_FILE=str(key),
                          QMT_CORE_SDK_PATH=str(PINNED)))
    assert "MARKET_ROLE_OK" in r.stdout, r.stdout[-800:] + r.stderr[-1500:]
