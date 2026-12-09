"""External controller adapter for the stable QMT pipe protocol.

Constructing this object never connects. Call ``fetch_deployment`` explicitly,
then inject ``send_request`` in the existing SDK client transport seam, or use
``call`` with JSON parameters. Financial requests still belong exclusively to
the existing SharedOrderCoordinator: this adapter is not a ledger or a broker
retry policy, and it must not be exposed directly to individual strategies.
"""
import binascii
import json
import os
import time

from .pipe_auth import AUTH_PARAM, make_authorization

FAMILY = 'qmt-gate-core-pipe-v1'
REQUEST_ID_PARAM = '__qmt_gate_request_id__'
SIGNED_METHODS = frozenset(('submit_order', 'cancel_order', 'control_probe', 'prepare_history'))
EXTENDED_READ_METHODS = frozenset((
    'get_etf_info_ext', 'get_industry_info', 'get_sector_tree',
    'get_index_weight', 'get_turnover_rate', 'get_holders',
    'get_option_info', 'get_future_info', 'get_quote_extended',
    'get_history_meta', 'get_ipo_info_ext',
))
READ_METHODS = EXTENDED_READ_METHODS | frozenset((
    'ping', 'get_deployment_info', 'probe_capabilities', 'query_account_infos',
    'query_account_status', 'get_asset', 'get_positions', 'query_orders',
    'query_trades', 'get_value_by_order_id', 'get_ticks', 'get_instrument',
    'get_trading_dates', 'get_trading_calendar', 'get_market_data_ex',
    'get_market_data', 'get_stock_list_in_sector', 'get_sector_list',
    'get_divid_factors', 'get_history_trade_detail_data',
    'subscribe_whole_quote', 'unsubscribe_whole_quote', 'quote_keepalive',
    'quote_subscription_status', 'get_request_outcome',
))


class PipeControlError(RuntimeError):
    """Protocol or capability rejection; never licenses an automatic resend."""


class ExtendedReadTimeout(TimeoutError):
    def __init__(self, *, dispatched=False):
        super().__init__('QMT extended read deadline exceeded')
        self.dispatched = dispatched


class ExtendedReadUnavailable(ConnectionError):
    def __init__(self, message='QMT extended read unavailable', *, dispatched=False):
        super().__init__(message)
        self.dispatched = dispatched



def _identity(value, minimum=1, maximum=128):
    if (type(value) is not str or not minimum <= len(value) <= maximum
            or any(not (c.isascii() and (c.isalnum() or c in '_.:-')) for c in value)):
        raise PipeControlError('invalid pipe control identity')
    return value


def _copy_json(value):
    if type(value) is not dict:
        raise PipeControlError('pipe parameters must be an object')
    try:
        text = json.dumps(value, allow_nan=False, ensure_ascii=True)
        if len(text) > 65536:
            raise ValueError()
        return json.loads(text)
    except (TypeError, ValueError, OverflowError, RecursionError):
        raise PipeControlError('invalid pipe parameters') from None


def single_call_sender(transport):
    """Use exactly one pipe write and read, bypassing SDK financial retries.

    Only use a transport instance owned by this external controller. Closing a
    failed caller handle here never stops the QMT server or an event channel.
    This function itself never opens a connection.
    """
    for name in ('_client_handle', '_write', '_read_with_watchdog', '_drop_client_handle'):
        if not callable(getattr(transport, name, None)):
            raise PipeControlError('unsupported owned pipe transport')
    def send(request, timeout_seconds):
        try:
            payload = json.dumps(request, ensure_ascii=False, allow_nan=False,
                                 separators=(',', ':')).encode('utf-8')
            handle = transport._client_handle()
            transport._write(handle, payload)
            response = json.loads(transport._read_with_watchdog(handle, timeout_seconds).decode('utf-8'))
            # This one-shot path bypasses upstream send_request(). Drop a
            # crossed/invalid reply's connection here, without dispatching again.
            if type(response) is not dict or response.get('request_id') != request.get('request_id'):
                raise PipeControlError('pipe response identity mismatch; reconcile without retry')
            return response
        except BaseException:
            try:
                transport._drop_client_handle()
            except Exception:
                pass
            raise
    return send


