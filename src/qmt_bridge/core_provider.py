"""Explicit, opt-in .65 core provider. Importing/constructing performs no I/O.

Not installed into QMTService automatically. The shared coordinator remains
the only order authority. Call start for reads/events, then explicitly arm
writes after controller-led reconciliation. A boot/day change latches writes
closed; construct a new provider only after reconciling outstanding intents.
"""
from __future__ import annotations

from datetime import datetime
import threading
from zoneinfo import ZoneInfo

from .core_broker import CoreRpcClient
from .pipe_control import PipeControl, PipeControlError, READ_METHODS, single_call_sender

SOURCE_COMMIT = "0aca9d5ac15f5cce3a44e24e6acd0bb100aaae77"
SDK_VERSION = "0.3.65"
EXEC_TOPICS = ("exec:order", "exec:trade", "exec:order_error", "exec:cancel_error")


def _day():
    return datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")


class _CoreClient(CoreRpcClient):
    """SDK normalization seam with explicit pipe selection and no retries."""
    transport_name = "pipe"
    _redis_explicit = False
    local_cache_config = {"enabled": False}

    def __init__(self, provider, *, readonly=False):
        super().__init__(provider._control, provider.account_id, provider.trade_day,
                         restore=provider._sdk._restore_jsonable)
        self._provider, self._readonly = provider, readonly
        self.pipe_config = {"pipe_name": provider.pipe_name}

    def call(self, method, params=None, *, account_id=None, timeout_seconds=None,
             use_formula=False):
        if timeout_seconds is not None and timeout_seconds != self._control.timeout_seconds:
            raise PipeControlError("provider uses its explicit bounded RPC timeout")
        if use_formula is not False:
            raise PipeControlError("formula routing is disabled")
        if params is not None and type(params) is not dict:
            raise ValueError("SDK parameters must be an object")
        p = dict(params or {})
        if method == "get_instrument_detail":
            method = "get_instrument"
            p = {"stock_code": p.pop("code"), **p}
        elif method == "get_full_tick":
            # Keep the provider deliberately narrow until this SDK path is
            # explicitly integrated; no implicit market-wide fallback.
            raise PipeControlError("tick SDK route is outside this provider slice")
        financial = method in ("order_stock", "submit_order", "cancel_order_stock_sysid", "cancel_order")
        if self._readonly and (financial or method not in READ_METHODS):
            raise PipeControlError("read-only SDK client")
        with self._provider._lock:
            try:
                self._provider._assert_open()
                if not self._provider._started:
                    raise PipeControlError("provider has not started and verified deployment")
                if financial:
                    self._provider._assert_writes()
            except Exception as exc:
                # Only this local preflight is before the financial sender.
                # Never classify exceptions from super().call as unsent.
                ids = [p[k] for k in ("order_sys_id", "order_sysid", "order_id") if k in p]
                local_identity = (ids and all(type(v) is str and v and v == ids[0] for v in ids)
                    and account_id in (None, self.account_id)
                    and all(p[k] == self.account_id for k in ("account_id", "accountID", "acct_id") if k in p))
                if method in ("cancel_order_stock_sysid", "cancel_order") and local_identity:
                    from .cancel_dispatch import CancelNotDispatched
                    raise CancelNotDispatched(account_id=self.account_id, trade_day=self.trade_day,
                                              order_id=ids[0], reason=str(exc)) from exc
                raise
            try:
                return super().call(method, p, account_id=account_id)
            except BaseException:
                if financial:
                    self._provider._armed = False
                raise


class _DailyData:
    """Reviewed SDK daily mapping, without cache/heal/formula/synthetic bars."""
    def __init__(self, data):
        self._data = data

    def get_market_data_ex(self, **kwargs):
        if kwargs.get("period", "1d") != "1d":
            raise PipeControlError("only daily bars are enabled in this provider slice")
        for key in ("heal", "use_formula", "backfill_pre_close", "resynth_ongoing_multiday"):
            if kwargs.get(key, False) is not False:
                raise PipeControlError("implicit data modification is disabled")
            kwargs[key] = False
        return self._data.get_market_data_ex(**kwargs)

    def get_instrument_detail(self, stock_code):
        return self._data.get_instrument_detail(stock_code)

    def get_trading_dates(self, market, start_time, end_time, count=-1):
        return self._data.get_trading_dates(market, start_time, end_time, count)

    def get_stock_list_in_sector(self, sector_name):
        return self._data.get_stock_list_in_sector(sector_name)

    def get_sector_list(self):
        return self._data.get_sector_list(allow_fallback=False)


