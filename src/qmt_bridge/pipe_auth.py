"""Small Python 3.6-compatible write authorization boundary for the QMT pipe.

The caller canonicalizes aliases and decides which methods require write auth.
This module authenticates data only; it does not connect, dispatch or persist.
Each boot needs a fresh session ID. Nonce fences are in-memory, so durable
cross-boot order reconciliation remains the external coordinator's job.
"""
import binascii
import hashlib
import hmac
import json
import os
import threading
import time

AUTH_PARAM = '__qmt_gate_auth__'
_AUTH_KEYS = frozenset(('version', 'account_id', 'session_id', 'nonce', 'expires_at', 'mac'))
_MAX_JSON_BYTES = 65536
_SAFE = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.:-')


class AuthorizationError(PermissionError):
    """An intentionally generic failure; messages never include secrets/data."""


def _deny():
    raise AuthorizationError('pipe write authorization rejected')


def _text(value, minimum, maximum):
    if (type(value) is not str or not minimum <= len(value) <= maximum
            or any(c not in _SAFE for c in value)):
        _deny()
    return value


def _secret_bytes(secret, allow_disabled=False):
    if secret is None and allow_disabled:
        return None
    if type(secret) is str:
        try:
            secret = secret.encode('ascii')
        except UnicodeError:
            _deny()
    if type(secret) is not bytes or not 32 <= len(secret) <= 4096:
        _deny()
    return secret


def _validate_json(value, depth=0):
    if depth > 12:
        _deny()
    kind = type(value)
    # SDK control flags (e.g. wait_settlement=False) are valid JSON. The native
    # schema must still use exact-int checks for financial quantities/types.
    if kind is bool:
        return
    if value is None:
        return
    if kind is str:
        if len(value) > 4096:
            _deny()
        return
    if kind is int:
        if not -(2 ** 63) <= value < 2 ** 63:
            _deny()
        return
    if kind is float:
        if value != value or value in (float('inf'), -float('inf')):
            _deny()
        return
    if kind is list:
        if len(value) > 1024:
            _deny()
        for item in value:
            _validate_json(item, depth + 1)
        return
    if kind is dict:
        if len(value) > 128:
            _deny()
        for key, item in value.items():
            if type(key) is not str or not 1 <= len(key) <= 128 or key == AUTH_PARAM:
                _deny()
            _validate_json(item, depth + 1)
        return
    _deny()


def _body(account_id, session_id, method, params, nonce, expires_at):
    _text(account_id, 1, 64)
    _text(session_id, 16, 128)
    _text(method, 1, 128)
    _text(nonce, 16, 128)
    if type(expires_at) is not int or not 0 < expires_at < 2 ** 63:
        _deny()
    if type(params) is not dict:
        _deny()
    _validate_json(params)
    body = dict(version=1, account_id=account_id, session_id=session_id,
                method=method, params=params, nonce=nonce, expires_at=expires_at)
    try:
        encoded = json.dumps(body, sort_keys=True, ensure_ascii=True,
                             separators=(',', ':'), allow_nan=False).encode('ascii')
    except (ValueError, TypeError, OverflowError, RecursionError):
        _deny()
    if len(encoded) > _MAX_JSON_BYTES:
        _deny()
    return encoded


def make_authorization(secret, account_id, session_id, method, params, nonce, expires_at):
    """Sign a canonical method and clean params (without AUTH_PARAM).

    ``expires_at`` is an integer Unix second, nonce is 16..128 safe ASCII
    characters. The receiver enforces current time and its maximum TTL.
    Method aliases must already have been canonicalized by the caller.
    """
    key = _secret_bytes(secret)
    encoded = _body(account_id, session_id, method, params, nonce, expires_at)
    mac = hmac.new(key, encoded, digestmod=hashlib.sha256).hexdigest()
    return dict(version=1, account_id=account_id, session_id=session_id,
                nonce=nonce, expires_at=expires_at, mac=mac)


class ExecutionGate:
    """Verify before service claim; atomically consume only before dispatch.

    ``check(..., consume=False)`` intentionally accepts a valid consumed nonce
    so an existing RPC request cache can return an earlier result. Every actual
    handler dispatch must call ``consume=True``. This is not a durable ledger.
    """

    def __init__(self, secret, account_id, session_id=None, clock=None,
                 max_ttl=120, max_nonces=4096):
        self._secret = _secret_bytes(secret, allow_disabled=True)
        self.account_id = _text(account_id, 1, 64)
        if session_id is None:
            # No time/PID fallback: missing secure entropy must fail closed.
            session_id = binascii.hexlify(os.urandom(32)).decode('ascii')
        self.session_id = _text(session_id, 16, 128)
        if type(max_ttl) is not int or not 0 < max_ttl <= 120:
            _deny()
        if type(max_nonces) is not int or not 0 < max_nonces <= 4096:
            _deny()
        self.max_ttl, self.max_nonces = max_ttl, max_nonces
        self._clock = clock or time.time
        self._nonces = {}
        self._lock = threading.Lock()

    def metadata(self):
        """Return public session/capability information; never key material."""
        return dict(account_id=self.account_id, session_id=self.session_id,
                    auth_scheme='hmac-sha256-v1', auth_enabled=self._secret is not None,
                    max_ttl=self.max_ttl, max_nonces=self.max_nonces)

    def check(self, method, params, consume=False):
        """Return an independent clean-params copy, or reject generically.

        Authentication covers the full canonical method, account, boot session,
        parameters, nonce and expiry. ``consume`` must be a literal bool.
        """
        if self._secret is None or type(consume) is not bool or type(params) is not dict:
            _deny()
        auth = params.get(AUTH_PARAM)
        if type(auth) is not dict or frozenset(auth) != _AUTH_KEYS:
            _deny()
        auth = dict(auth)
        if type(auth['version']) is not int or auth['version'] != 1:
            _deny()
        if auth['account_id'] != self.account_id or auth['session_id'] != self.session_id:
            _deny()
        clean = dict(params)
        del clean[AUTH_PARAM]
        encoded = _body(auth['account_id'], auth['session_id'], method, clean,
                        auth['nonce'], auth['expires_at'])
        mac = auth['mac']
        if type(mac) is not str or len(mac) != 64 or any(c not in '0123456789abcdef' for c in mac):
            _deny()
        expected = hmac.new(self._secret, encoded, digestmod=hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, mac):
            _deny()
        # Freeze exactly the authenticated JSON, not caller-owned nested data.
        frozen = json.loads(encoded.decode('ascii'))['params']
        with self._lock:
            now = self._clock()
            if type(now) not in (int, float) or not 0 < auth['expires_at'] - now <= self.max_ttl:
                _deny()
            if consume:
                self._nonces = dict((n, expiry) for n, expiry in self._nonces.items()
                                    if expiry > now)
                if auth['nonce'] in self._nonces or len(self._nonces) >= self.max_nonces:
                    _deny()
                # Fence before returning control to any native dispatch path.
                self._nonces[auth['nonce']] = auth['expires_at']
        return frozen
