"""Deadline and cancellation regressions on isolated Windows named pipes."""

import ctypes
from ctypes import wintypes
import json
import os
import time
import uuid

import pytest

from qmt_bridge import extended_pipe
from qmt_bridge.extended_pipe import ExtendedPipeClient
from qmt_bridge.pipe_control import ExtendedReadTimeout, ExtendedReadUnavailable
from qmt_bridge.pipe_transport import (
    ERROR_PIPE_CONNECTED, INVALID_HANDLE_VALUE, PIPE_ACCESS_DUPLEX,
    PIPE_READMODE_MESSAGE, PIPE_TYPE_MESSAGE,
)

pytestmark = pytest.mark.skipif(os.name != "nt", reason="requires Windows named pipes")


@pytest.fixture
def pipe_pair():
    dll = extended_pipe._kernel32()
    handle, dword = wintypes.HANDLE, wintypes.DWORD
    dll.CreateNamedPipeW.argtypes = [wintypes.LPCWSTR, *([dword] * 6), ctypes.c_void_p]
    dll.CreateNamedPipeW.restype = handle
    dll.ConnectNamedPipe.argtypes = [handle, ctypes.c_void_p]
    path = "\\\\.\\pipe\\qmt-v5-test-" + uuid.uuid4().hex
    server = dll.CreateNamedPipeW(path, PIPE_ACCESS_DUPLEX,
                                  PIPE_TYPE_MESSAGE | PIPE_READMODE_MESSAGE,
                                  1, 256, 256, 0, None)
    assert server != INVALID_HANDLE_VALUE
    client = ExtendedPipeClient(path)
    client._dll = dll
    try:
        client._connect(time.monotonic() + 1)
        assert not dll.ConnectNamedPipe(server, None)
        assert ctypes.get_last_error() == ERROR_PIPE_CONNECTED
        yield client, dll, server
    finally:
        client.close()
        dll.CloseHandle(server)


def test_connect_consumes_one_deadline():
    client = ExtendedPipeClient("\\\\.\\pipe\\qmt-v5-absent-" + uuid.uuid4().hex)
    start = time.monotonic()
    with pytest.raises(ExtendedReadUnavailable) as failure:
        client.send({"params": {}}, start + 0.075)
    assert not failure.value.dispatched
    assert 0.06 <= time.monotonic() - start < 0.5
    assert client._handle is None


def test_expired_after_connect_never_submits_write(monkeypatch):
    client = ExtendedPipeClient(None)
    clock = iter((100.0, 100.25))
    monkeypatch.setattr(extended_pipe, "time", type("Clock", (), {"monotonic": lambda: next(clock)}))
    monkeypatch.setattr(client, "_connect", lambda deadline: 123)
    monkeypatch.setattr(client, "_io", lambda *a, **kw: pytest.fail("unexpected write"))
    with pytest.raises(ExtendedReadTimeout) as failure:
        client.send({}, 100.25)
    assert not failure.value.dispatched


@pytest.mark.parametrize("blocked_phase", ["write", "read"])
def test_win32_overlapped_timeout_cancels_only_owned_operation(pipe_pair, blocked_phase, monkeypatch):
    client, dll, server = pipe_pair
    writes = []
    cancellations = []
    real_write, real_cancel = dll.WriteFile, dll.CancelIoEx

    def write(handle, *args):
        writes.append(handle)
        return real_write(handle, *args)

    def cancel(handle, operation):
        cancellations.append((handle, operation is not None))
        return real_cancel(handle, operation)

    monkeypatch.setattr(dll, "WriteFile", write)
    monkeypatch.setattr(dll, "CancelIoEx", cancel)
    client_handle = client._handle
    payload = {"data": "x" * 60000} if blocked_phase == "write" else {}
    start = time.monotonic()
    with pytest.raises(ExtendedReadTimeout) as failure:
        client.send(payload, start + 0.1)
    assert failure.value.dispatched
    assert 0.08 <= time.monotonic() - start < 0.6
    assert writes == [client_handle]
    assert cancellations == [(client_handle, True)]
    assert client._handle is None

    if blocked_phase == "read":
        buffer = ctypes.create_string_buffer(512)
        size = wintypes.DWORD()
        assert dll.ReadFile(server, buffer, len(buffer), ctypes.byref(size), None)
        request = json.loads(buffer[:size.value])
        assert 0 < request["timeout_seconds"] <= 0.1
        assert abs(request["deadline_at"] - time.time()) < 0.5


def test_win32_fragmented_response_and_handle_reuse(pipe_pair):
    from concurrent.futures import ThreadPoolExecutor

    client, dll, server = pipe_pair
    handle = client._handle
    response = {"data": "x" * (2 * extended_pipe._FRAGMENT_BYTES + 123)}
    body = json.dumps(response).encode("ascii")

    def serve():
        for ordinal in range(2):
            buffer = ctypes.create_string_buffer(1024)
            size = wintypes.DWORD()
            assert dll.ReadFile(server, buffer, len(buffer), ctypes.byref(size), None)
            assert json.loads(buffer[:size.value])["ordinal"] == ordinal
            assert dll.WriteFile(server, body, len(body), ctypes.byref(size), None)
            assert size.value == len(body)

    with ThreadPoolExecutor(max_workers=1) as executor:
        server_future = executor.submit(serve)
        try:
            for ordinal in range(2):
                assert client.send({"ordinal": ordinal}, time.monotonic() + 1) == response
                assert client._handle == handle
        finally:
            client.close()
        server_future.result(timeout=1)


def test_win32_peer_disconnect_drops_its_handle_without_resending(pipe_pair, monkeypatch):
    client, dll, server = pipe_pair
    attempts = []
    write = dll.WriteFile
    dll.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
    assert dll.DisconnectNamedPipe(server)

    def record(*args):
        attempts.append(args[0])
        return write(*args)

    monkeypatch.setattr(dll, "WriteFile", record)
    with pytest.raises(ExtendedReadUnavailable) as failure:
        client.send({}, time.monotonic() + 0.5)
    assert failure.value.dispatched
    assert len(attempts) == 1 and client._handle is None
