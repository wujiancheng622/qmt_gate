"""Safe test environment: importing the server must never reach a live account.

The bridge underneath is now xtquant_big_convert talking to a Big QMT strategy
over Redis RPC, not MiniQMT's xtquant. That changes what "safe" costs: the
compat layer is an ordinary pip package that imports fine anywhere, so nothing
stops a test whose monkeypatch missed from reaching a *running* bridge and the
real account behind it. That is not hypothetical -- it is how the market-data
tests started returning live trading dates after the migration.

So every QMT operation is replaced at import time with one that raises. A test
that forgets to patch fails loudly instead of quietly querying production.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("ACCOUNT_ID", "test-account")
os.environ.setdefault("LOG_TO_FILE", "False")
# Never let a test inherit a live trading switch from the developer's .env.
os.environ["TRADING_ENABLED"] = "False"
os.environ["SHARED_ACCOUNT_MODE"] = "off"
os.environ["SHARED_ACCOUNT_ORDER_WRITES_ENABLED"] = "False"
# The fixed fee rule is on by default; the older tests exercise the counter-reported-fee path,
# and tests/test_fee_rule.py turns the rule on explicitly.
os.environ["SHARED_ACCOUNT_FEE_RULE"] = "False"
# The account id the compat layer would otherwise read from the real client
# config file sitting in the project root.
os.environ.setdefault("BIGQMT_ACCOUNT_ID", "test-account")


def _unavailable(*args, **kwargs):
    raise AssertionError(
        "Offline test attempted a real QMT operation. Patch "
        "qmt_bridge.app.services.qmt_handler._bridge.xtdata (or the trader) "
        "for the call under test."
    )


class _Unavailable:
    """Anything you touch on this raises, including calls on the result."""

    def __init__(self, *args, **kwargs):
        pass

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return _unavailable

    def __call__(self, *args, **kwargs):
        return _unavailable()


def pytest_configure():
    """Cut the live path after the modules are importable but before any test."""

    from bigqmt_signal_trader import xtquant_compat as bridge

    bridge.xtdata = _Unavailable()

    from qmt_bridge.app.services import qmt_handler

    qmt_handler._bridge.xtdata = _Unavailable()
    # query_stock_asset / order_stock / ... all hang off the trader; tests that
    # need them build their own fake service (see make_service in the contract
    # tests) rather than reusing this singleton.
    qmt_handler.qmt_service.trader = _Unavailable()
    qmt_handler.qmt_service.connected = False
