"""Single-send gateway seam; no automatic retries on unknown broker outcomes.

The implementation accepts an injected broker adapter so offline tests exercise
the same admission and dispatch path without importing or contacting QMT.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time as civil_time
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR
import hashlib
import threading
import json
import time
import uuid
from typing import Callable
from zoneinfo import ZoneInfo

from . import corporate_actions
from .fees import fee_cents, is_bond
from .shared_account import (OPERATOR, AdmissionRejected, AccountBlocked, SharedAccountLedger,
                             SIM_CORRECTION_PREFIX, SIM_REPLACEMENT_PREFIX, rounded_broker_fee_cents, to_cents)
from ...cancel_dispatch import CancelNotDispatched, eligible_timeout_cancel


@dataclass(frozen=True)
class StrategyOrder:
    request_id: str
    stock_code: str
    volume: int
    direction: int
    limit_price: str
    fee_ceiling: str
    order_remark: str = ""
    send_price: str | None = None
    reference_price: str | None = None
    simulation_replaces: str | None = None
    simulation_corrects: str | None = None


# One order is admitted at a time: concurrent submits invalidate each other's optimistic broker-cash observation
# (10 at once: ~40% refused with "retry query"). A caller waits at most SUBMIT_GATE_WAIT_SECONDS from the moment its
# request arrived; after that it gets the ordinary durable NOT_SUBMITTED refusal (nothing sent), which every client
# already handles, and may retry under a new request_id. Unbounded queueing instead pinned every API thread and
# turned later submits into 504s that still sent afterwards.
_SUBMIT_GATE = threading.Lock()
SUBMIT_GATE_WAIT_SECONDS = 5.0
GATE_BUSY = "gateway busy with other orders; not sent, retry with a new request_id"


class SharedOrderCoordinator:
    def __init__(self, ledger: SharedAccountLedger, *, broker,
                 require_market_session: bool = True,
                 market_clock: Callable[[], datetime] | None = None,
                 fee_rule: bool | None = None, ca_cash_mode: str | None = None,
                 adopters: frozenset[str] | None = None):
        self.ledger, self.broker = ledger, broker
        self._fee_rule = fee_rule
        self._ca_cash_mode = ca_cash_mode
        self._adopters = adopters
        self.require_market_session = require_market_session
        self.market_clock = market_clock or (lambda: datetime.now(ZoneInfo("Asia/Shanghai")))

    @property
    def fee_rule(self) -> bool:
        """True: final fees come from services/fees.py instead of the counter's report."""
        if self._fee_rule is not None:
            return self._fee_rule
        from ..core.config import settings
        return bool(getattr(settings, "SHARED_ACCOUNT_FEE_RULE", True))

    @property
    def ca_cash_mode(self) -> str:
        if self._ca_cash_mode is not None:
            return self._ca_cash_mode
        from ..core.config import settings
        return getattr(settings, "SHARED_ACCOUNT_CA_CASH", "receivable")

    @property
    def adopters(self) -> frozenset[str]:
        """Strategies that may take over hand-bought holdings (Policy's page does it for the user)."""
        if self._adopters is not None:
            return self._adopters
        from ..core.config import settings
        return getattr(settings, "SHARED_ACCOUNT_ADOPTERS", frozenset({"policy"}))

    def scan_corporate_actions(self, *, only: list[str] | None = None, force: bool = False) -> list[dict]:
        """Record new dividends/bonus shares from QMT's ex-rights factors (see corporate_actions.scan)."""
        today = self.market_clock().astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
        return corporate_actions.scan(self.ledger, self.broker, today, cash_mode=self.ca_cash_mode,
                                      only=only, force=force)

    def _require_session(self) -> datetime:
        current = self.market_clock().astimezone(ZoneInfo("Asia/Shanghai"))
        clock = current.time()
        in_session = ((civil_time(9, 30) <= clock < civil_time(11, 30))
                      or (civil_time(13, 0) <= clock < civil_time(15, 0)))
        if current.weekday() >= 5 or not in_session:
            raise AccountBlocked("broker order outside verified weekday trading session")
        if clock >= civil_time(14, 57):
            # Closing call auction: the counter refuses every cancel until 15:00, so an order sent now cannot be
            # withdrawn and may stay working overnight. No strategy needs it (user's decision, 2026-10-27).
            raise AccountBlocked("new orders are refused from 14:57 (closing auction: cancels impossible)")
        day = current.strftime("%Y%m%d")
        if getattr(self, "_verified_session_day", None) != day:
            try:
                calendar = self.broker.get_trading_calendar("SH", day, day)
            except Exception as exc:
                raise AccountBlocked("exchange trading-day calendar unavailable") from exc
            if not isinstance(calendar, list) or day not in calendar:
                raise AccountBlocked("exchange calendar does not confirm this trading day")
            self._verified_session_day = day
        return current

    def _check_broker_identity_and_positions(self, *, reconcile: bool = True, scan_all: bool = True) -> list[dict]:
        """Never mistake the gateway's configured account for broker evidence.

        The current adapter returns an account ID on each position row. An empty list is a cash-only account when
        the service's own (core-verified) account is this ledger's; while the ledger still holds shares an empty
        answer is suspect, so reconciling refuses it (retryable) instead of locking the ledger over it.
        """
        if reconcile and scan_all:
            self.scan_corporate_actions()
        for attempt in range(2):
            token = self.ledger.observation_token() if reconcile else None
            rows = self.broker.get_positions()
            if not isinstance(rows, list):
                raise AccountBlocked("broker account identity unavailable from positions")
            if not rows:
                if str(getattr(self.broker, "account_id", "")) != self.ledger.broker_account:
                    raise AccountBlocked("broker account identity unavailable from positions")
                if reconcile and self.ledger.share_differences(rows):
                    raise AccountBlocked("broker reports no positions while the ledger holds shares; retry query")
            self.ledger._broker_position_rows(rows)
            if not reconcile:
                return rows
            # Bonus shares may arrive before today's scan saw their event: look those securities up first, then
            # read the broker again so the optimistic guard still covers the ledger change the scan made.
            differing = self.ledger.share_differences(rows)
            if attempt == 0 and differing and self.scan_corporate_actions(only=differing):
                continue
            self.ledger.reconcile_positions(rows, expected_token=token)
            return rows

    @staticmethod
    def _retry_observation(observe):
        # Several strategies submitting in the same second keep moving the ledger under each other's broker
        # observation (3 simultaneous sells: one lost 3 of 3 tries). Retry a few more times with a short backoff.
        for attempt in range(6):
            try:
                return observe()
            except AccountBlocked as exc:
                if "retry query" not in str(exc) or attempt == 5:
                    raise
                time.sleep(0.05 * (attempt + 1) * (1 + (hash(time.monotonic_ns()) % 3)))

    def _observe_broker_cash(self) -> None:
        """Refill buying power only at a fresh, completely idle broker boundary.

        With any local unresolved intent, incoming cash is conservative-only.
        At an idle boundary the QMT order book also must have no working order,
        including manual/external ones, before cash can rise; an outside order
        still working only keeps the observation conservative. An unreadable or
        malformed order book refuses.
        """
        token = self.ledger.observation_token()
        available = self._broker_cash_floor(getattr(self.broker.get_assets(), "cash", None))
        if self.ledger.has_pending_execution():
            self.ledger.broker_observation(available, observed_at=time.time(), expected_token=token)
            return
        observed_orders = self.broker.query_orders(False)
        if not isinstance(observed_orders, list) or any(
            not isinstance(x, dict) or type(x.get("order_status")) is not int for x in observed_orders
        ):
            raise AccountBlocked("broker order book unavailable or malformed; cash cannot be rebased")
        if any(x["order_status"] not in (53, 54, 56, 57) for x in observed_orders):
            self.ledger.broker_observation(available, observed_at=time.time(), expected_token=token)
            return
        self.ledger.broker_observation(available, observed_at=time.time(),
                                      reconciled=True, expected_token=token)

    def _market_buy_ceiling(self, security: str, current: datetime,
                            *, exact_price: Decimal | None = None, quote_snapshot: dict | None = None) -> int:
        """Validate live instrument data; never change the requested execution price."""
        detail = self.broker.get_instrument_detail(security)
        tick = self.broker.get_tick_data(security)
        if not isinstance(detail, dict) or not isinstance(tick, dict):
            raise AccountBlocked("price-band or tick data unavailable")
        suspension = detail.get("InstrumentStatus")
        # QDII instrument metadata can retain positive suspension-day counts
        # after intraday resumption. Only these two measured ETFs may use
        # current continuous-session evidence; all other securities stay unchanged.
        resumed_qdii = False
        if security in ("513100.SH", "513500.SH"):
            try:
                bid, ask = tick["bidPrice"][0], tick["askPrice"][0]
                resumed_qdii = (
                    type(tick.get("stockStatus")) is int and tick["stockStatus"] == 3
                    and type(tick.get("openInt")) in (int, float) and tick["openInt"] == 13
                    and type(bid) in (int, float) and type(ask) in (int, float)
                    and float(detail["DownStopPrice"]) <= bid <= ask <= float(detail["UpStopPrice"])
                    and bid > 0 and tick["bidVol"][0] > 0 and tick["askVol"][0] > 0
                )
            except (KeyError, TypeError, IndexError, ValueError):
                resumed_qdii = False
        if type(suspension) is int and suspension > 0 and not resumed_qdii:
            raise AccountBlocked("broker instrument is suspended from trading")
        # These fields are the supported local cash-stock adapter contract.
        # IsTrading cannot override suspension, units or the live session.
        if (not security.endswith((".SH", ".SZ"))
                or type(suspension) is not int or (suspension > 0 and not resumed_qdii)
                or type(detail.get("VolumeMultiple")) is not int or detail["VolumeMultiple"] != 1
                or type(tick.get("openInt")) not in (int, float) or tick["openInt"] != 13
                or type(tick.get("stockStatus")) is not int or tick["stockStatus"] != 3
                or detail.get("IsTrading") is not None and type(detail["IsTrading"]) is not bool):
            raise AccountBlocked("broker instrument lacks the supported continuous cash-stock evidence")
        upper = to_cents(detail.get("UpStopPrice"), round_up=True)
        if upper <= 0:
            raise AccountBlocked("positive authoritative exchange upper price required")
        if exact_price is not None:
            try:
                lower_exact = Decimal(str(detail.get("DownStopPrice")))
                upper_exact = Decimal(str(detail["UpStopPrice"]))
            except (InvalidOperation, TypeError, ValueError) as exc:
                raise AccountBlocked("fixed-price exchange band unavailable") from exc
            if (not lower_exact.is_finite() or not upper_exact.is_finite()
                    or not 0 < lower_exact <= exact_price <= upper_exact):
                raise AccountBlocked("fixed execution price outside verified exchange band")
        raw_time = tick.get("time")
        if type(raw_time) not in (int, float):
            raise AccountBlocked("tick timestamp missing")
        stamp = raw_time / 1000 if raw_time > 10**11 else raw_time
        # The session clock was sampled BEFORE requesting broker tick data.
        # A perfectly valid quote may be milliseconds newer than that sample;
        # compare with a fresh local observation taken AFTER retrieving it.
        # Keep the strict no-future/no-stale safety rule.
        age = time.time() - stamp
        if not 0 <= age <= (60 if security in ("513100.SH", "513500.SH") else 120):
            raise AccountBlocked("cannot reserve peer-price order from stale tick")
        if datetime.fromtimestamp(stamp, ZoneInfo("Asia/Shanghai")).date() != current.date():
            raise AccountBlocked("peer-price tick is from another trading date")
        quote = tick.get("lastPrice")
        if type(quote) not in (int, float) or not 0 < float(quote) <= float(detail["UpStopPrice"]):
            raise AccountBlocked("tick inconsistent with price band")
        if quote_snapshot is not None:
            quote_snapshot.update(tick_time=stamp, last=quote)
            for side in ("bid", "ask"):
                levels = tick.get(side + "Price")
                if isinstance(levels, (list, tuple)) and levels:
                    price = levels[0]
                    if type(price) in (int, float) and 0 < price <= float(detail["UpStopPrice"]):
                        quote_snapshot[side + "1"] = price
                sizes = tick.get(side + "Vol")
                if isinstance(sizes, (list, tuple)) and sizes:
                    size = sizes[0]
                    if type(size) in (int, float) and 0 <= size < float("inf"):
                        quote_snapshot[side + "1_volume"] = size
        return upper

    @staticmethod
    def _price_cents_ceiling(value: object) -> int:
        """ETF prices can have three decimals; reserve upward, send unchanged."""
        try:
            v = Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise ValueError("unusable execution price") from exc
        if not v.is_finite() or v < 0:
            raise ValueError("invalid execution price")
        return int((v * 100).to_integral_value(rounding=ROUND_CEILING))

    @staticmethod
    def _broker_cash_floor(value: object) -> int:
        try:
            raw = Decimal(str(value))
        except Exception as exc:
            raise AccountBlocked("broker cash is not numeric") from exc
        if not raw.is_finite() or raw < 0:
            raise AccountBlocked("broker cash is unavailable")
        return int((raw * 100).to_integral_value(rounding=ROUND_FLOOR))

    @staticmethod
    def _request_identity(request: StrategyOrder, remark: str) -> str:
        def number(value: object) -> str:
            try:
                result = Decimal(str(value))
            except (InvalidOperation, TypeError, ValueError) as exc:
                raise ValueError("invalid request economics") from exc
            if not result.is_finite() or result < 0:
                raise ValueError("invalid request economics")
            return format(result.normalize(), "f")

        intended = request.limit_price if request.send_price is None else request.send_price
        price, send_price = number(request.limit_price), number(intended)
        if price != send_price:
            raise ValueError("execution price must match the immutable request")
        identity = [request.stock_code, request.volume, int(request.direction),
                    price, send_price, number(request.fee_ceiling), remark]
        if request.reference_price is not None:
            try:
                reference = Decimal(request.reference_price)
            except (InvalidOperation, TypeError, ValueError) as exc:
                raise ValueError("reference_price must be a positive decimal price") from exc
            if (not reference.is_finite() or reference <= 0
                    or not -8 <= reference.adjusted() <= 11):
                raise ValueError("reference_price must be a positive decimal price between 1e-8 and 1e12 (exclusive upper bound)")
            # Preserve the existing identity for callers that omit the reference.
            identity.append(format(reference.normalize(), "f"))
        if request.simulation_replaces is not None:
            identity.append({"simulation_replaces": request.simulation_replaces})
        if request.simulation_corrects is not None:
            identity.append({"simulation_corrects": request.simulation_corrects})
        return json.dumps(identity, separators=(",", ":"))

    @staticmethod
    def _replay_response(original: dict) -> dict:
        answer = {"intent_id": original["intent_id"], "status": original["state"],
                  "sent_again": False}
        if original.get("provisional_ack"):
            answer["provisional_order_id"] = original["provisional_ack"]
        if original.get("local_rejection"):
            answer.update(status="REJECTED", submission_outcome="NOT_SUBMITTED",
                          reason=original["local_rejection"], request_id=original["request_id"])
        return answer

    def lookup_request(self, strategy: str, request: StrategyOrder) -> dict | None:
        """Authenticated idempotency lookup, permitted while writes are disabled."""
        if (not strategy or not request.request_id or not request.stock_code
                or request.direction not in (23, 24)
                or type(request.volume) is not int or request.volume <= 0):
            raise ValueError("invalid immutable request identity")
        key = hashlib.sha256(f"{strategy}:{request.request_id}".encode()).hexdigest()[:16]
        remark = request.order_remark or f"SA:{key}"
        original = self.ledger.find_request(strategy, request.request_id,
                                             self._request_identity(request, remark))
        return None if original is None else self._replay_response(original)

    def submit(self, strategy: str, request: StrategyOrder, *, arrived_at: float | None = None) -> dict:
        """Separate a provable local refusal from an uncertain broker call.

        `arrived_at` is the request's time.monotonic() on arrival; queueing before this call counts as waiting."""
        if (not strategy or not request.request_id or not request.stock_code
                or type(request.volume) is not int or request.volume <= 0
                or request.direction not in (23, 24)):
            raise ValueError("invalid shared order identity")
        if request.request_id.startswith(SIM_REPLACEMENT_PREFIX) != (request.simulation_replaces is not None):
            raise ValueError("invalid simulation replacement identity")
        if request.request_id.startswith(SIM_CORRECTION_PREFIX) != (request.simulation_corrects is not None):
            raise ValueError("invalid simulation correction identity")
        key = hashlib.sha256(f"{strategy}:{request.request_id}".encode()).hexdigest()[:16]
        remark = request.order_remark or f"SA:{key}"
        submission = self._request_identity(request, remark)
        waited = 0.0 if arrived_at is None else max(0.0, time.monotonic() - arrived_at)
        budget = SUBMIT_GATE_WAIT_SECONDS - waited
        acquired = False
        try:
            acquired = budget > 0 and _SUBMIT_GATE.acquire(timeout=budget)
            if not acquired:
                raise AccountBlocked(GATE_BUSY)
            return self._submit_once(strategy, request)
        except Exception as exc:
            # A failed pre-send READ (including TimeoutError) is not itself
            # an unknown broker order. The transactional rejection helper
            # proves whether dispatch has happened; after DISPATCHING it
            # must return the original unresolved intent, never a refusal.
            rejected = self.ledger.reject_unsubmitted(
                strategy, request.request_id, submission, intent_id=uuid.uuid4().hex,
                security=request.stock_code, side="BUY" if request.direction == 23 else "SELL",
                quantity=request.volume,
                trade_day=self.market_clock().strftime("%Y%m%d"), remark=remark,
                reason=str(exc),
            )
            if rejected.get("local_rejection"):
                raise AdmissionRejected(request.request_id, rejected["intent_id"],
                                         rejected["local_rejection"]) from exc
            # A concurrent dispatcher already crossed its durable send barrier.
            # Returning its identity is safe; claiming NOT_SUBMITTED is not.
            return self._replay_response(rejected)
        finally:
            if acquired:
                _SUBMIT_GATE.release()

    def _submit_once(self, strategy: str, request: StrategyOrder) -> dict:
        """Persist intent/reservation before invoking the broker exactly once.

        Funding ceilings are separate from exact request identity. A replay is
        a lookup even if the broker is now unavailable or the session changed.
        It never claims a stranded PREPARED intent on behalf of its first sender.
        """
        if request.direction not in (23, 24) or type(request.volume) is not int or request.volume <= 0:
            raise ValueError("valid direction and positive whole share volume required")
        # BigQMT can create multiple broker orders once volume reaches 1m.
        # Keep the first implementation below that threshold; otherwise a
        # single returned order ID could hide other working broker children.
        if request.volume >= 1_000_000:
            raise AccountBlocked("multi-child broker submission is not supported yet")
        if not strategy or not request.request_id or not request.stock_code:
            raise ValueError("stable strategy, request and stock identifiers required")
        self.ledger.release_operator()
        short_key = hashlib.sha256(f"{strategy}:{request.request_id}".encode()).hexdigest()[:16]
        remark = request.order_remark or f"SA:{short_key}"
        if len(remark) > 128:
            raise ValueError("broker remark exceeds the supported local boundary")
        submission = self._request_identity(request, remark)
        original = self.ledger.find_request(strategy, request.request_id, submission)
        if original is not None:
            return self._replay_response(original)
        if request.direction == 23:
            # Exchange lot rule for buys: whole 100-share lots; STAR-board (688/689) at least 200, any whole share above.
            star = request.stock_code.startswith(("688", "689"))
            if is_bond(request.stock_code):
                if request.volume % 10:
                    raise AccountBlocked("convertible bond buy volume must be a whole 10-bond lot")
            elif (star and request.volume < 200) or (not star and request.volume % 100):
                raise AccountBlocked("buy volume must be a whole 100-share lot (STAR board at least 200)")
        block = getattr(self.broker, "submit_block_reason", None)
        reason = block() if block is not None else None
        if reason:
            raise AccountBlocked(reason)   # becomes a durable NOT_SUBMITTED refusal in submit()
        current = self._require_session() if self.require_market_session else self.market_clock()
        replacement = request.simulation_replaces
        if replacement is not None:
            if current.time() >= civil_time(14, 55):
                raise AccountBlocked("simulation replacement cutoff passed")
            prior = self.refresh(strategy, replacement)
            if (prior["state"] != "CANCEL_PENDING" or prior.get("reason") != "BROKER_ORDER_STILL_WORKING"):
                raise AccountBlocked("original simulation cancellation is no longer verified pending")
        if request.simulation_corrects is not None:
            pair = self._correction_pair(strategy, request.simulation_corrects, current)
            expected_side = 23 if pair["side"] == "SELL" else 24
            if (request.request_id != SIM_CORRECTION_PREFIX + request.simulation_corrects
                    or request.stock_code != pair["security"] or request.direction != expected_side
                    or not 0 < request.volume <= (pair["confirmed_excess"] or 0)
                    or pair.get("correction") or self._correction_symbol_used(strategy, pair["security"])):
                raise AccountBlocked("correction no longer matches the settled excess or the symbol already traded")
        requested = self._price_cents_ceiling(request.limit_price)
        intended_send = request.limit_price if request.send_price is None else request.send_price
        send_amount = self._price_cents_ceiling(intended_send)
        quote_snapshot: dict = {}
        if send_amount == 0:
            limit = self._market_buy_ceiling(request.stock_code, current, quote_snapshot=quote_snapshot)
        else:
            if (requested <= 0
                    or Decimal(str(intended_send)) != Decimal(str(request.limit_price))):
                raise ValueError("fixed-price execution must match its funding reservation")
            limit = requested
            if self.require_market_session:
                self._market_buy_ceiling(request.stock_code, current,
                                         exact_price=Decimal(str(intended_send)), quote_snapshot=quote_snapshot)
        cap_gross = limit * request.volume
        # Conservatively reserve per-order costs, including prospective stock
        # sale taxes. This is NOT the fee actually booked on eventual fills.
        conservative_fee = int((Decimal(cap_gross) * Decimal("0.002")).to_integral_value(rounding=ROUND_CEILING))
        fees = max(to_cents(request.fee_ceiling, round_up=True), conservative_fee, 500)
        if self.fee_rule:
            # The rule's fee on the worst-case amount (+10%) must fit, or the final settlement would be refused.
            side_ = "BUY" if request.direction == 23 else "SELL"
            fees = max(fees, fee_cents(request.stock_code, side_, cap_gross) * 11 // 10 + 1)
        side = "BUY" if request.direction == 23 else "SELL"
        day = current.strftime("%Y%m%d")
        from qmt_bridge.app.schemas.models import Direction, OrderRequest
        broker_request = OrderRequest(
            stock_code=request.stock_code, volume=request.volume,
            price=float(Decimal(str(intended_send))),
            direction=Direction(request.direction), strategy_id=strategy,
            order_remark=remark,
        )
        strategy_view = self.ledger.view(strategy)
        shared = strategy_view["position_mode"] == "shared"
        with self.ledger.read_only() as db:
            registered = db.execute("SELECT position_mode,asset_type FROM instruments WHERE security=?",
                                    (request.stock_code,)).fetchone()
        if registered and registered["position_mode"] != strategy_view["position_mode"]:
            raise AccountBlocked("POSITION_MODE_CONFLICT: strategy and security modes differ")
        if shared and registered is None:
            raise AccountBlocked("SHARED_SECURITY_NOT_REGISTERED: register the security before submitting")
        kind = registered["asset_type"] if registered is not None else self.ledger._asset_type(request.stock_code)
        if shared and not self.ledger._can_own(strategy_view["asset_type"],kind):
            raise AccountBlocked("shared security does not match the strategy asset class")
        if replacement is not None and (not shared or kind not in ("ETF", "STOCK") or send_amount == 0):
            raise AccountBlocked("simulation replacement requires a shared ETF or stock limit order")
        shared_stock = shared and kind == "STOCK"
        if shared_stock:
            try:
                corporate_actions.confirm_stock_factors(
                    self.ledger, self.broker, request.stock_code, day, cash_mode=self.ca_cash_mode)
            except Exception as exc:
                raise AccountBlocked("shared stock corporate-action data unavailable; order not sent") from exc

        # Another strategy's concurrent order changes the ledger mid-observation.
        # A shared stock already verified its own factors, so it need not wait for every holding's daily scan.
        positions = self._retry_observation(
            lambda: self._check_broker_identity_and_positions(scan_all=not shared_stock))
        native = next((p for p in positions if p["stock_code"] == request.stock_code), None)
        held = native["volume"] if native else 0
        broker_sellable = None
        # Reload after reconciliation: sellability and corporate actions can have updated the strategy view.
        if side == "SELL" and strategy != OPERATOR:
            strategy_view = self.ledger.view(strategy)
        if strategy == OPERATOR:
            # Orders of no strategy (user, 2026-11-09) trade what belongs to no strategy, by the broker's numbers;
            # reserve() refuses a security a strategy holds.
            broker_sellable = native.get('can_use_volume') if native else 0
            if type(broker_sellable) is not int or (side == "SELL" and broker_sellable < request.volume):
                raise AccountBlocked("broker position/sellable evidence is not ready for sell")
        elif side == "SELL":
            owned = next((p for p in strategy_view["positions"] if p["security"] == request.stock_code), None)
            if shared:
                if owned is None or request.volume > owned["quantity"]:
                    raise AccountBlocked("strategy owned shares insufficient")
                if owned["symbol_busy"] and replacement is None:
                    raise AccountBlocked("SHARED_SYMBOL_BUSY: security has unfinished execution; not sent")
                if (native is None or native["volume"] != owned["account_quantity"]
                        or type(native.get("can_use_volume")) is not int):
                    raise AccountBlocked("broker position/sellable evidence is not ready for sell")
                if native["can_use_volume"] < request.volume:
                    raise AccountBlocked("SHARED_SELLABLE_INSUFFICIENT: shared sellable allowance insufficient")
            elif (native is None or owned is None or native["volume"] != owned["quantity"]
                  or type(native.get("can_use_volume")) is not int
                  or native["can_use_volume"] < request.volume):
                raise AccountBlocked("broker position/sellable evidence is not ready for sell")

        # A new broker observation may lower, never naively increase, the
        # conservative headroom while unknown/working orders are present.
        self._retry_observation(self._observe_broker_cash)

        proposed_id = uuid.uuid4().hex
        intent = self.ledger.reserve(
            strategy, request.request_id, request.stock_code, side, request.volume,
            limit, fees, intent_id=proposed_id, trade_day=day,
            order_remark=remark, submission=submission, broker_held=held, broker_sellable=broker_sellable,
            simulation_replaces=replacement,
        )
        if intent != proposed_id:
            return self._replay_response(self.ledger.find_request(strategy, request.request_id, submission))
        if self.require_market_session and self._require_session().strftime("%Y%m%d") != day:
            raise AccountBlocked("trading date changed before dispatch")
        cutoff = civil_time(14, 50) if replacement is not None and prior["allow_timeout_replacement"] else civil_time(14, 55)
        if (replacement is not None or request.simulation_corrects is not None) and self.market_clock().astimezone(
                ZoneInfo("Asia/Shanghai")).time() >= cutoff:
            raise AccountBlocked("simulation replacement or correction cutoff passed before dispatch")
        if not self.ledger.claim_dispatch(intent, quote_snapshot=quote_snapshot or None):
            return self._replay_response(self.ledger.intent_view(intent))
        try:
            reply = self.broker.submit_order(broker_request)
        except BaseException:
            # The call may still complete in another thread after HTTP 504.
            # The DISPATCHING/UNKNOWN reservation must remain durable.
            self.ledger.mark_unknown(intent)
            return {"intent_id":intent,"status":"UNKNOWN","sent_again":False}
        if reply is None or not str(reply).strip() or str(reply) == "0" or str(reply).startswith("-"):
            self.ledger.mark_unknown(intent)
            return {"intent_id":intent,"status":"UNKNOWN","sent_again":False}
        self.ledger.save_provisional_ack(intent, str(reply))
        return {"intent_id":intent,"status":"UNKNOWN","provisional_order_id":str(reply),
                "sent_again":False}

    def adopt_holding(self, strategy: str, security: str, quantity: int) -> bool:
        """Move a hand-bought holding to `strategy`, checked against the broker (Policy's page does this on add)."""
        if strategy not in self.adopters:
            # A strategy token proves which strategy is calling, not that the user handed it these shares.
            raise AccountBlocked("this strategy may not take over hand-bought holdings (SHARED_ACCOUNT_ADOPTERS)")
        positions = self._retry_observation(self._check_broker_identity_and_positions)
        held = next((p for p in positions if p["stock_code"] == security), {})
        return self.ledger.adopt_holding(security, strategy, quantity, held.get("volume", 0),
                                         held.get("can_use_volume", 0), "added by hand in the strategy's page")

    def shared_build_state(self, strategy: str, security: str) -> dict:
        token = self.ledger.observation_token()
        positions = self._check_broker_identity_and_positions(reconcile=False)
        orders = self.broker.query_orders(False)
        if (not isinstance(orders, list) or any(
                not isinstance(order, dict) or not order.get("stock_code")
                or type(order.get("order_status")) is not int for order in orders)):
            raise AccountBlocked("broker order state unavailable")
        state = self.ledger.shared_build_state(strategy, security, positions, token)
        state["pending"] = state["pending"] or any(
            order["stock_code"] == security and order["order_status"] not in (53, 54, 56, 57)
            for order in orders
        )
        return state

    def build_seed(self, strategy: str, security: str, requested: dict, *, receipt_id: str = "",
                   expected_cost_cents: int | None = None) -> dict:
        """Preview or confirm the whole position using the active broker account."""
        if strategy not in self.adopters:
            raise AccountBlocked("strategy is not authorized to take over hand-bought holdings")
        self.ledger._shared_code(security)
        if receipt_id and len(receipt_id) != 64:
            raise ValueError("invalid build seed receipt identifier")
        day = requested["trade_day"]
        today = self.market_clock().astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
        if datetime.strptime(day, "%Y%m%d").strftime("%Y%m%d") != day or day > today:
            raise ValueError("invalid acquisition day")
        prior = self.ledger.shared_build_seed(strategy, security, requested)
        if prior is not None:
            if receipt_id and (receipt_id != prior["receipt_id"] or expected_cost_cents != prior["cost_cents"]):
                raise AccountBlocked("build seed receipt changed")
            current = self.shared_build_state(strategy, security)
            if (current["pending"] or current["quantity"] != prior["quantity"]
                    or current["cost_cents"] != prior["cost_cents"]):
                raise AccountBlocked("build seed position changed since confirmation")
            return prior
        token = self.ledger.observation_token()
        positions = self._check_broker_identity_and_positions(reconcile=False)
        orders, trades = self.broker.query_orders(False), self.broker.query_trades()
        if (not isinstance(orders, list) or not isinstance(trades, list)
                or any(not isinstance(row, dict) for row in orders + trades)):
            raise AccountBlocked("broker order or trade evidence unavailable")
        orders = [row for row in orders if row.get("stock_code") == security]
        trades = [row for row in trades if row.get("stock_code") == security]
        if any(row.get("order_status") not in (53, 54, 56, 57) for row in orders):
            raise AccountBlocked("security still has orders in flight")
        if requested["source"] == "today":
            if day != today or not trades:
                raise AccountBlocked("complete same-day broker fills are required")
            terminal = {str(row.get("order_id") or ""): row for row in orders}
            if "" in terminal or len(terminal) != len(orders):
                raise AccountBlocked("invalid or duplicate broker order")
            fills, totals, cost = set(), {}, 0
            for fill in trades:
                oid = str(fill.get("order_id") or "")
                key = (oid, str(fill.get("traded_id") or ""))
                if (not key[1] or key in fills or oid not in terminal
                        or self._broker_side(fill) != "BUY" or self._broker_side(terminal[oid]) != "BUY"
                        or self._broker_day(fill, "traded_time") != day):
                    raise AccountBlocked("invalid or mixed broker fill evidence")
                n, gross, _ = self.ledger._trade_economics(fill)
                fills.add(key)
                totals[oid] = totals.get(oid, 0) + n
                cost += gross
            if (sum(totals.values()) != requested["quantity"]
                    or any(row.get("traded_volume") != totals.get(oid, 0) for oid, row in terminal.items())):
                raise AccountBlocked("broker fills do not explain the entire current holding")
            proof = sorted(fills)
        else:
            cost = requested["cost_cents"]
            if (day >= today or type(cost) is not int or cost <= 0 or not requested["statement_ref"]
                    or trades or any(row.get("traded_volume") != 0 for row in orders)):
                raise AccountBlocked("historical statement or today's position changes require review")
            events = corporate_actions.factor_events(self.broker.get_divid_factors(security), day, today)
            if events:
                raise AccountBlocked("corporate actions since acquisition require manual reconciliation")
            proof = requested["statement_ref"]
        identity = json.dumps([security, day, requested["source"], proof], sort_keys=True)
        computed = hashlib.sha256(identity.encode("utf-8")).hexdigest()
        receipt = {"receipt_id": computed, "stock_code": security, "quantity": requested["quantity"],
                   "cost_cents": cost, "trade_day": day, "source": requested["source"]}
        if receipt_id and (computed != receipt_id or expected_cost_cents != cost):
            raise AccountBlocked("broker evidence changed; preview it again")
        latest = self._check_broker_identity_and_positions(reconcile=False)
        if self.market_clock().astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d") != today:
            raise AccountBlocked("trading date changed; preview the holding again")
        before = self.ledger._broker_position_rows(positions)
        after = self.ledger._broker_position_rows(latest)
        if before.get(security) != after.get(security):
            raise AccountBlocked("broker position changed during verification; preview it again")
        return self.ledger.shared_build_seed(strategy, security, requested,
                                             receipt=receipt if receipt_id else None,
                                             broker_positions=latest, expected_token=token) or receipt

    @staticmethod
    def _broker_side(row: dict) -> str:
        side = row.get("side")
        order_type = row.get("order_type")
        if side not in ("BUY", "SELL"):
            side = {23: "BUY", 24: "SELL"}.get(order_type)
        if side not in ("BUY", "SELL"):
            raise AccountBlocked("broker trade direction is unavailable")
        if order_type in (23, 24) and side != {23: "BUY", 24: "SELL"}[order_type]:
            raise AccountBlocked("broker side and order_type disagree")
        return side

    @staticmethod
    def _broker_day(row: dict, field: str) -> str:
        raw = row.get(field)
        try:
            stamp = float(raw)
            if not 946684800 <= stamp < 4102444800:
                raise ValueError("not a Unix timestamp")
            return datetime.fromtimestamp(stamp, ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
        except (ValueError, OverflowError, TypeError) as exc:
            raise AccountBlocked("broker event has no trusted trading day") from exc

    def refresh(self, strategy: str, intent_id: str) -> dict:
        result = self._refresh(strategy, intent_id)
        self.ledger.release_operator()   # orders of no strategy, once settled, hand back what they borrowed
        return result

    def _refresh(self, strategy: str, intent_id: str) -> dict:
        """Reconcile by unique remark and *all* orders and fills from QMT.

        This may be invoked after 504/restart. It never submits a second order,
        never cancels, and never releases on a mere cancel ACK. Missing fee
        evidence leaves orders conservatively unsettled.
        """
        intent = self.ledger.intent_view(intent_id)
        if intent["strategy_id"] != strategy:
            raise AccountBlocked("another strategy owns this order")
        settled_backfill = intent["state"] == "DONE"
        if settled_backfill and not self.ledger.needs_event_backfill(intent_id):
            return {**intent, "reconciled": intent['fees_confirmed'],
                    "reason": "ALREADY_SETTLED" if intent['fees_confirmed'] else 'FINAL_FEE_UNCONFIRMED'}
        # Recovery must still work when another instrument has an unrelated
        # inventory break. Only new-order admission performs global reconciliation.
        self._check_broker_identity_and_positions(reconcile=False)
        orders = self.broker.query_orders(False)
        trades = self.broker.query_trades()
        if not isinstance(orders, list) or not isinstance(trades, list):
            raise AccountBlocked("authoritative full broker order/trade query unavailable")
        ours = []
        seen_order = set()
        for row in orders:
            if not isinstance(row, dict):
                raise AccountBlocked("malformed broker order row")
            if row.get("order_remark") != intent["order_remark"]:
                continue
            if str(row.get("order_id") or "") == intent["order_remark"]:
                # The core answers with the remark as a stand-in id while the counter has not acknowledged yet
                # (seen 2026-10-26 when acks took seconds). It is not a broker order: binding it makes the real
                # order a second child later ("broker child total exceeds intended volume").
                continue
            if self._broker_day(row, "order_time") != intent["trade_day"]:
                raise AccountBlocked("order remark reused on another trading date")
            if row.get("stock_code") != intent["security"] or self._broker_side(row) != intent["side"]:
                raise AccountBlocked("broker order identity contradicts intended security/side")
            broker_id = str(row.get("order_id") or "")
            volume = row.get("order_volume")
            status, reported = row.get("order_status"), row.get("traded_volume")
            if (not broker_id or broker_id in seen_order
                    or type(volume) is not int or volume <= 0
                    or type(status) is not int or status not in range(48,58)
                    or type(reported) is not int or not 0 <= reported <= volume):
                raise AccountBlocked("unusable broker order identity/status")
            seen_order.add(broker_id)
            ours.append((row, broker_id, volume, status, reported))
        if not ours:
            return {**intent, "reconciled": False, "reason": "NO_AUTHORITATIVE_ORDER"}
        # First phase supports only one broker order per intent. The gateway
        # rejects >=1m shares and avoids BigQMT automatic split submissions.
        if len(ours) != 1 or sum(item[2] for item in ours) != intent["quantity"]:
            raise AccountBlocked("broker child set does not match submitted quantity")
        accepted = {x[1] for x in ours}
        for _, child_id, qty, status, reported in ours:
            if settled_backfill:
                if not any(c["broker_order_id"] == child_id and c["quantity"] == qty
                           and c["trade_day"] == intent["trade_day"]
                           and c["exchange"] == intent["security"].split(".")[-1]
                           for c in intent["children"]):
                    raise AccountBlocked("settled replay has a new broker child identity")
            else:
                self.ledger.bind_child(intent_id, intent["trade_day"],
                                       intent["security"].split(".")[-1], child_id, qty)
        own_trades = []
        for trade in trades:
            if not isinstance(trade, dict):
                raise AccountBlocked("malformed broker trade row")
            if str(trade.get("order_id") or "") not in accepted:
                continue
            if (trade.get("order_remark") != intent["order_remark"]
                    or trade.get("stock_code") != intent["security"]
                    or self._broker_side(trade) != intent["side"]
                    or self._broker_day(trade, "traded_time") != intent["trade_day"]):
                raise AccountBlocked("broker fill cannot be attributed unambiguously")
            own_trades.append(trade)
        fresh_fills = self.ledger.record_broker_fills(intent_id, own_trades)
        for row, child_id, _, status, reported in ours:
            self.ledger.observe_child(intent["trade_day"], intent["security"].split(".")[-1],
                                      child_id, status, reported, event=row)
        if settled_backfill:
            complete = not self.ledger.needs_event_backfill(intent_id)
            view = self.ledger.intent_view(intent_id)
            return {**view, "reconciled": complete and view['fees_confirmed'],
                    "reason": ("FINAL_FEE_UNCONFIRMED" if complete and not view['fees_confirmed']
                               else "REPLAY_BACKFILLED" if complete else "REPLAY_MATERIAL_PENDING")}
        total_fee_raw, known_fee = self.ledger.fill_fee_summary(intent_id)
        if any(fresh_fills.get(item[1], 0) != item[4] for item in ours):
            return {**self.ledger.intent_view(intent_id), "reconciled": False,
                    "reason": "FRESH_ORDER_TRADE_MISMATCH"}
        # This is a *candidate* child set, not a definitive proof. Terminal
        # confirmation still requires consistent, complete broker observations.
        self.ledger.mark_send_complete(intent_id, full_child_set_verified=True)
        result = self.ledger.intent_view(intent_id)
        result["reconciled"] = False
        if all(x[3] in (53,54,56,57) for x in ours):
            expected = sum(x[4] for x in ours)
            if result["filled"] != expected:
                return {**result, "reason": "ORDER_TRADE_MISMATCH"}
            # A settled sale may no longer have a current position row after
            # mode activation. Its shares were already checked and released;
            # late fees must not depend on who holds the security today.
            if result["state"] != "SELL_SETTLEMENT_PENDING":
                final_positions = self._check_broker_identity_and_positions(reconcile=False)
                final_qty = next((r["volume"] for r in final_positions
                                  if r["stock_code"] == intent["security"]), 0)
                with self.ledger.read_only() as db:
                    ledger_qty = self.ledger._total_quantity(db, intent["security"])
                if final_qty != ledger_qty:
                    return {**result, "reason": "BROKER_POSITION_PENDING"}
                if intent["side"] == "SELL":
                    self.ledger.close_sell_execution(intent_id)
                    result = {**self.ledger.intent_view(intent_id), "reconciled": False}
            total_fee = rounded_broker_fee_cents(total_fee_raw)
            rule_final = self.fee_rule and bool(result['filled'])
            if rule_final:
                total_fee, known_fee = fee_cents(intent["security"], intent["side"],
                                                 self.ledger.fill_gross_cents(intent_id)), True
            if result['filled'] and (not known_fee or total_fee <= 0):
                if intent['side'] == 'BUY':
                    if self.ledger.view(strategy)["position_mode"] == "shared":
                        self.ledger.close_native_execution(intent_id, 0, fee_observed=False)
                    else:
                        self.ledger.retain_closed_buy_fee_budget(intent_id)
                return {**self.ledger.intent_view(intent_id), 'reconciled': False,
                        'reason': 'BROKER_FEE_UNKNOWN'}
            # Stock SELLS with actual fills may also incur taxes absent
            # from QMT DEAL commission; don't book only its partial fee.
            # A verified terminal sale with ZERO fills incurs no stock sale
            # stamp tax. It must release reserved sellable shares, otherwise
            # a completely cancelled Policy SELL is permanently stuck.
            if (intent["side"] == "SELL" and result["filled"] and not rule_final
                    and (strategy == "policy" or self.ledger._asset_type(intent["security"]) == "STOCK")):
                if total_fee > intent["fee_cap_cents"]:
                    self.ledger.set_blocked()
                    raise AccountBlocked("stock sale fees exceed reserved budget; reconcile")
                return {**result, "reason": "STOCK_SELL_FEE_RESERVED"}
            if not result['filled']:
                self.ledger.settle(intent_id, 0)
                return {**self.ledger.intent_view(intent_id), "reconciled": True}
            # DEAL commission is provisional for BUYs and ETFs too: observed
            # simulation settlement uses a different fee basis/minimum.
            if total_fee > intent['fee_cap_cents']:
                self.ledger.set_blocked()
                raise AccountBlocked('native fees exceed reserved budget; reconcile')
            self.ledger.close_native_execution(intent_id, total_fee if known_fee else 0)
            if rule_final:
                self.ledger.settle(intent_id, total_fee)
                return {**self.ledger.intent_view(intent_id), "reconciled": True, "reason": "FINAL_FEE_RULE"}
            return {**self.ledger.intent_view(intent_id), "reconciled": False,
                    "reason": 'FINAL_FEE_UNCONFIRMED'}
        return {**result, "reason": "BROKER_ORDER_STILL_WORKING"}

    def cancel(self, strategy: str, intent_id: str, *, allow_timeout_replacement=False) -> dict:
        """One authorized cancel attempt; resource release requires refresh."""
        intent = self.ledger.intent_view(intent_id)
        if intent["strategy_id"] != strategy:
            raise AccountBlocked("another strategy owns this order")
        now = self.market_clock().astimezone(ZoneInfo("Asia/Shanghai"))
        today = now.strftime("%Y%m%d")
        if intent["trade_day"] != today:
            raise AccountBlocked("old trading-day order cannot cancel a possibly reused broker ID")
        if civil_time(14, 57) <= now.time() < civil_time(15, 0):
            # Closing call auction: the counter does not accept cancels.
            # Keep the order pending until authoritative end-of-day reconciliation.
            raise AccountBlocked("cancels are refused 14:57-15:00 (closing auction); the order expires at the close")
        refreshed = self.refresh(strategy, intent_id)
        if refreshed.get("reason") == "NO_AUTHORITATIVE_ORDER":
            raise AccountBlocked("current broker order identity cannot be verified for cancel")
        if allow_timeout_replacement:
            pending = self.ledger.cancel_requested(strategy, intent_id, allow_timeout_replacement=True)
        else:
            pending = self.ledger.cancel_requested(strategy, intent_id)
        results = []
        all_rejected = True
        all_not_dispatched = bool(pending)
        for _day, _exchange, order_id in pending:
            try:
                context = eligible_timeout_cancel.set(allow_timeout_replacement)
                try:
                    code = self.broker.cancel_order(order_id)
                finally:
                    eligible_timeout_cancel.reset(context)
                all_not_dispatched = False
                accepted = type(code) is int and code == 0
                all_rejected = all_rejected and type(code) is int and code != 0
                results.append({"broker_order_id": order_id, "command_accepted": accepted})
            except CancelNotDispatched as exc:
                all_rejected = False
                matched = ((exc.account_id, exc.trade_day, exc.order_id)
                           == (self.ledger.broker_account, _day, order_id))
                all_not_dispatched = all_not_dispatched and matched
                results.append({"broker_order_id": order_id, "command_accepted": False,
                                "not_dispatched": matched})
            except Exception:
                all_rejected = False
                all_not_dispatched = False
                results.append({"broker_order_id": order_id, "command_accepted": False})
        if all_not_dispatched:
            restored = self.ledger.record_cancel_not_dispatched(
                strategy, intent_id, intent["trade_day"], pending)
            return {"intent_id": intent_id,
                    "status": "LOCAL_NOT_DISPATCHED" if restored else "CANCEL_PENDING",
                    "orders": results, "confirmed": False}
        if all_rejected:
            self.ledger.record_cancel_rejection(strategy, intent_id)
        return {"intent_id": intent_id, "status": "CANCEL_REJECTED" if all_rejected else "CANCEL_PENDING",
                "orders": results, "confirmed": False}

    def account_snapshot(self, strategy: str) -> dict:
        """Strategy virtual equity based on its own broker-confirmed shares.

        Another strategy's concurrent trade moves the ledger or the broker positions between the two reads (4% of
        reads in a 2-strategy stress run). A mismatch caused by that clears on a re-read, so re-read a few times
        before refusing; an unreconciled fill of this strategy stays refused."""
        for attempt in range(3):
            try:
                return self._account_snapshot_once(strategy)
            except AccountBlocked as exc:
                transient = "retry query" in str(exc) or "pending snapshot quantity" in str(exc)
                if not transient or attempt == 2:
                    raise
                time.sleep(0.3)

    def _account_snapshot_once(self, strategy: str) -> dict:
        broker_positions = self._check_broker_identity_and_positions()
        snapshot = self.ledger.view(strategy)
        rows = {row.get("stock_code"): row for row in broker_positions}
        value = Decimal(0)
        for owned in snapshot["positions"]:
            qty = owned["quantity"]
            actual = rows.get(owned["security"])
            broker_qty = actual.get("volume", 0) if actual is not None else 0
            owned["broker_quantity"] = broker_qty
            # A security locked alone (corporate-action shares not yet reconciled) must not hide the rest of the
            # account: value the ledger's shares at the broker's per-share mark.
            locked_alone = owned["blocked"] and not snapshot["blocked"] and broker_qty > 0
            if broker_qty != owned["account_quantity"] and not locked_alone:
                raise AccountBlocked("pending snapshot quantity requires execution reconciliation before valuation")
            if qty <= 0:
                continue
            if actual is None or actual.get("market_value") is None:
                raise AccountBlocked("owned position has no broker valuation")
            mark = Decimal(str(actual["market_value"]))
            if not mark.is_finite() or mark < 0:
                raise AccountBlocked("invalid broker valuation")
            if broker_qty != qty:
                mark = mark * qty / broker_qty
            # Broker double representation may have harmless trailing noise;
            # quantization changes displayed mark, never broker cash.
            value += mark.quantize(Decimal("0.01"))
        snapshot["market_value"] = str(value)
        snapshot["economic_equity"] = str(Decimal(snapshot["accounting_cash"]) + value)
        snapshot["valuation_source"] = "BROKER_POSITIONS_CURRENT"
        return snapshot

    def scoped_events(self, strategy: str, day: str | None = None) -> dict[str, list[dict]]:
        """Replay only committed facts; a GET never admits broker observations."""
        today = self.market_clock().astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
        if day is None:
            day = today
        else:
            if not isinstance(day, str) or len(day) != 8 or not day.isascii() or not day.isdigit():
                raise ValueError("event day must be YYYYMMDD")
            datetime.strptime(day, "%Y%m%d")
            if day > today:
                raise ValueError("future event day is not allowed")
        return self.ledger.accepted_events(strategy, day)

    def reconcile_simulation_replacement_rollover(self, strategy: str, day: str) -> list[dict]:
        """Expire prior-day zero-fill simulation orders only with same-symbol broker evidence."""
        clock = self.market_clock().astimezone(ZoneInfo("Asia/Shanghai"))
        today = clock.strftime("%Y%m%d")
        if day >= today or day not in self.broker.get_trading_calendar("SH", day, day):
            raise AccountBlocked("a verified earlier trading session is required")
        if today not in self.broker.get_trading_calendar("SH", today, today):
            raise AccountBlocked("broker has not verified today's trade date")
        for pair in self.ledger.simulation_replacement_review(strategy, day):
            ids = (pair["original_intent_id"], pair["replacement_intent_id"])
            pending = [self.ledger.intent_view(i) for i in ids]
            pending = [v for v in pending if v["state"] != "DONE"]
            # Some previous-session replies are still visible after rollover.
            # Ingest them by the original remark and date before assessing expiry.
            for order in pending:
                self._refresh(strategy, order["intent_id"])
            pending = [self.ledger.intent_view(i) for i in ids]
            pending = [v for v in pending if v["state"] != "DONE"]
            if not pending:
                continue
            if any(v["filled"] or v["state"] not in ("ACTIVE", "CANCEL_PENDING") for v in pending):
                continue
            archive = self.scoped_events(strategy, day)
            pending_ids = {v["intent_id"] for v in pending}
            if any(trade.get("intent_id") in pending_ids for trade in archive["trades"]):
                continue
            for old in pending:
                expected = {c["broker_order_id"]: c["quantity"] for c in old["children"]}
                rows = [r for r in archive["orders"] if r["intent_id"] == old["intent_id"]]
                if (not expected or len(rows) != len(expected)
                        or {r["order_id"]: r["order_volume"] for r in rows} != expected
                        or any(r["traded_volume"] or r["order_status"] == 56 for r in rows)):
                    break
            else:
                token = self.ledger.observation_token()
                positions = self._check_broker_identity_and_positions(reconcile=False)
                orders = self.broker.query_orders(False)
                trades = self.broker.query_trades()
                if self.market_clock().astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d") != today:
                    raise AccountBlocked("broker observation crossed the session boundary")
                self.ledger.expire_past_day_order(
                    pending[0]["intent_id"],
                    f"Simulation rollover from {day}: zero-fill archive, native orders, trades and sellable shares verified.",
                    positions, today, broker_orders=orders, broker_trades=trades, expected_token=token,
                    related_zero_fill_intent=pending[1]["intent_id"] if len(pending) == 2 else None,
                )
        return self.ledger.simulation_replacement_review(strategy, day)

    def replace_policy_timeout(self, original_id: str, *, arrived_at: float | None = None) -> dict:
        current = self._require_session() if self.require_market_session else self.market_clock()
        original = self.ledger.intent_view(original_id)
        if (original["strategy_id"] != "policy" or original["trade_day"] != current.strftime("%Y%m%d")
                or not original["allow_timeout_replacement"] or current.time() >= civil_time(14, 50)):
            raise AccountBlocked("only a current Policy timeout before its closing cutoff may be replaced")
        pairs = self.ledger.simulation_replacement_review("policy", original["trade_day"])
        for pair in pairs:
            if pair["original_intent_id"] == original_id:
                return self._replay_response(self.ledger.intent_view(pair["replacement_intent_id"]))
        prior = self.refresh("policy", original_id)
        if prior["state"] != "CANCEL_PENDING" or prior.get("reason") != "BROKER_ORDER_STILL_WORKING":
            raise AccountBlocked("original Policy order is not verified working")
        remaining = prior["quantity"] - prior["filled"]
        security = prior["security"]
        buy = prior["side"] == "BUY"
        if buy:
            if not security.startswith(("688", "689")):
                lot = 10 if is_bond(security) else 100
                remaining = remaining // lot * lot
            elif remaining < 200:
                remaining = 0
        if remaining <= 0:
            raise AccountBlocked("remaining Policy quantity is below one executable lot")
        quote = {}
        self._market_buy_ceiling(security, current, quote_snapshot=quote)
        side = "ask1" if buy else "bid1"
        if not quote.get(side) or not quote.get(side + "_volume"):
            raise AccountBlocked("fresh executable counterparty quote is unavailable")
        price = Decimal(str(quote[side]))
        original_price = prior.get("original_limit_price")
        if original_price is None:
            raise AccountBlocked("original Policy price constraint is unknown")
        bound = Decimal(original_price)
        if bound and (price > bound if buy else price < bound):
            raise AccountBlocked("replacement would cross the original Policy limit")
        price = format(price, "f")
        req = StrategyOrder(request_id=SIM_REPLACEMENT_PREFIX + original_id, stock_code=security,
                            direction=23 if buy else 24, volume=remaining, limit_price=price,
                            reference_price=price, fee_ceiling=str(Decimal(prior["fee_cap_cents"]) / 100),
                            simulation_replaces=original_id)
        return self.submit("policy", req, arrived_at=arrived_at)

    def _correction_pair(self, strategy, original_id, current):
        original = self.ledger.intent_view(original_id)
        if original["strategy_id"] != strategy:
            raise AccountBlocked("correction is outside this strategy")
        today = current.strftime("%Y%m%d")
        previous = original["trade_day"]
        sessions = self.broker.get_trading_calendar("SH", previous, today)
        if (previous >= today or today not in sessions or previous not in sessions
                or max((d for d in sessions if d < today), default=None) != previous):
            raise AccountBlocked("correction is for the next actual trading session only")
        pairs = [p for p in self.ledger.simulation_replacement_review(strategy, previous)
                 if p["original_intent_id"] == original_id]
        if len(pairs) != 1 or pairs[0]["confirmed_excess"] is None:
            raise AccountBlocked("both original and replacement executions must be settled")
        replacement = self.ledger.intent_view(pairs[0]["replacement_intent_id"])
        if not original["fees_confirmed"] or not replacement["fees_confirmed"]:
            raise AccountBlocked("simulation correction requires confirmed costs on both orders")
        return pairs[0]

    def _correction_symbol_used(self, strategy, security):
        orders = self.broker.query_orders(False)
        trades = self.broker.query_trades()
        if not isinstance(orders, list) or not isinstance(trades, list):
            raise AccountBlocked("native order and trade observation is unavailable")
        return any(row.get("stock_code") == security and row.get("strategy_name") in ("", None, strategy)
                   for row in orders + trades)

    def correct_simulation_excess(self, strategy: str, original_id: str) -> dict:
        """Undo only the fill in excess of the original leg, within the now verified portfolio."""
        current = self._require_session()
        if current.time() >= civil_time(14, 55):
            raise AccountBlocked("simulation correction cutoff passed")
        pair = self._correction_pair(strategy, original_id, current)
        if pair.get("correction"):
            return {"status": "ALREADY_RECORDED", **pair["correction"]}
        if not pair["confirmed_excess"]:
            return {"status": "NO_EXCESS"}
        security = pair["security"]
        self._retry_observation(self._check_broker_identity_and_positions)
        account = self.ledger.view(strategy)
        position = next((p for p in account["positions"] if p["security"] == security), None)
        if account["position_mode"] != "shared" or self._correction_symbol_used(strategy, security):
            raise AccountBlocked("existing trading activity or account mode prevents stale correction")
        # Undo an excess sale with a buy; undo an excess buy only using current owned/sellable shares.
        buy = pair["side"] == "SELL"
        shares = pair["confirmed_excess"]
        held = position["quantity"] if position else 0
        if not buy:
            shares = min(shares, position["sellable"] if position else 0)
        if buy or shares != held:
            shares = shares // 100 * 100
        if shares <= 0 or (buy and security.startswith(("688", "689")) and shares < 200):
            return {"status": "NO_EXECUTABLE_LOT"}
        quote = {}
        self._market_buy_ceiling(security, current, quote_snapshot=quote)
        side = "ask1" if buy else "bid1"
        if not quote.get(side) or not quote.get(side + "_volume"):
            raise AccountBlocked("fresh executable counterparty quote is unavailable")
        price = format(Decimal(str(quote[side])), "f")
        request = StrategyOrder(
            request_id=SIM_CORRECTION_PREFIX + original_id,
            stock_code=security, direction=23 if buy else 24, volume=shares,
            limit_price=price, fee_ceiling="5", reference_price=price, simulation_corrects=original_id,
        )
        return self.submit(strategy, request)
