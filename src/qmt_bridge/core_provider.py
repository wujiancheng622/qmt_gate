"""Explicit, opt-in .65 core provider. Importing/constructing performs no I/O.

Not installed into QMTService automatically. The shared coordinator remains
the only order authority. Call start for reads/events, then explicitly arm
writes after controller-led reconciliation. A boot/day change latches writes
closed; construct a new provider only after reconciling outstanding intents.
"""
from __future__ import annotations

from datetime import datetime
import calendar
import math
from numbers import Real
import threading
from zoneinfo import ZoneInfo

from .core_broker import CoreRpcClient
from .pipe_control import PipeControl, PipeControlError, READ_METHODS, single_call_sender

SOURCE_COMMIT = "0aca9d5ac15f5cce3a44e24e6acd0bb100aaae77"
SDK_VERSION = "0.3.65"
EXEC_TOPICS = ("exec:order", "exec:trade", "exec:order_error", "exec:cancel_error")


def _day():
    return datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")


def validate_current_minute_read(params, day):
    """Keep current-minute reads bounded; never infer an earlier history start."""
    count = params.get("count")
    if params.get("period") != "1m" or type(count) is not int or not 1 <= count <= 10:
        raise PipeControlError("current 1m reads require count between 1 and 10")
    if "stock_list" in params:
        codes = params["stock_list"]
        if (type(codes) is not list or not 1 <= len(codes) <= 10
                or any(type(code) is not str or not code.strip() for code in codes)):
            raise PipeControlError("current minute reads require between 1 and 10 explicit codes")
    for name in ("start_time", "end_time"):
        value = params.get(name, "")
        text = "" if value is None else value
        if (type(text) is not str or len(text) not in (0, 8, 14)
                or text and (not text.isascii() or not text.isdigit() or text[:8] != day)):
            raise PipeControlError("minute range must stay within the current Shanghai day")
        if text:
            try:
                datetime.strptime(text, "%Y%m%d" if len(text) == 8 else "%Y%m%d%H%M%S")
            except ValueError:
                raise PipeControlError("invalid current minute boundary") from None
    start, end = params.get("start_time") or "", params.get("end_time") or ""
    if start and end and start.ljust(14, "0") > (end + "235959" if len(end) == 8 else end):
        raise PipeControlError("minute window is reversed")
    return params


def _single_factor_day(params, today):
    start, end = params.get("start_time"), params.get("end_time")
    if (type(start) is not str or len(start) != 8 or not start.isascii()
            or not start.isdigit() or start != end or start > today):
        raise PipeControlError("factor reads require one explicit identical YYYYMMDD date")
    try:
        datetime.strptime(start, "%Y%m%d")
    except ValueError:
        raise PipeControlError("invalid single factor date") from None