class PipeControl:
    """Sign only canonical explicit writes; reads never receive authorization.

    ``sender(request, timeout_seconds)`` must perform at most one dispatch.
    Use ``single_call_sender(owned_transport)`` for the controlled pipe;
    passing its original send_request would retain upstream write retries.
    No network, metadata refresh or retry happens implicitly on exceptions.
    """

    def __init__(self, sender, secret, account_id, ttl=30, clock=None, timeout_seconds=4, financial_timeout_seconds=None):
        if not callable(sender):
            raise PipeControlError('one-shot sender required')
        if type(ttl) is not int or not 1 <= ttl <= 120:
            raise PipeControlError('invalid authorization lifetime')
        if type(timeout_seconds) not in (int, float) or not 0 < timeout_seconds <= 120:
            raise PipeControlError('invalid pipe timeout')
        # submit/cancel replies wait for the broker counter's acknowledgement inside the core
        # (order_settle_timeout_seconds), so their reply deadline must exceed that window.
        if financial_timeout_seconds is None:
            financial_timeout_seconds = timeout_seconds
        if type(financial_timeout_seconds) not in (int, float) or not timeout_seconds <= financial_timeout_seconds <= 120:
            raise PipeControlError('invalid financial pipe timeout')
        self.financial_timeout_seconds = financial_timeout_seconds
        self.account_id = _identity(account_id, maximum=64)
        # A keyless observer remains useful and must never acquire writes.
        if secret is not None:
            make_authorization(secret, self.account_id, 'validation-session-only',
                               'control_probe', {}, 'validation-nonce-only', 1)
        self._secret, self._sender = secret, sender
        self.ttl, self.timeout_seconds = ttl, timeout_seconds
        self._clock = clock or time.time
        self._deployment = None

    def bind_deployment(self, info):
        """Explicitly bind trusted-path deployment metadata; never auto-rebind.

        A changed boot session requires caller-led reconciliation before this
        method is used again. Metadata is not a cryptographic server identity.
        """
        if (type(info) is not dict or info.get('bridge_family') != FAMILY
                or type(info.get('core_protocol')) is not int or info['core_protocol'] != 1
                or info.get('native_sdk_enabled') is not False
                or info.get('business_in_qmt') is not False):
            raise PipeControlError('unexpected stable bridge deployment')
        authorization = info.get('execution_authorization')
        if (type(authorization) is not dict
                or authorization.get('account_id') != self.account_id
                or authorization.get('auth_scheme') != 'hmac-sha256-v1'
                or type(authorization.get('auth_enabled')) is not bool
                or type(authorization.get('max_ttl')) is not int
                or not 1 <= authorization['max_ttl'] <= 120):
            raise PipeControlError('unexpected execution authorization metadata')
        if 'account_id' in info and info['account_id'] != self.account_id:
            raise PipeControlError('deployment account mismatch')
        session = _identity(authorization.get('session_id'), minimum=16)
        self._deployment = dict(session_id=session, auth_enabled=authorization['auth_enabled'],
                                max_ttl=authorization['max_ttl'])
        return dict(self._deployment)

    def fetch_deployment(self):
        """Perform exactly one explicit read and bind its validated metadata."""
        info = self.call('get_deployment_info')
        self.bind_deployment(info)
        return info

    def send_request(self, request, timeout_seconds):
        """SDK-compatible transport seam, with no automatic retry of any kind."""
        if type(request) is not dict or set(request) - {
            'schema_version', 'request_id', 'account_id', 'method', 'params', 'timeout_seconds',
                'ttl_seconds'}:
            raise PipeControlError('unexpected pipe envelope')
        if (type(request.get('schema_version')) is not int or request['schema_version'] != 1
                or request.get('account_id') != self.account_id):
            raise PipeControlError('pipe envelope identity mismatch')
        rid = _identity(request.get('request_id'))
        method = request.get('method')
        if type(method) is not str or method not in READ_METHODS | SIGNED_METHODS:
            raise PipeControlError('unsupported canonical pipe method')
        params = _copy_json(request.get('params', {}))
        if AUTH_PARAM in params or REQUEST_ID_PARAM in params:
            raise PipeControlError('controller owns pipe authorization')
        for field in ('account_id', 'accountID', 'acct_id'):
            if field in params and params[field] != self.account_id:
                raise PipeControlError('parameter account mismatch')
        if type(timeout_seconds) not in (int, float) or not 0 < timeout_seconds <= 120:
            raise PipeControlError('invalid pipe timeout')
        if method in SIGNED_METHODS:
            deployment = self._deployment
            if self._secret is None or deployment is None or not deployment['auth_enabled']:
                raise PipeControlError('explicit authorized deployment binding required')
            now = self._clock()
            if type(now) not in (int, float) or not 0 < now < 2 ** 53:
                raise PipeControlError('invalid controller clock')
            ttl = min(self.ttl, deployment['max_ttl'])
            nonce = binascii.hexlify(os.urandom(32)).decode('ascii')
            params[REQUEST_ID_PARAM] = rid
            params[AUTH_PARAM] = make_authorization(
                self._secret, self.account_id, deployment['session_id'], method,
                params, nonce, int(now) + ttl)
        outgoing = dict(schema_version=1, request_id=rid, account_id=self.account_id,
                        method=method, params=params, timeout_seconds=timeout_seconds)
        if 'ttl_seconds' in request:
            if type(request['ttl_seconds']) is not int or not 1 <= request['ttl_seconds'] <= 120:
                raise PipeControlError('invalid pipe response lifetime')
            outgoing['ttl_seconds'] = request['ttl_seconds']
        response = self._sender(outgoing, timeout_seconds)  # exactly once
        if (type(response) is not dict or type(response.get('schema_version')) is not int
                or response['schema_version'] != 1 or response.get('request_id') != rid
                or response.get('account_id') != self.account_id or response.get('method') != method
                or type(response.get('ok')) is not bool):
            raise PipeControlError('pipe response identity mismatch; reconcile without retry')
        return response

    def call(self, method, params=None, request_id=None):
        """Simple JSON interface; financial calls require a durable caller ID.

        Only the central coordinator may use submit/cancel. control_probe is an
        authenticated nonfinancial startup test. A refused/unknown call is never
        retried here, even after explicit later metadata refresh.
        """
        if method in ('submit_order', 'cancel_order') and request_id is None:
            raise PipeControlError('coordinator-owned durable request identity required')
        if request_id is None:
            request_id = binascii.hexlify(os.urandom(16)).decode('ascii')
        response = self.send_request(dict(schema_version=1, request_id=request_id,
                    account_id=self.account_id, method=method, params={} if params is None else params),
                    self.financial_timeout_seconds if method in ('submit_order', 'cancel_order') else self.timeout_seconds)
        return self.read_result(method, response)

    def exchange_extended(self, method, params, deadline_mono, sender):
        if type(method) is not str or method not in EXTENDED_READ_METHODS:
            raise PipeControlError('unsupported extended read method')
        params = _copy_json({} if params is None else params)
        if AUTH_PARAM in params or REQUEST_ID_PARAM in params:
            raise PipeControlError('controller owns pipe authorization')
        for field in ('account_id', 'accountID', 'acct_id'):
            if field in params and params[field] != self.account_id:
                raise PipeControlError('parameter account mismatch')
        if params.get('account_type', 'STOCK') != 'STOCK':
            raise PipeControlError('only the configured cash-stock account is supported')
        rid = binascii.hexlify(os.urandom(16)).decode('ascii')
        request = dict(schema_version=1, request_id=rid, account_id=self.account_id,
                       method=method, params=params)
        response = sender(request, deadline_mono)
        if (type(response) is not dict or type(response.get('schema_version')) is not int
                or response['schema_version'] != 1 or response.get('request_id') != rid
                or response.get('account_id') != self.account_id or response.get('method') != method
                or type(response.get('ok')) is not bool):
            raise PipeControlError('pipe response identity mismatch; reconcile without retry')
        return response

    @staticmethod
    def read_result(method, response):
        if not response['ok']:
            error = response.get('error')
            if method in EXTENDED_READ_METHODS and isinstance(error, str):
                from .readonly_bsm import QmtReadInputError, QmtReadUnsupported

                error_type, _, detail = error.partition(':')
                if error_type == 'QmtReadUnsupported':
                    raise QmtReadUnsupported('QMT read capability is not supported')
                if error_type == 'QmtReadInputError':
                    message = detail.strip()
                    if message not in ('option price outside no-arbitrage bounds',
                                       'rounded price does not identify a finite positive IV',
                                       'is_his is unsupported for expiry-month queries'):
                        message = 'QMT rejected the read parameters'
                    raise QmtReadInputError(message)
                if error_type == 'RequestExpired':
                    raise ExtendedReadTimeout()
                if error == 'RuntimeError: QMT could not produce a positive IV':
                    raise PipeControlError('QMT could not produce a positive IV')
            raise PipeControlError('pipe request rejected; do not infer a safe resend')
        return response.get('data')
