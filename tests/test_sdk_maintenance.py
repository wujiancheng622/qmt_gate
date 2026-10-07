"""Optional connection predicates must stop retries without affecting other clients."""

import asyncio

import aiohttp
import pytest

from qmt_bridge import sdk


def test_health_retry_cannot_cross_into_a_disallowed_window(monkeypatch):
    client = sdk.QMTClient(sdk.QMTClientConfig(max_retries=3))
    allowed = [True]
    attempts = []

    class Session:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def request(self, *args, **kwargs):
            attempts.append(True)
            raise aiohttp.ClientConnectionError("Injected first attempt failure")

    async def sleep(_seconds):
        allowed[0] = False

    monkeypatch.setattr(sdk.aiohttp, "ClientSession", Session)
    monkeypatch.setattr(sdk.asyncio, "sleep", sleep)
    with pytest.raises(RuntimeError, match="deferred"):
        asyncio.run(client.get_health(request_allowed=lambda: allowed[0]))
    assert attempts == [True]


def test_ws_initial_connection_and_retries_obey_pause(monkeypatch):
    client = sdk.QMTClient(sdk.QMTClientConfig())
    allowed = [False]
    attempts = []
    waits = []

    class WS:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def receive(self, timeout=None):
            allowed[0] = False
            return type("Closed", (), {"type": aiohttp.WSMsgType.CLOSED})()

    class Session:
        def __init__(self, **kwargs):
            attempts.append(allowed[0])

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def ws_connect(self, *args, **kwargs):
            return WS()

    async def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 1:
            allowed[0] = True
        elif len(waits) == 3:
            client.stop()

    monkeypatch.setattr(sdk.aiohttp, "ClientSession", Session)
    monkeypatch.setattr(sdk.asyncio, "sleep", sleep)
    asyncio.run(client.listen_events(reconnect_allowed=lambda: allowed[0]))
    assert attempts == [True]
    assert len(waits) == 3
