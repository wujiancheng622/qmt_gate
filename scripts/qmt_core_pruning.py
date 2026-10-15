"""Conservative source selection for the fixed, native-SDK-disabled pipe core.

This changes the embedded source table only, never module code or wire formats.
The flat builder must keep its existing root-package marker behavior: it must
not execute bigqmt_signal_trader/__init__.py eager client exports. The complete
external SDK installation is outside this function's scope.
"""

from __future__ import annotations

import ast
import importlib.util
from pathlib import PurePosixPath
import tokenize
from io import BytesIO


# A candidate is removed only if no retained module imports or literally names
# it. Therefore existing conditional imports conservatively keep Redis business
# adapters, alternate transports and secondary polling until their callers are
# separately specialized and tested. A transport setting alone is not proof
# that all of these branches are unreachable.
OPTIONAL_SOURCE_PATHS = frozenset(
    "bigqmt_signal_trader/" + name + ".py"
    for name in (
        "adapters/position_sync_redis", "adapters/signal_redis", "adapters/state_redis",
        "formula_server", "local_cache", "option_analytics", "option_analytics_client",
        "xtquant_compat", "option_order_type", "order_id", "whole_quote_session",
        "qmt_launcher", "sync", "contracts", "transports/shm_transport",
        "transports/mysql_transport", "transports/zmq_transport", "secondary_exec_poll",
        "app", "risk_guard", "price_engine", "adapters/order_dryrun",
    )
)
ROOT_PACKAGE_PATH = "bigqmt_signal_trader/__init__.py"


def _module_name(path: str) -> str:
    name = str(PurePosixPath(path).with_suffix("")).replace("/", ".")
    return name.removesuffix(".__init__")


def _references(path: str, source: bytes, known_names: set[str]) -> set[str]:
    encoding, _ = tokenize.detect_encoding(BytesIO(source).readline)
    tree = ast.parse(source.decode(encoding), filename=path)
    module = _module_name(path)
    package = module if path.endswith("/__init__.py") else module.rpartition(".")[0]
    targets: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            targets.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = (
                importlib.util.resolve_name("." * node.level + (node.module or ""), package)
                if node.level else (node.module or "")
            )
            targets.add(base)
            targets.update(base + "." + alias.name for alias in node.names)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            # Includes literal importlib/local-loader names and tuples used by
            # dynamic reload loops. False positives keep extra code safely.
            targets.add(node.value)
    return targets & known_names


def prune_pipe_sources(
    sources: dict[str, bytes], *, transport: str = "pipe",
    native_enabled: bool = False, single_account: bool = True,
) -> dict[str, bytes]:
    """Return a new source mapping for a narrowly fixed QMT core.

    Reject profiles for which the candidate set has not been reviewed. Keep
    all imports from retained modules, including lazy/off-profile branches;
    this deliberately removes fewer than all 18 initial candidates. Only root
    package exports are ignored, under the explicit flat-builder contract above.
    No files are read/written and no modules from ``sources`` are executed.
    """
    if transport != "pipe" or native_enabled is not False or single_account is not True:
        raise ValueError("pruning requires fixed pipe, native_enabled=False and single_account=True")
    if any(not isinstance(path, str) or not isinstance(data, bytes) for path, data in sources.items()):
        raise TypeError("source mapping must contain string paths and bytes values")
    names = {_module_name(path): path for path in sources if path.endswith(".py")}
    if len(names) != sum(path.endswith(".py") for path in sources):
        raise ValueError("source mapping contains duplicate module identities")
    references = {
        path: set() if path == ROOT_PACKAGE_PATH else _references(path, data, set(names))
        for path, data in sources.items() if path.endswith(".py")
    }
    retained = set(sources) - OPTIONAL_SOURCE_PATHS
    pending = list(retained)
    while pending:
        path = pending.pop()
        for target in references.get(path, ()):
            dependency = names[target]
            if dependency not in retained:
                retained.add(dependency)
                pending.append(dependency)
    return {path: data for path, data in sources.items() if path in retained}
