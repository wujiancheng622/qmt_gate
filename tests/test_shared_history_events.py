"""Dated recovery of committed facts must never touch the broker or economics."""
import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi import FastAPI

from qmt_bridge.sdk import QMTClient, QMTClientConfig
from test_shared_execution_offline import (
    make_coordinator as _fixture, buy, _broker_order, _broker_trade,
)

make_coordinator = _fixture


def completed(make):
    ledger, broker, sender = make()
    intent = sender.submit('etf_probe', buy('dated-recovery'))['intent_id']
    _broker_order(broker, status=56, filled=100)
    _broker_trade(broker)
    sender.refresh('etf_probe', intent)
    day = sender.market_clock().astimezone(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d')
    tomorrow = datetime.strptime(day, '%Y%m%d').replace(tzinfo=ZoneInfo('Asia/Shanghai')) + timedelta(days=1)
    sender.market_clock = lambda: tomorrow
    broker.query_orders = broker.query_trades = lambda *a: pytest.fail('GET reached broker')
    return ledger, broker, sender, day


def test_previous_day_replay_keeps_today_empty_and_owner_isolated(make_coordinator):
    ledger, broker, sender, day = completed(make_coordinator)
    before = ledger.view('etf_probe'), ledger.view('policy')
    assert sender.scoped_events('etf_probe') == {'orders': [], 'trades': []}
    for _ in range(2):
        events = sender.scoped_events('etf_probe', day=day)
        assert len(events['trades']) == len(events['orders']) == 1
        assert events['trades'][0]['traded_date'] == day
        assert sender.scoped_events('policy', day=day) == {'orders': [], 'trades': []}
    assert before == (ledger.view('etf_probe'), ledger.view('policy'))
    assert len(broker.calls) == 1


@pytest.mark.parametrize('day', ['', '20260230', '2026-01-01', '2026111', '２０２６０１０１', '99991231'])
def test_coordinator_refuses_invalid_or_future_day(make_coordinator, day):
    _, _, sender = make_coordinator()
    with pytest.raises(ValueError):
        sender.scoped_events('etf_probe', day=day)


def test_dated_http_and_sdk_keep_authentication_and_do_not_refresh(make_coordinator, monkeypatch):
    from qmt_bridge.app.routers import api
    ledger, broker, sender, day = completed(make_coordinator)
    monkeypatch.setattr(api.settings, 'SHARED_ACCOUNT_MODE', 'enforced')
    monkeypatch.setattr(api.settings, 'SHARED_ACCOUNT_DB', str(ledger.path))
    monkeypatch.setattr(api.settings, 'SHARED_ACCOUNT_TOKENS', {'etf_probe': 'x'*32, 'policy': 'p'*32})
    monkeypatch.setattr(api.settings, 'ACCOUNT_ID', ledger.broker_account)
    monkeypatch.setattr(api, 'SharedOrderCoordinator', lambda *a, **k: sender)
    app = FastAPI()
    app.include_router(api.router)
    client = QMTClient(QMTClientConfig())
    requests = []

    async def request(method, path, **kwargs):
        requests.append((method, path))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://offline') as http:
            r = await http.request(method, path, **kwargs)
            return r.status_code, r.json()

    monkeypatch.setattr(client, '_request_json_with_retry', request)

    async def check():
        assert not (await client.get_strategy_events('etf_probe', 'x'*32))['trades']
        assert len((await client.get_strategy_events('etf_probe', 'x'*32, day=day))['trades']) == 1
        assert not (await client.get_strategy_events('policy', 'p'*32, day=day))['trades']
        status, _ = await request('GET', '/strategy-accounts/etf_probe/events', params={'day': day})
        assert status == 403
        status, _ = await request('GET', '/strategy-accounts/etf_probe/events', params={'day': '20260230'}, headers={'X-Strategy-Token': 'x'*32})
        assert status == 422

    before = ledger.view('etf_probe')
    asyncio.run(check())
    assert before == ledger.view('etf_probe')
    assert all(method == 'GET' for method, _ in requests)
    assert len(broker.calls) == 1


@pytest.mark.parametrize('day', ['', '20260230', '2026-01-01', '２０２６０１０１', 20260101])
def test_sdk_invalid_day_never_reaches_http(day):
    client = QMTClient(QMTClientConfig())
    async def forbidden(*a, **k):
        pytest.fail('invalid date reached HTTP')
    client._request_json_with_retry = forbidden
    with pytest.raises(ValueError):
        asyncio.run(client.get_strategy_events('etf_probe', 'x'*32, day=day))


@pytest.mark.parametrize('echo', [None, '20260102'])
def test_sdk_dated_read_refuses_an_old_or_wrong_day_server(echo):
    client = QMTClient(QMTClientConfig())
    async def response(*a, **k):
        return 200, {'orders': [], 'trades': [], 'event_day': echo}
    client._request_json_with_retry = response
    with pytest.raises(RuntimeError, match='requested event day'):
        asyncio.run(client.get_strategy_events('etf_probe', 'x'*32, day='20260101'))
