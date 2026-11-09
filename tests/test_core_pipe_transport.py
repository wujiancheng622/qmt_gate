"""Deterministic pipe failure tests; no QMT, broker or production pipe I/O."""
import ctypes
import importlib.util
from pathlib import Path
import sys
import threading
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / "data/upstream_0.3.71/src/bigqmt_signal_trader"


def load_file(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def pipe(monkeypatch):
    if not UPSTREAM.is_dir():
        pytest.skip("pinned SDK transport dependencies unavailable")
    # Load the real .71 dependencies without executing the SDK's eager exports.
    for name, relative in (("transports.base", "transports/base.py"),
                           ("adapters.redis_common", "adapters/redis_common.py")):
        full = "bigqmt_signal_trader." + name
        monkeypatch.setitem(sys.modules, full, load_file(full, UPSTREAM / relative))
    return load_file("offline_core_pipe", ROOT / "src/qmt_bridge/pipe_transport.py")


class Kernel:
    def __init__(self):
        self.next_handle = 100
        self.closed = []
        self.cancelled = []
        self.lock = threading.Lock()

    def CreateFileW(self, *args):
        with self.lock:
            self.next_handle += 1
            return self.next_handle

    def SetNamedPipeHandleState(self, *args):
        return True

    def CloseHandle(self, handle):
        self.closed.append(handle)

    def CancelIoEx(self, handle, *args):
        self.cancelled.append(handle)

    def DisconnectNamedPipe(self, handle):
        pass


def fake_transport(pipe, monkeypatch):
    transport = pipe.NamedPipeTransport(pipe_name="offline_only_never_opened")
    kernel = Kernel()
    monkeypatch.setattr(transport, "_dll", lambda: kernel)
    transport._wintypes = SimpleNamespace(DWORD=ctypes.c_ulong)
    return transport, kernel


def test_thread_exit_releases_its_connection(pipe, monkeypatch):
    transport, kernel = fake_transport(pipe, monkeypatch)
    seen = []
    def worker():
        seen.append(transport._client_handle())
    for _ in range(8):
        thread = threading.Thread(target=worker)
        thread.start()
        thread.join(2)
        assert not thread.is_alive()
    assert len(seen) == 8
    assert sorted(kernel.closed) == sorted(seen)
    assert transport._client_threads == {}


def test_old_finalizer_cannot_close_reused_thread_identity(pipe, monkeypatch):
    transport, kernel = fake_transport(pipe, monkeypatch)
    current, stale = object(), object()
    transport._client_threads[77] = (101, current)
    transport._release_thread_handle(77, stale)
    assert kernel.closed == []
    transport._release_thread_handle(77, current)
    transport._release_thread_handle(77, current)
    assert kernel.closed == [101]


@pytest.mark.parametrize("live", [None, "replacement", "original"])
def test_deferred_reply_checks_connection_identity(pipe, monkeypatch, live):
    transport, _ = fake_transport(pipe, monkeypatch)
    token = object()
    transport._background_threads = False
    if live:
        transport._drain_tokens[77] = token if live == "original" else object()
    writes = []
    monkeypatch.setattr(transport, "_write", lambda h, b: writes.append((h, b)))
    request = {"_pipe_handle": 77, "_pipe_token": token, "request_id": "original"}
    transport.send_response(request, {"request_id": "original", "ok": True})
    assert len(writes) == int(live == "original")


def test_forget_connection_invalidates_token_before_close(pipe, monkeypatch):
    transport, _ = fake_transport(pipe, monkeypatch)
    transport._drain_handles = [77]
    transport._drain_tokens[77] = object()
    def close(handle):
        assert handle not in transport._drain_tokens
        assert handle not in transport._drain_handles
    monkeypatch.setattr(transport, "_close_server_handle", close)
    transport._forget_drain_handle(77)


def test_drain_carries_token_into_deferred_request(pipe, monkeypatch):
    transport, _ = fake_transport(pipe, monkeypatch)
    token = object()
    transport._background_threads = False
    transport._drain_handles = [77]
    transport._drain_tokens[77] = token
    monkeypatch.setattr(transport, '_peek_available', lambda h: 1)
    monkeypatch.setattr(transport, '_read', lambda h: b'{"request_id":"delayed"}')
    pending = []
    transport._on_request = lambda request: pending.append(request)
    assert transport.drain_request_queue(max_items=1) == 1
    assert pending[0]['_pipe_token'] is token
    assert pending[0]['_pipe_handle'] == 77


def test_crossed_client_reply_drops_connection_without_resending(pipe, monkeypatch):
    transport, kernel = fake_transport(pipe, monkeypatch)
    writes = []
    monkeypatch.setattr(transport, "_write", lambda h, b: writes.append(b))
    monkeypatch.setattr(transport, "_read_with_watchdog", lambda *_: b'{"request_id":"other"}')
    with pytest.raises(pipe.TransportError, match="crossed connections"):
        transport.send_request({"request_id": "ours"}, 1)
    assert len(writes) == 1
    assert len(kernel.closed) == 1
    assert transport._client_threads == {}


def test_stop_cleans_instances_created_after_initial_snapshot(pipe, monkeypatch):
    transport, kernel = fake_transport(pipe, monkeypatch)
    transport._server_handles = [77]
    joined = []
    def join(timeout):
        joined.append(timeout)
        transport._server_handles.append(88)
    transport._listener = SimpleNamespace(is_alive=lambda: True, join=join)
    transport.stop()
    assert joined == [pipe._STOP_JOIN_SECONDS]
    assert kernel.closed.count(77) == kernel.closed.count(88) == 1
    assert transport._server_handles == []


def test_stop_then_thread_finalizer_never_closes_client_twice(pipe, monkeypatch):
    transport, kernel = fake_transport(pipe, monkeypatch)
    handle = transport._client_handle()
    finalizer = transport._client_local.finalizer
    transport.stop()
    finalizer.__del__()
    assert kernel.closed.count(handle) == 1
    assert handle in kernel.cancelled


def test_start_replaces_old_server_for_same_path(pipe, monkeypatch):
    old, _ = fake_transport(pipe, monkeypatch)
    new, _ = fake_transport(pipe, monkeypatch)
    old._running = True
    pipe._SERVERS_BY_PATH[old.path] = old
    monkeypatch.setattr(new, "_accept_loop", lambda: None)
    new.start_receiving(lambda request: request, background_threads=False)
    new._listener.join(2)
    assert not old._running
    assert pipe._SERVERS_BY_PATH[new.path] is new
    new.stop()
    assert new.path not in pipe._SERVERS_BY_PATH
