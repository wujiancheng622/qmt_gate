"""Cash-stock quote contract, including native QMT's false IsTrading field."""
import time

import pytest

from qmt_bridge.app.services.shared_account import AccountBlocked
from test_shared_execution_offline import make_coordinator


def native(broker, *, status=0, phase=13, age=0):
    broker.get_instrument_detail = lambda code: {
        "IsTrading": False, "InstrumentStatus": status,
        "VolumeMultiple": 1, "UpStopPrice": 4.824, "DownStopPrice": 3.947,
    }
    broker.get_tick_data = lambda code: {
        "time": int((time.time()-age)*1000), "lastPrice": 4.38,
        "openInt": phase, "stockStatus": 3,
    }


def test_native_continuous_stock_uses_suspension_and_tick_evidence(make_coordinator):
    _, broker, sender = make_coordinator()
    native(broker)
    assert sender._market_buy_ceiling("510300.SH", sender.market_clock()) == 483


@pytest.mark.parametrize("status,phase,age", [(1,13,0),(0,12,0),(0,14,0),(0,13,600),(0,13,-15)])
def test_native_suspended_auction_stale_or_future_quote_still_refuses(make_coordinator,status,phase,age):
    _, broker, sender = make_coordinator()
    native(broker,status=status,phase=phase,age=age)
    with pytest.raises(AccountBlocked):
        sender._market_buy_ceiling("510300.SH", sender.market_clock())
