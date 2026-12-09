"""Controlled core provider; business SDK0.3.71, pipe transport0.3.78.

Not installed into QMTService automatically. The shared coordinator remains
the only order authority. Call start for reads/events, then explicitly arm
writes after controller-led reconciliation. A boot/day change latches writes
closed; construct a new provider only after reconciling outstanding intents.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import threading
import time
import uuid
from zoneinfo import ZoneInfo

from .bar_queries import (BarReadLimits, validate_bar_read, validate_core_bar_read,
                          plan_bar_reads, merge_bar_frames, validate_bar_result)
from .core_broker import CancelStillWorking, CoreRpcClient
from .cancel_dispatch import eligible_timeout_cancel
from .pipe_control import (
    EXTENDED_READ_METHODS, READ_METHODS, ExtendedReadTimeout, ExtendedReadUnavailable,
    PipeControl, PipeControlError, single_call_sender,
)

SOURCE_COMMIT = "07642cd67612c81f5e4501085a66bb362066a6ea"
SDK_VERSION = "0.3.71"
# submit/cancel wait for the counter inside the core (order_settle_timeout_seconds=15 in the built core);
# the gateway must listen longer than that, queries keep the 4s default.
FINANCIAL_RPC_TIMEOUT_SECONDS = 20
EXEC_TOPICS = ("exec:order", "exec:trade", "exec:order_error", "exec:cancel_error")


def _day():
    return datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")


def _single_factor_day(params, today):
    """One explicit day, or no dates at all (the full native list).

    Both answer straight from QMT. A start/end range is refused: the core
    expands ranges by scanning bars and may download history while doing so.
    """
    start, end = params.get("start_time"), params.get("end_time")
    if start in (None, "") and end in (None, ""):
        return
    if (type(start) is not str or len(start) != 8 or not start.isascii()
            or not start.isdigit() or start != end or start > today):
        raise PipeControlError("factor reads require one explicit identical YYYYMMDD date")
    try:
        datetime.strptime(start, "%Y%m%d")
    except ValueError:
        raise PipeControlError("invalid single factor date") from None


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
        if method in ("get_market_data_ex", "get_market_data"):
            p = validate_core_bar_read(p, self._provider.query_limits)
        if method == "get_divid_factors":
            _single_factor_day(p, self._provider._day_clock())
        if method == "get_instrument_detail":
            # The core's get_instrument takes the SDK's own "code" parameter.
            method = "get_instrument"
        elif method == "get_full_tick":
            # The core names this RPC get_ticks; explicit codes only, no
            # whole-market tokens or type filters.
            if set(p) != {"codes"}:
                raise PipeControlError("tick reads take explicit codes only")
            method = "get_ticks"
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
            except CancelStillWorking:
                # The coordinator has already persisted CANCEL_PENDING and owns
                # the symbol lock and reservations. Keep the RPC error visible
                # without disarming unrelated orders on the simulation gateway.
                if not (self._provider._isolate_working_cancel or eligible_timeout_cancel.get()):
                    self._provider._armed = False
                raise
            except BaseException:
                if financial:
                    self._provider._armed = False
                raise


    def call_extended(self, method, params, deadline_mono, *, account_id=None):
        if type(method) is not str or method not in EXTENDED_READ_METHODS:
            raise PipeControlError("unsupported extended read method")
        if self._control.account_id != self.account_id or account_id not in (None, self.account_id):
            raise PipeControlError("immutable controller account mismatch")
        provider = self._provider
        now = time.monotonic()
        deadline = min(deadline_mono, now + self._control.timeout_seconds)
        with provider._extended_state_lock:
            if provider._extended_probe or now < provider._extended_retry_at:
                raise ExtendedReadUnavailable()
            probe = provider._extended_retry_at != 0
            if probe:
                provider._extended_probe = True
        acquired = False
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not provider._lock.acquire(timeout=remaining):
                raise ExtendedReadTimeout()
            acquired = True
            if time.monotonic() >= deadline:
                raise ExtendedReadTimeout()
            if provider._closed or not provider._started:
                raise ExtendedReadUnavailable()
            with provider._extended_state_lock:
                if not probe and (provider._extended_probe or provider._extended_retry_at):
                    raise ExtendedReadUnavailable()
            try:
                response = self._control.exchange_extended(
                    method, params, deadline, provider._extended_pipe.send)
            except (ExtendedReadTimeout, ExtendedReadUnavailable) as exc:
                if exc.dispatched or probe and isinstance(exc, ExtendedReadUnavailable):
                    with provider._extended_state_lock:
                        provider._extended_retry_at = time.monotonic() + 2
                raise
            except Exception:
                provider._extended_pipe.close()
                raise
            with provider._extended_state_lock:
                provider._extended_retry_at = 0
            return self._restore(self._control.read_result(method, response))
        finally:
            if probe:
                with provider._extended_state_lock:
                    provider._extended_probe = False
            if acquired:
                provider._lock.release()


class _CoreMarketData:
    """General market bars without SDK heal/download fallback.

    Count bounds the answer, not QMT ContextInfo's internal cache/subscription
    fetch. Native bar subscriptions are owned by the running QMT strategy;
    closing this provider only closes its RPC and execution-event resources.
    """
    def __init__(self, data, provider, client=None):
        self._data, self._provider, self._client = data, provider, client

    def get_market_data_ex(self, **kwargs):
        kwargs = self._provider.validate_bar_request(kwargs)
        for key in ("heal", "use_formula", "backfill_pre_close", "resynth_ongoing_multiday"):
            if kwargs.get(key, False) is not False:
                raise PipeControlError("implicit data modification is disabled")
            kwargs[key] = False
        limits = self._provider.query_limits
        pages = plan_bar_reads(kwargs, limits)
        frames, received = {}, 0
        for page in pages:
            result = self._data.get_market_data_ex(**page)
            validate_bar_result(result, page, limits)
            if result is None:
                return None
            for code, frame in result.items():
                received += len(frame)
                if received > limits.max_response_rows:
                    raise PipeControlError("logical market-data response exceeds its row budget")
                frames.setdefault(code, []).append(frame)
        return {code: merge_bar_frames(parts) for code, parts in frames.items()}

    def get_divid_factors(self, stock_code, start_time="", end_time=""):
        _single_factor_day(dict(start_time=start_time, end_time=end_time), self._provider._day_clock())
        result = self._data.get_divid_factors(stock_code, start_time, end_time)
        if not hasattr(result, "index"):
            raise PipeControlError("factor response has an invalid shape")
        for value in (result.index if start_time else ()):
            observed = value.strftime("%Y%m%d") if hasattr(value, "strftime") else str(value)
            if observed != start_time:
                raise PipeControlError("factor response contains another date")
        return result

    def get_instrument_detail(self, stock_code):
        return self._data.get_instrument_detail(stock_code)

    def get_trading_calendar(self, market, start_time="", end_time=""):
        # The coordinator confirms today is a session before any order.
        return self._data.get_trading_calendar(market, start_time, end_time)

    def get_full_tick(self, code_list):
        # No market-wide fallback: missing codes stay missing.
        return self._data.get_full_tick(list(code_list), market_fallback=False)

    def get_trading_dates(self, market, start_time, end_time, count=-1):
        return self._data.get_trading_dates(market, start_time, end_time, count)

    def get_stock_list_in_sector(self, sector_name):
        return self._data.get_stock_list_in_sector(sector_name)

    # Big QMT cannot enumerate sectors, but get_stock_list_in_sector answers for
    # these names (each measured to return members on 2026-10-19). Not exhaustive:
    # any other name can still be queried directly.
    KNOWN_SECTORS = (
        "沪深A股", "上证A股", "深证A股", "科创板", "创业板", "沪市基金", "深市基金", "沪深ETF",
        "沪深300", "上证50", "中证100", "中证200", "中证500", "中证800", "中证1000",
        "上证180", "上证380", "深证100", "深证成指", "创业板50", "科创50", "上证指数",
        "沪深转债", "沪深指数", "沪股通", "深股通", "沪市债券", "深市债券",
        "上证期权", "深证期权", "中金所", "沪港通", "深港通",
    )

    def get_sector_list(self, allow_fallback=False):
        return list(self.KNOWN_SECTORS)

    def call_readonly_rpc(self, method, params=None, *, deadline_mono=None):
        if type(method) is not str or method not in EXTENDED_READ_METHODS:
            raise PipeControlError("unsupported extended read method")
        client = self._client
        if client is None:
            raise ExtendedReadUnavailable()
        if deadline_mono is None:
            deadline_mono = time.monotonic() + client._control.timeout_seconds
        return client.call_extended(method, params, deadline_mono)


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
                 trade_day, pipe_name, secret=None, day_clock=None, read_only=False,
                 query_limits=None, research_readonly=None, isolate_working_cancel=False):
        # Compatibility alias from the short-lived research entry point:
        # it grants no different data scope, only read-only permission.
        if research_readonly is not None:
            if type(research_readonly) is not bool:
                raise PipeControlError("read-only permission must be boolean")
            read_only = read_only or research_readonly
        if type(read_only) is not bool or read_only and secret is not None:
            raise PipeControlError("read-only providers must be keyless")
        limits = query_limits if query_limits is not None else BarReadLimits()
        if not isinstance(limits, BarReadLimits):
            raise TypeError("query_limits must be BarReadLimits")
        native = BarReadLimits()
        for name in ("max_symbols", "max_count", "max_all_symbols",
                     "max_all_intraday_days", "max_all_daily_days"):
            if getattr(limits, name) > getattr(native, name):
                raise ValueError(f"{name} exceeds the deployed core capability")
        if sdk_version != SDK_VERSION:
            raise PipeControlError(f"reviewed business SDK {SDK_VERSION} required")
        if type(pipe_name) is not str or not pipe_name.strip():
            raise ValueError("explicit pipe name required")
        self._account_id, self._trade_day, self._pipe_name = account_id, trade_day, pipe_name
        self._read_only, self._query_limits = read_only, limits
        self._isolate_working_cancel = isolate_working_cancel
        self._sdk, self._transport, self._channel = sdk, transport, event_channel
        self._day_clock = day_clock or _day
        self._lock = threading.RLock()
        self._extended_state_lock = threading.Lock()
        self._extended_retry_at = 0
        self._extended_probe = False
        from .extended_pipe import ExtendedPipeClient

        self._extended_pipe = ExtendedPipeClient(getattr(transport, "path", None))
        self._control = PipeControl(single_call_sender(transport), secret, account_id,
                                    financial_timeout_seconds=FINANCIAL_RPC_TIMEOUT_SECONDS)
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
        # Same account id, HK Connect sub-accounts: position reads only (the core refuses them for anything else).
        self.hk_accounts = tuple((kind, sdk.StockAccount(account_id, kind)) for kind in ("HUGANGTONG", "SHENGANGTONG"))
        readonly_client = _CoreClient(self, readonly=True)
        self.xtdata = _CoreMarketData(sdk.BigQmtXtData(readonly_client), self, client=readonly_client)

    @property
    def account_id(self):
        return self._account_id

    @property
    def trade_day(self):
        return self._trade_day

    @property
    def pipe_name(self):
        return self._pipe_name

    @property
    def read_only(self):
        return self._read_only

    @property
    def research_readonly(self):
        """Compatibility permission alias; never a market query profile."""
        return self._read_only

    @property
    def query_limits(self):
        return self._query_limits

    def validate_bar_request(self, params):
        return validate_bar_read(params, self.query_limits)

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

    def prepare_history(self, stock_code, period, start_time, end_time):
        """Download history into the terminal cache; only on explicit request.

        One signed call per native window (1d: 3660 days, 1m: 7 days), no
        retry. Non-financial, so it needs the key but not armed writes.
        """
        span = {"1d": 3660, "1m": 7}.get(period)
        if span is None:
            raise NotImplementedError("the core prepares only 1d/1m history")
        if self.read_only or not self._has_key:
            raise NotImplementedError("history preparation needs the keyed core backend")
        first = datetime.strptime(start_time, "%Y%m%d").date()
        last = datetime.strptime(end_time, "%Y%m%d").date()
        if first > last or end_time > self._day_clock():
            raise ValueError("preparation dates must be ordered and not in the future")
        with self._lock:
            self._assert_open()
            if not self._started:
                raise PipeControlError("provider has not started and verified deployment")
            # Downloads outlast the 4s query timeout; use a dedicated signer.
            control = PipeControl(single_call_sender(self._transport), self._control._secret,
                                  self.account_id, timeout_seconds=60)
            control.fetch_deployment()
            while first <= last:
                stop = min(last, first + timedelta(days=span))
                control.call("prepare_history", {
                    "stock_code": stock_code, "period": period,
                    "start_time": first.strftime("%Y%m%d"), "end_time": stop.strftime("%Y%m%d"),
                }, request_id="prepare:" + uuid.uuid4().hex)
                first = stop + timedelta(days=1)

    def arm_writes(self):
        """Root controller only, after its own pending-intent reconciliation."""
        with self._lock:
            if self.read_only:
                raise PipeControlError("read-only provider cannot arm financial methods")
            self._assert_open()
            stamp = self._check_deployment()
            if self._latched or not self._has_key or not stamp["auth_enabled"] or not self.events_ready():
                raise PipeControlError("writes require key, stable deployment and live event pipe")
            self._armed = True

    def _assert_writes(self):
        if self.read_only or not self._armed or self._latched:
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
            self._extended_pipe.close()
        try:
            self._channel.stop()
            if self._channel.active_subscribers():
                raise PipeControlError("owned event subscriber has not stopped")
        finally:
            self._transport.stop()
        self._cleanup_complete = True


def create_core_provider(*, account_id, trade_day, pipe_name, secret=None, read_only=False,
                         query_limits=None, research_readonly=None, isolate_working_cancel=False):
    """Explicit opt-in; never called by the legacy QMTService default path."""
    import bigqmt_signal_trader as package
    from bigqmt_signal_trader import xtquant_compat as sdk
    from .pipe_transport import NamedPipeTransport
    from bigqmt_signal_trader.transports.pipe_push_channel import PipeQuotePushChannel, pipe_events_path

    if package.__version__ != SDK_VERSION:
        raise PipeControlError(f"reviewed business SDK {SDK_VERSION} required")
    return CoreProvider(sdk=sdk, sdk_version=package.__version__,
                        transport=NamedPipeTransport(account_id=account_id, pipe_name=pipe_name),
                        event_channel=PipeQuotePushChannel(connect_address=pipe_events_path(pipe_name, account_id)),
                        account_id=account_id, trade_day=trade_day,
                        pipe_name=pipe_name, secret=secret, read_only=read_only,
                        query_limits=query_limits, research_readonly=research_readonly,
                        isolate_working_cancel=isolate_working_cancel)
