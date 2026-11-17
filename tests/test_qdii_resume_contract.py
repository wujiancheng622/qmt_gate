import time
from datetime import datetime
from zoneinfo import ZoneInfo
import pytest
from test_shared_execution_offline import FakeBroker, make_coordinator
from qmt_bridge.app.services.shared_execution import StrategyOrder
from qmt_bridge.app.services.shared_account import AccountBlocked


@pytest.fixture(autouse=True)
def fixed_trading_date(monkeypatch):
    # The calendar/session fixture is 2026-11-09; tick timestamps must use it too.
    # Keep time advancing so successive broker observations remain ordered.
    anchor = datetime(2026,11,9,10,35,tzinfo=ZoneInfo('Asia/Shanghai')).timestamp()
    started = time.monotonic()
    monkeypatch.setattr(time, "time", lambda: anchor + time.monotonic() - started)


class Resumed(FakeBroker):
    status=48
    live=13
    stock=3
    offset=0
    depth=10
    def get_trading_calendar(self,*args):return ['20261109']
    def get_instrument_detail(self, security):
        return dict(InstrumentStatus=self.status,IsTrading=False,VolumeMultiple=1,
                    UpStopPrice=4.828,DownStopPrice=.01)
    def get_tick_data(self, security):
        return dict(time=int((time.time()+self.offset)*1000),lastPrice=4.385,
                    openInt=self.live,stockStatus=self.stock,bidPrice=[4.384],askPrice=[4.385],
                    bidVol=[self.depth],askVol=[self.depth])


def live_contract(sender):
    sender.require_market_session=True
    sender.market_clock=lambda:datetime(2026,11,9,10,35,tzinfo=ZoneInfo('Asia/Shanghai'))


@pytest.mark.parametrize('code,status',[('513100.SH',48),('513500.SH',1)])
def test_positive_metadata_does_not_veto_verified_resumed_qdii(make_coordinator,code,status):
    broker=Resumed();broker.status=status
    ledger,broker,sender=make_coordinator(broker)
    live_contract(sender)
    ledger.register_security(code,'ETF','etf_probe')
    ans=sender.submit('etf_probe',StrategyOrder('resume',code,100,23,'4.4','5'))
    assert ans['status']=='UNKNOWN' and len(broker.calls)==1
    assert ledger.view('etf_probe')['reserved_cash']=='445'
    assert sender.submit('etf_probe',StrategyOrder('resume',code,100,23,'4.4','5'))['sent_again'] is False
    assert len(broker.calls)==1


@pytest.mark.parametrize('field,value',[('live',1),('stock',7),('offset',-61),('offset',20),('depth',0),('status','48')])
def test_qdii_halt_old_future_empty_or_bad_metadata_refuses(make_coordinator,field,value):
    broker=Resumed();setattr(broker,field,value)
    ledger,broker,sender=make_coordinator(broker)
    live_contract(sender)
    ledger.register_security('513100.SH','ETF','etf_probe')
    with pytest.raises(AccountBlocked):
        sender.submit('etf_probe',StrategyOrder('no-send','513100.SH',100,23,'4.4','5'))
    assert broker.calls==[]
    assert ledger.view('etf_probe')['reserved_cash']=='0'


def test_non_qdii_positive_status_still_refuses(make_coordinator):
    ledger,broker,sender=make_coordinator(Resumed())
    live_contract(sender)
    with pytest.raises(AccountBlocked,match='suspended'):
        sender.submit('etf_probe',StrategyOrder('not-qdii','510300.SH',100,23,'4.4','5'))
    assert broker.calls==[]
