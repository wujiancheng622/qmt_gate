"""Owned overlapped pipe client for deadline-bound extended reads."""

import ctypes
from ctypes import wintypes
import json
import math
import threading
import time

from .pipe_control import ExtendedReadTimeout, ExtendedReadUnavailable
from .pipe_transport import (
    ERROR_FILE_NOT_FOUND, ERROR_MORE_DATA, ERROR_PIPE_BUSY, GENERIC_READ,
    GENERIC_WRITE, INVALID_HANDLE_VALUE, OPEN_EXISTING, PIPE_READMODE_MESSAGE,
)

_FILE_FLAG_OVERLAPPED = 0x40000000
_ERROR_IO_PENDING = 997
_WAIT_TIMEOUT = 258
_ERROR_IO_INCOMPLETE = 996
_FRAGMENT_BYTES = 64 * 1024


class _Overlapped(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
        ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


def _kernel32():
    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    handle, dword, boolean = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
    pointer, count = ctypes.c_void_p, ctypes.POINTER(dword)
    operation = ctypes.POINTER(_Overlapped)
    specs = {
        "CreateFileW": (handle, wintypes.LPCWSTR, dword, dword, pointer, dword, dword, handle),
        "SetNamedPipeHandleState": (boolean, handle, count, count, count),
        "CreateEventW": (handle, pointer, boolean, boolean, wintypes.LPCWSTR),
        "ReadFile": (boolean, handle, pointer, dword, count, operation),
        "WriteFile": (boolean, handle, pointer, dword, count, operation),
        "WaitForSingleObject": (dword, handle, dword),
        "GetOverlappedResult": (boolean, handle, operation, count, boolean),
        "CancelIoEx": (boolean, handle, operation),
        "CloseHandle": (boolean, handle),
    }
    for name, (result, *args) in specs.items():
        function = getattr(dll, name)
        function.restype, function.argtypes = result, args
    return dll


class ExtendedPipeClient:
    """One reusable client handle, serialized by its provider's lock."""

    def __init__(self, path):
        self.path = path
        self._handle = None
        self._dll = None

    def close(self):
        if self._handle is not None:
            self._dll.CloseHandle(self._handle)
            self._handle = None

    def _connect(self, deadline):
        if self._handle is not None:
            return self._handle
        if not self.path:
            raise ExtendedReadUnavailable()
        if self._dll is None:
            self._dll = _kernel32()
        dll = self._dll
        while time.monotonic() < deadline:
            handle = dll.CreateFileW(self.path, GENERIC_READ | GENERIC_WRITE,
                                     0, None, OPEN_EXISTING, _FILE_FLAG_OVERLAPPED, None)
            if handle != INVALID_HANDLE_VALUE:
                self._handle = handle
                mode = wintypes.DWORD(PIPE_READMODE_MESSAGE)
                if not dll.SetNamedPipeHandleState(handle, ctypes.byref(mode), None, None):
                    raise ExtendedReadUnavailable()
                return handle
            if ctypes.get_last_error() not in (ERROR_FILE_NOT_FOUND, ERROR_PIPE_BUSY):
                break
            time.sleep(max(0, min(0.01, deadline - time.monotonic())))
        raise ExtendedReadUnavailable()

    def _cancel_pending(self, handle, operation, buffer, transferred):
        dll = self._dll
        dll.CancelIoEx(handle, ctypes.byref(operation))
        # Cancellation is asynchronous. Move ownership of this handle and the
        # I/O storage to the reaper if the kernel still holds the operation.
        self._handle = None

        def reap(owned_buffer=buffer):
            # The argument keeps the buffer alive until the kernel is done.
            try:
                dll.GetOverlappedResult(handle, ctypes.byref(operation), ctypes.byref(transferred), True)
            finally:
                dll.CloseHandle(operation.hEvent)
                dll.CloseHandle(handle)

        if dll.WaitForSingleObject(operation.hEvent, 0) == 0:
            reap()
        else:
            threading.Thread(target=reap, name="extended-pipe-cancel",
                             daemon=True).start()

    def _io(self, handle, buffer, length, deadline, *, writing):
        dll = self._dll
        dispatched = not writing
        operation = _Overlapped()
        operation.hEvent = dll.CreateEventW(None, True, False, None)
        if not operation.hEvent:
            raise ExtendedReadUnavailable(dispatched=dispatched)
        transferred = wintypes.DWORD()
        pending = False
        try:
            if time.monotonic() >= deadline:
                raise ExtendedReadTimeout(dispatched=dispatched)
            invoke = dll.WriteFile if writing else dll.ReadFile
            ok = invoke(handle, buffer, length, ctypes.byref(transferred), ctypes.byref(operation))
            error = 0 if ok else ctypes.get_last_error()
            if error == _ERROR_IO_PENDING:
                pending = True
                remaining = deadline - time.monotonic()
                wait = dll.WaitForSingleObject(operation.hEvent, max(0, math.ceil(remaining * 1000)))
                if wait == _WAIT_TIMEOUT:
                    raise ExtendedReadTimeout(dispatched=True)
                if wait != 0:
                    raise ExtendedReadUnavailable(dispatched=True)
                ok = dll.GetOverlappedResult(handle, ctypes.byref(operation), ctypes.byref(transferred), False)
                error = 0 if ok else ctypes.get_last_error()
                if error == _ERROR_IO_INCOMPLETE:
                    raise ExtendedReadUnavailable(dispatched=True)
                pending = False
            if time.monotonic() >= deadline:
                raise ExtendedReadTimeout(dispatched=True)
            if error and (writing or error != ERROR_MORE_DATA):
                raise ExtendedReadUnavailable(dispatched=True)
            # Win32 may leave lpNumberOfBytesTransferred zero on a partial
            # message. The completed OVERLAPPED still reports bytes copied.
            size = operation.InternalHigh if error == ERROR_MORE_DATA else transferred.value
            return size, error == ERROR_MORE_DATA
        finally:
            if pending:
                self._cancel_pending(handle, operation, buffer, transferred)
            else:
                dll.CloseHandle(operation.hEvent)

    def send(self, request, deadline):
        if time.monotonic() >= deadline:
            raise ExtendedReadTimeout()
        try:
            handle = self._connect(deadline)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ExtendedReadTimeout()
            payload = json.dumps(dict(request, deadline_at=time.time() + remaining,
                                      timeout_seconds=remaining), ensure_ascii=True,
                                 allow_nan=False, separators=(",", ":")).encode("ascii")
            written, _ = self._io(handle, ctypes.create_string_buffer(payload), len(payload),
                                  deadline, writing=True)
            if written != len(payload):
                raise ExtendedReadUnavailable(dispatched=True)
            chunks = []
            buffer = ctypes.create_string_buffer(_FRAGMENT_BYTES)
            more = True
            while more:
                size, more = self._io(handle, buffer, len(buffer), deadline, writing=False)
                if not size:
                    raise ExtendedReadUnavailable(dispatched=True)
                chunks.append(buffer[:size])
            return json.loads(b"".join(chunks).decode("utf-8"))
        except BaseException:
            self.close()
            raise
