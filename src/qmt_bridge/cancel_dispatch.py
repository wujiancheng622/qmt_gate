"""Explicit local cancellation refusal before entry into a financial sender."""
from contextvars import ContextVar

from .pipe_control import PipeControlError


eligible_timeout_cancel = ContextVar("eligible_timeout_cancel", default=False)


class CancelNotDispatched(PipeControlError):
    """Reviewed adapters may raise this only before invoking a sender.

    This is not inferred from error text, missing replies or timeouts. The
    coordinator verifies the original account/day/child before unlocking a
    cancellation attempt; it never releases economic resources on this signal.
    """
    def __init__(self, *, account_id: str, trade_day: str, order_id: str,
                 reason: str = "local cancellation preflight refused"):
        if any(type(value) is not str or not value for value in
               (account_id, trade_day, order_id)):
            raise ValueError("explicit cancellation account/day/order identity required")
        self.account_id, self.trade_day, self.order_id = account_id, trade_day, order_id
        super().__init__(reason)
