"""The simulation's fixed fee rule, fitted to the user's real settled trades.

Verified on 19 real trades (data/fee_rules_20261020/check_rules.py): 17 exact, 2 within 0.01 yuan
(stamp-tax rounding), plus one trade from before the current commission rate.
It replaces whatever the simulated counter reports; small deviations from a real statement are accepted.

Per order, on the order's total traded amount:
  commission   max(5.00, amount x rate)   stock rate 0.0000854 (nominal 0.85 per ten thousand), ETF rate assumed 0.00005
  transfer fee amount x 0.001%, minimum 0.01; Shanghai stocks only (Shenzhen includes it, ETFs have none)
  stamp tax    amount x 0.05%; stock sells only
"""
from decimal import Decimal, ROUND_HALF_UP

STOCK_RATE = Decimal("0.0000854")
ETF_RATE = Decimal("0.00005")
MIN_COMMISSION_CENTS = 500
TRANSFER_RATE = Decimal("0.00001")
STAMP_RATE = Decimal("0.0005")


def is_etf(security: str) -> bool:
    return security.split(".")[0].startswith(("51", "56", "58", "15", "16"))


def fee_cents(security: str, side: str, gross_cents: int) -> int:
    """Total commission + transfer fee + stamp tax, in cents."""
    gross = Decimal(gross_cents)
    rate = ETF_RATE if is_etf(security) else STOCK_RATE
    cents = lambda x: int(x.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    total = max(MIN_COMMISSION_CENTS, cents(gross * rate))
    if not is_etf(security):
        if security.endswith(".SH"):
            total += max(1, cents(gross * TRANSFER_RATE))
        if side == "SELL":
            total += cents(gross * STAMP_RATE)
    return total
