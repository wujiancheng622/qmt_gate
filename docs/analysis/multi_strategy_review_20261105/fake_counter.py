"""Fake broker counter for the 2026-11-05 multi-strategy review repros.

Temp ledgers only: nothing here imports QMT, opens a pipe, reads .env or touches a real ledger.
The counter keeps free cash and positions the way the A-share counter does for these scenarios:
a working BUY freezes its principal, a SELL fill frees the proceeds at once.
"""
import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
# Never inherit a live switch if some import does load the server config.
os.environ["TRADING_ENABLED"] = "False"
os.environ["SHARED_ACCOUNT_MODE"] = "off"
os.environ["SHARED_ACCOUNT_ORDER_WRITES_ENABLED"] = "False"
os.environ.setdefault("ACCOUNT_ID", "review-account")
os.environ.setdefault("LOG_TO_FILE", "False")

from qmt_bridge.app.services.shared_account import OpeningHolding, SharedAccountLedger  # noqa: E402
from qmt_bridge.app.services.shared_execution import SharedOrderCoordinator  # noqa: E402

ACCOUNT = "broker-mock"
SHANGHAI = ZoneInfo("Asia/Shanghai")


def ten_am():
    """A fixed in-session clock for today, so a repro run at 14:58 is not refused by the closing-auction rule."""
    return datetime.now(SHANGHAI).replace(hour=10, minute=0, second=0, microsecond=0)


class FakeCounter:
    account_id = ACCOUNT                  # the real QMTService states its (core-verified) account the same way

    def __init__(self, cash_cents, positions):
        self.cash = cash_cents            # free cash at the counter, cents
        self.pos = dict(positions)        # code -> shares
        self.orders, self.trades, self.calls = [], [], []
        self.next_id = 700
        self.cancel_raises = None         # exception instance to raise from cancel_order

    # --- reads the coordinator uses
    def get_assets(self):
        return SimpleNamespace(cash=self.cash / 100)

    def get_positions(self):
        return [{"account_id": ACCOUNT, "stock_code": c, "volume": q, "can_use_volume": q,
                 "market_value": q * 4} for c, q in self.pos.items()]

    def get_instrument_detail(self, code):
        return {"IsTrading": True, "InstrumentStatus": 0, "VolumeMultiple": 1,
                "UpStopPrice": 4.4, "DownStopPrice": 3.6}

    def get_tick_data(self, code):
        return {"time": int(time.time() * 1000), "lastPrice": 4.0, "openInt": 13, "stockStatus": 3}

    def get_trading_calendar(self, *args):
        raise RuntimeError("no calendar in this fake; the corporate-action scan logs it and skips")

    def query_orders(self, cancelable_only=False):
        return [dict(o) for o in self.orders]

    def query_trades(self):
        return [dict(t) for t in self.trades]

    # --- writes
    def submit_order(self, req):
        self.calls.append(req)
        self.next_id += 1
        oid = str(self.next_id)
        side = "BUY" if req.direction.value == 23 else "SELL"
        self.orders.append({"order_id": oid, "stock_code": req.stock_code, "order_remark": req.order_remark,
                            "side": side, "order_type": req.direction.value, "order_volume": req.volume,
                            "traded_volume": 0, "order_status": 50, "order_time": int(time.time()),
                            "price": req.price})
        if side == "BUY":
            self.cash -= int(round(req.price * 100)) * req.volume      # the counter freezes the principal
        return int(oid)

    def cancel_order(self, order_id):
        if self.cancel_raises is not None:
            raise self.cancel_raises
        o = next(o for o in self.orders if o["order_id"] == str(order_id))
        o["order_status"] = 54
        if o["side"] == "BUY":
            self.cash += int(round(o["price"] * 100)) * o["order_volume"]
        return 0

    def fill(self, oid, commission_cents=500):
        o = next(o for o in self.orders if o["order_id"] == oid)
        qty, price = o["order_volume"], o["price"]
        gross = int(round(price * 100)) * qty
        o.update(traded_volume=qty, order_status=56)
        self.trades.append({"order_id": oid, "stock_code": o["stock_code"], "side": o["side"],
                            "order_type": o["order_type"], "order_remark": o["order_remark"],
                            "traded_volume": qty, "traded_price": price, "traded_amount": gross / 100,
                            "commission": commission_cents / 100, "traded_id": "t" + oid,
                            "traded_time": int(time.time())})
        if o["side"] == "BUY":
            self.pos[o["stock_code"]] = self.pos.get(o["stock_code"], 0) + qty
            self.cash -= commission_cents
        else:
            self.pos[o["stock_code"]] -= qty
            if not self.pos[o["stock_code"]]:
                del self.pos[o["stock_code"]]
            self.cash += gross - commission_cents


def make_gateway(allocations, holdings, counter_positions, counter_cash_cents):
    """A fresh temp ledger, its fake counter and a coordinator with the production fee rule."""
    ledger = SharedAccountLedger(Path(tempfile.mkdtemp()) / "shared.sqlite3", ACCOUNT)
    ledger.initialize(allocations, counter_cash_cents,
                      tuple(OpeningHolding(*h) for h in holdings), observed_at=time.time() - 1)
    ledger.set_trading(True)
    counter = FakeCounter(counter_cash_cents, counter_positions)
    gateway = SharedOrderCoordinator(ledger, broker=counter, require_market_session=False,
                                     market_clock=ten_am, fee_rule=True, ca_cash_mode="receivable")
    return ledger, counter, gateway