def validate_research_read(params, today):
    """One explicit read window; this function never chunks or prepares data."""
    p = dict(params)
    period, count, codes = p.get("period"), p.get("count"), p.get("stock_list")
    if period not in ("1d", "1m", "5m"):
        raise PipeControlError("research reads support only1d/1m/5m")
    if type(count) is not int or count not in (-1,) and not 1 <= count <= 5000:
        raise PipeControlError("research count must be -1 or1..5000")
    if (type(codes) is not list or not 1 <= len(codes) <= 4
            or any(type(c) is not str or not c.isascii() or len(c) != 9
                   or not c[:6].isdigit() or c[6:] not in (".SH", ".SZ") for c in codes)):
        raise PipeControlError("research reads require1..4 explicit SH/SZ securities")
    if p.get("dividend_type", "none") not in ("none", "front", "back", "front_ratio", "back_ratio"):
        raise PipeControlError("unsupported research adjustment mode")
    if p.get("download") not in (None, False):
        raise PipeControlError("research reads cannot download data")
    bounds = []
    for name in ("start_time", "end_time"):
        value = p.get(name)
        if type(value) is not str or not value.isascii() or not value.isdigit() or len(value) not in (8, 14):
            raise PipeControlError("research requires explicit valid start and end")
        try:
            bounds.append(datetime.strptime(value, "%Y%m%d" if len(value) == 8 else "%Y%m%d%H%M%S"))
        except ValueError:
            raise PipeControlError("invalid research date") from None
    first, last = bounds
    if last.date() < first.date() or (p["end_time"]+"235959" if len(p["end_time"])==8 else p["end_time"]) < p["start_time"].ljust(14,"0"):
        raise PipeControlError("research window is reversed")
    current = datetime.strptime(today, "%Y%m%d").date()
    if last.date() > current:
        raise PipeControlError("future research windows are unavailable")
    if period == "1d":
        if (last.date()-first.date()).days > 3660:
            raise PipeControlError("split daily research windows larger than3660days externally")
    else:
        month_index = current.year*12+current.month-1-6
        year, month0 = divmod(month_index, 12)
        earliest = current.replace(year=year, month=month0+1,
            day=min(current.day,calendar.monthrange(year,month0+1)[1]))
        if first.date() < earliest or (last.date()-first.date()).days > 7:
            raise PipeControlError("minute research requires last six calendar months and at most7day windows")
    p["fill_data"], p["subscribe"] = False, False
    return p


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
        research = self._provider.research_readonly
        if research and method in ("get_market_data_ex", "get_market_data"):
            p = validate_research_read(p, self._provider._day_clock())
        if method == "get_divid_factors":
            _single_factor_day(p, self._provider._day_clock())
        if not research and method in ("get_market_data_ex", "get_market_data") and p.get("period") == "1m":
            if self._provider._day_clock() != self.trade_day:
                raise PipeControlError("minute provider day changed; create a reconciled reader")
            validate_current_minute_read(p, self.trade_day)
            if p.get("fill_data") is not False:
                raise PipeControlError("minute padding is disabled; pass fill_data=False")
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
    """Daily/current-minute mapping without SDK heal/download fallback.

    Count bounds the answer, not QMT ContextInfo's internal cache/subscription
    fetch. Native bar subscriptions are owned by the running QMT strategy;
    closing this provider only closes its RPC and execution-event resources.
    """
    def __init__(self, data, provider):
        self._data, self._provider = data, provider

    def get_market_data_ex(self, **kwargs):
        research = self._provider.research_readonly
        if research:
            kwargs = validate_research_read(kwargs, self._provider._day_clock())
        minute = kwargs.get("period", "1d") == "1m"
        if minute and not research:
            validate_current_minute_read(kwargs, self._provider._day_clock())
            if kwargs.get("fill_data") is not False:
                raise PipeControlError("minute padding is disabled; pass fill_data=False")
        elif not research and kwargs.get("period", "1d") != "1d":
            raise PipeControlError("only daily or bounded current 1m bars are enabled")
        for key in ("heal", "use_formula", "backfill_pre_close", "resynth_ongoing_multiday"):
            if kwargs.get(key, False) is not False:
                raise PipeControlError("implicit data modification is disabled")
            kwargs[key] = False
        result = self._data.get_market_data_ex(**kwargs)
        if (minute or research) and isinstance(result, dict):
            for frame in result.values():
                limit = 5000 if kwargs["count"] == -1 else kwargs["count"]
                if not hasattr(frame, "iterrows") or len(frame) > limit:
                    raise PipeControlError("minute response has an invalid shape or exceeds count")
                for index, row in frame.iterrows():
                    value = row.get("stime", row.get("time", index))
                    if hasattr(index, "strftime"):
                        observed = index.strftime("%Y%m%d")
                    elif type(value) is str and len(value) in (8, 14) and value.isdigit():
                        observed = value[:8]
                    elif (isinstance(value, Real) and not isinstance(value, bool)
                          and math.isfinite(value) and value >= 10**9):
                        seconds = value / 1000 if value >= 10**12 else value
                        observed = datetime.fromtimestamp(seconds, ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
                    else:
                        raise PipeControlError("minute response lacks a native date")
                    if research:
                        if not kwargs["start_time"][:8] <= observed <= kwargs["end_time"][:8]:
                            raise PipeControlError("research response contains another window")
                        # Native minute labels have second precision. Check
                        # explicit intraday endpoints in addition to the day.
                        if kwargs["period"] != "1d":
                            if hasattr(index, "strftime"):
                                label = index.strftime("%Y%m%d%H%M%S")
                            elif type(index) is str and len(index) == 14 and index.isdigit():
                                label = index
                            elif isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value) and value >= 10**9:
                                label = datetime.fromtimestamp(value/1000 if value>=10**12 else value,ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d%H%M%S")
                            else:
                                raise PipeControlError("research minute response lacks exact native time")
                            if not kwargs["start_time"].ljust(14,"0") <= label <= (kwargs["end_time"]+"235959" if len(kwargs["end_time"])==8 else kwargs["end_time"]):
                                raise PipeControlError("research minute response exceeds exact endpoints")
                    elif observed != self._provider._day_clock():
                        raise PipeControlError("minute response contains another day")
        return result

    def get_divid_factors(self, stock_code, start_time="", end_time=""):
        _single_factor_day(dict(start_time=start_time, end_time=end_time), self._provider._day_clock())
        result = self._data.get_divid_factors(stock_code, start_time, end_time)
        if not hasattr(result, "index"):
            raise PipeControlError("single-date factor response has an invalid shape")
        for value in result.index:
            observed = value.strftime("%Y%m%d") if hasattr(value, "strftime") else str(value)
            if observed != start_time:
                raise PipeControlError("factor response contains another date")
        return result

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
                 trade_day, pipe_name, secret=None, day_clock=None, research_readonly=False):
        if type(research_readonly) is not bool or research_readonly and secret is not None:
            raise PipeControlError("explicit research mode must be keyless")
        if sdk_version != SDK_VERSION:
            raise PipeControlError("reviewed .65 SDK required")
        if type(pipe_name) is not str or not pipe_name.strip():
            raise ValueError("explicit pipe name required")
        self._account_id, self._trade_day, self._pipe_name = account_id, trade_day, pipe_name
        self._research_readonly = research_readonly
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
        self.xtdata = _DailyData(sdk.BigQmtXtData(_CoreClient(self, readonly=True)), self)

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
    def research_readonly(self):
        return self._research_readonly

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
            if self.research_readonly:
                raise PipeControlError("research provider cannot arm financial methods")
            self._assert_open()
            stamp = self._check_deployment()
            if self._latched or not self._has_key or not stamp["auth_enabled"] or not self.events_ready():
                raise PipeControlError("writes require key, stable deployment and live event pipe")
            self._armed = True

    def _assert_writes(self):
        if self.research_readonly or not self._armed or self._latched:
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


def create_core_provider(*, account_id, trade_day, pipe_name, secret=None, research_readonly=False):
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
                        pipe_name=pipe_name, secret=secret, research_readonly=research_readonly)
