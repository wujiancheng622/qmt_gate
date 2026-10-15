"""Source-only pruning tests; no QMT, financial calls or application startup."""

import ast
import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("qmt_core_pruning", ROOT / "scripts/qmt_core_pruning.py")
pruning = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pruning)


@pytest.fixture
def actual_sources():
    source_root = ROOT / "data/demo_pipe_20261014/upstream/src"
    if not (source_root / "bigqmt_signal_trader_strategy.py").is_file():
        pytest.skip("private pinned upstream source checkout is not available")
    sources = {
        path.relative_to(source_root).as_posix(): path.read_bytes()
        for path in (source_root / "bigqmt_signal_trader").rglob("*.py")
        if path.name != "init_config.py"
    }
    for name in ("bigqmt_signal_trader_strategy", "bigqmt_signal_trader_redis_rpc_runtime"):
        sources[name + ".py"] = (source_root / (name + ".py")).read_bytes()
    return sources


@pytest.mark.parametrize("profile", [
    {"transport": "redis"}, {"transport": "zmq"}, {"transport": "PIPE"},
    {"native_enabled": True}, {"native_enabled": 0}, {"single_account": False},
    {"single_account": 1},
])
def test_unreviewed_profiles_are_rejected(profile):
    with pytest.raises(ValueError, match="fixed pipe"):
        pruning.prune_pipe_sources({}, **profile)


def test_actual_core_dependencies_remain_and_input_is_unchanged(actual_sources):
    before = dict(actual_sources)
    result = pruning.prune_pipe_sources(actual_sources)
    assert result is not actual_sources and actual_sources == before
    assert all(result[path] is before[path] for path in result)
    mandatory = (
        "models", "redis_rpc", "exec_events", "order_watch", "quote_push_channel",
        "quote_subscription_manager", "adapters/market_bigqmt", "adapters/order_bigqmt",
        "adapters/position_bigqmt", "adapters/redis_common", "transports/redis_transport",
        "transports/pipe_transport", "transports/pipe_push_channel", "transports/base",
        "transports/factory", "download_jobs", "full_tick_cache", "multi_account",
    )
    assert all("bigqmt_signal_trader/" + name + ".py" in result for name in mandatory)
    assert pruning.ROOT_PACKAGE_PATH in result
    assert "bigqmt_signal_trader_strategy.py" in result
    assert "bigqmt_signal_trader_redis_rpc_runtime.py" in result


def test_actual_pruning_keeps_conditional_dependencies_instead_of_assuming_config(actual_sources):
    result = pruning.prune_pipe_sources(actual_sources)
    # These remain because real retained source still imports them. No hand
    # waved transport/config branch is treated as a static proof of exclusion.
    conservative = (
        "adapters/position_sync_redis", "adapters/signal_redis", "adapters/state_redis",
        "transports/mysql_transport", "transports/shm_transport", "transports/zmq_transport",
        "secondary_exec_poll",
    )
    assert all("bigqmt_signal_trader/" + name + ".py" in result for name in conservative)
    removed = set(actual_sources) - set(result)
    expected = {
        "bigqmt_signal_trader/" + name + ".py" for name in (
            "formula_server", "local_cache", "option_analytics", "option_analytics_client",
            "xtquant_compat", "option_order_type", "order_id", "whole_quote_session",
            "qmt_launcher", "sync", "contracts",
        )
    }
    assert removed == expected


def test_actual_retained_imports_and_literal_loaders_do_not_reference_removed_modules(actual_sources):
    result = pruning.prune_pipe_sources(actual_sources)
    names = {pruning._module_name(path) for path in actual_sources}
    removed_names = {pruning._module_name(path) for path in set(actual_sources) - set(result)}
    for path, source in result.items():
        if path == pruning.ROOT_PACKAGE_PATH:
            continue  # Builder must preserve its existing skipped root exports.
        assert not (pruning._references(path, source, names) & removed_names), path
    assert result == pruning.prune_pipe_sources(result)


def test_new_dependency_prevents_removal_and_closure_keeps_its_dependencies(actual_sources):
    sources = dict(actual_sources)
    sources["new_server_helper.py"] = (
        b"from bigqmt_signal_trader.xtquant_compat import BigQmtRpcClient\n"
    )
    result = pruning.prune_pipe_sources(sources)
    assert "bigqmt_signal_trader/xtquant_compat.py" in result
    assert "bigqmt_signal_trader/local_cache.py" in result
    assert "bigqmt_signal_trader/order_id.py" in result
    # Dynamic module-name literals also prevent accidental future exclusions.
    sources["new_server_helper.py"] = b"MODULE = 'bigqmt_signal_trader.option_analytics'\n"
    assert "bigqmt_signal_trader/option_analytics.py" in pruning.prune_pipe_sources(sources)


def test_invalid_source_is_not_silently_trimmed():
    with pytest.raises(TypeError):
        pruning.prune_pipe_sources({"module.py": "text"})
    with pytest.raises(SyntaxError):
        pruning.prune_pipe_sources({"module.py": b"def broken("})


def test_actual_flat_loader_skips_root_package_exports():
    artifact = ROOT / "data/demo_pipe_20261014/QMT_HISTORY_READ_V3_DEMO.py"
    if not artifact.is_file():
        pytest.skip("private deployed flat artifact is unavailable")
    tree = ast.parse(artifact.read_text(encoding="gbk"))
    loader = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                  and node.name == "_load_local_module")
    marker = next(node for node in loader.body if isinstance(node, ast.If)
                  and ast.unparse(node.test) == "name == 'bigqmt_signal_trader'")
    assert len(marker.body) == 1 and isinstance(marker.body[0], ast.Return)
    assert isinstance(marker.body[0].value, ast.Name) and marker.body[0].value.id == "module"