class CoreProvider:
    """Own one RPC transport and one explicit execution-event subscription.

    ``sdk``, ``transport`` and ``event_channel`` must be freshly owned instances
    created by the explicit factory or injected disconnected test doubles. No
    SDK start/connect/subscribe is called: those paths may auto-sync or select
    another transport. Native events still use the original SDK dispatcher.

    Callbacks are hints, never trusted receipts for ledger admission. They have
    no authenticated boot identity. Consumers must use the normal coordinator's
    full native query/receipt validation; missing native fields remain missing.
    """
    def __init__(self, *, sdk, sdk_version, transport, event_channel, account_id,
                 trade_day, pipe_name, secret=None, day_clock=None):
        if sdk_version != SDK_VERSION:
            raise PipeControlError("reviewed .65 SDK required")
        if type(pipe_name) is not str or not pipe_name.strip():
            raise ValueError("explicit pipe name required")
        self._account_id, self._trade_day, self._pipe_name = account_id, trade_day, pipe_name
        self._sdk, self._transport, self._channel = sdk, transport, event_channel
        self._day_clock = day_clock or _day
        self._lock = threading.RLock()
        self._control = PipeControl(single_call_sender(transport), secret, account_id)
        self._has_key = secret is not None
        self._closed = self._started = self._armed = False
        self._cleanup_complete = False
        self._latched = False
        self._session = None
        self.last_event_evidence = None
        config = {"transport": "pipe", "redis_enabled": False,
                  "pipe": {"pipe_name": pipe_name}, "local_cache_enabled": False,
                  "account_cache_fallback": False, "formula_server": {"enabled": False}}
        self.trader = sdk.BigQmtXtTrader(account_id=account_id, redis_config=config)
        self.trader.client = _CoreClient(self)
        self.account = sdk.StockAccount(account_id, "STOCK")
        self.xtdata = _DailyData(sdk.BigQmtXtData(_CoreClient(self, readonly=True)))

    @property
    def account_id(self):
        return self._account_id

    @property
    def trade_day(self):
        return self._trade_day

    @property
    def pipe_name(self):
        return self._pipe_name

    def _assert_open(self):
        if self._closed:
            raise PipeControlError("provider is closed")

    def _check_deployment(self):
        self._assert_open()
        info = self._control.call("get_deployment_info")
        if (not isinstance(info, dict) or info.get("source_commit") != SOURCE_COMMIT
                or info.get("version") != SDK_VERSION):
            self._latched, self._armed = True, False
            raise PipeControlError("core source/version mismatch")
        # Validate on a keyless candidate first: never rebind a live signing
        # controller to a changed boot before reconciliation.
        candidate = PipeControl(lambda *_: None, None, self.account_id)
        try:
            stamp = candidate.bind_deployment(info)
        except Exception:
            self._latched, self._armed = True, False
            raise
        if ((self._session is not None and stamp["session_id"] != self._session)
                or self._day_clock() != self.trade_day):
            self._latched, self._armed = True, False
            raise PipeControlError("boot/day changed; reconcile before new provider")
        if self._session is None:
            self._control.bind_deployment(info)
            self._session = stamp["session_id"]
        return stamp

    def events_ready(self):
        channel = self._channel
        handle = getattr(channel, "_client_handle", None)
        handle = getattr(handle, "value", handle)
        thread = getattr(channel, "_sub_thread", None)
        stopped = getattr(channel, "_subscriber_stop", None)
        return (self._started and not self._closed
                and getattr(channel, "_running", False) is True
                and type(handle) is int and handle > 0
                and handle not in (2 ** 32 - 1, 2 ** 64 - 1)
                and thread is not None and thread.is_alive()
                and stopped is not None and not stopped.is_set()
                and channel.active_subscribers() == 1)

    def start(self, callback):
        with self._lock:
            self._assert_open()
            if self._started:
                raise PipeControlError("provider already started")
            try:
                self._check_deployment()
                self.trader.register_callback(callback)
                self._started = True
                self._channel.start_subscriber(EXEC_TOPICS, self._on_event)
            except BaseException:
                self.stop()
                raise

    def _on_event(self, topic, raw):
        if self._closed:
            return
        if (topic not in EXEC_TOPICS or type(raw) is not dict
                or raw.get("account_id") != self.account_id
                or raw.get("event_type") != topic.split(":", 1)[1]):
            self._latched, self._armed = True, False
            raise PipeControlError("execution event identity mismatch")
        source = raw.get("_native_source")
        if source is not None and type(source) is not dict:
            self._latched, self._armed = True, False
            raise PipeControlError("invalid native event source")
        source = source or {}
        native_account = source.get("m_strAccountID")
        dates = [source[key] for key in ("m_strInsertDate", "m_strTradeDate") if key in source]
        dates.extend(raw[key] for key in ("trade_date", "order_date", "date") if key in raw)
        try:
            if native_account is not None and str(native_account) != self.account_id:
                raise ValueError("native account mismatch")
            for date in dates:
                text = str(date)
                datetime.strptime(text, "%Y%m%d")
                if text != self.trade_day:
                    raise ValueError("native event day mismatch")
            for key in ("order_time", "traded_time"):
                value = raw.get(key)
                # Unix timestamps are independent date evidence; HHMMSS values
                # do not identify a date and are deliberately not filled in.
                if type(value) in (int, float) and value >= 10 ** 9:
                    seconds = value / 1000 if value >= 10 ** 12 else value
                    if datetime.fromtimestamp(seconds, ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d") != self.trade_day:
                        raise ValueError("event timestamp day mismatch")
        except (ValueError, OverflowError, OSError):
            self._latched, self._armed = True, False
            raise PipeControlError("native event account/day mismatch") from None
        self.last_event_evidence = {
            "role": "hint_only", "native_account_observed": native_account is not None,
            "native_date_observed": any(k in source for k in ("m_strInsertDate", "m_strTradeDate")),
            "boot_authenticated": False,
        }
        # _on_push_exec_event merely invokes this method inside a catch-all;
        # call the dispatcher once so normalization is identical and errors
        # are not silently swallowed by that upstream wrapper.
        self.trader._dispatch_event(raw)

    def arm_writes(self):
        """Root controller only, after its own pending-intent reconciliation."""
        with self._lock:
            self._assert_open()
            stamp = self._check_deployment()
            if self._latched or not self._has_key or not stamp["auth_enabled"] or not self.events_ready():
                raise PipeControlError("writes require key, stable deployment and live event pipe")
            self._armed = True

    def _assert_writes(self):
        if not self._armed or self._latched:
            raise PipeControlError("provider writes are not armed")
        try:
            stamp = self._check_deployment()
            if not stamp["auth_enabled"]:
                raise PipeControlError("core authorization is disabled")
            if not self.events_ready():
                raise PipeControlError("event subscription unavailable")
        except BaseException:
            self._armed = False
            raise

    def stop(self):
        """Stop only owned resources; do not drain SDK async financial queues."""
        with self._lock:
            if self._cleanup_complete:
                return
            self._closed, self._armed = True, False
        try:
            self._channel.stop()
            if self._channel.active_subscribers():
                raise PipeControlError("owned event subscriber has not stopped")
        finally:
            self._transport.stop()
        self._cleanup_complete = True


def create_core_provider(*, account_id, trade_day, pipe_name, secret=None):
    """Explicit opt-in; never called by the legacy QMTService default path."""
    import bigqmt_signal_trader as package
    from bigqmt_signal_trader import xtquant_compat as sdk
    from bigqmt_signal_trader.transports.pipe_transport import NamedPipeTransport
    from bigqmt_signal_trader.transports.pipe_push_channel import PipeQuotePushChannel, pipe_events_path

    if package.__version__ != SDK_VERSION:
        raise PipeControlError("reviewed .65 SDK required")
    return CoreProvider(sdk=sdk, sdk_version=package.__version__,
                        transport=NamedPipeTransport(account_id=account_id, pipe_name=pipe_name),
                        event_channel=PipeQuotePushChannel(connect_address=pipe_events_path(pipe_name, account_id)),
                        account_id=account_id, trade_day=trade_day,
                        pipe_name=pipe_name, secret=secret)
