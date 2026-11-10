"""The simulation's fixed fee rule, fitted to the user's real settled trades.

Verified on 27 real trades (scripts/check_fee_rule.py): 25 exact, 2 within 0.01 yuan
(stamp-tax rounding), plus one trade from before the current commission rate.
It replaces whatever the simulated counter reports; small deviations from a real statement are accepted.

Per order, on the order's total traded amount:
  commission   max(5.00, amount x rate)   stock rate 0.0000854 (nominal 0.85 per ten thousand);
               on-exchange funds (ETF, LOF, REITs, closed-end) 0.00005 (0.5 per ten thousand, stated by the user)
  transfer fee amount x 0.001%, minimum 0.01; Shanghai stocks only (Shenzhen includes it, ETFs have none)
  stamp tax    amount x 0.05%; stock sells only
"""
from decimal import Decimal, ROUND_HALF_UP

STOCK_RATE = Decimal("0.0000854")
ETF_RATE = Decimal("0.00005")
MIN_COMMISSION_CENTS = 500
TRANSFER_RATE = Decimal("0.00001")
STAMP_RATE = Decimal("0.0005")


def is_fund(security: str) -> bool:
    """Shanghai 50/51/52/56/58 (closed-end, ETF, REITs 508, STAR ETFs); Shenzhen 15/16/18 (ETF, LOF, REITs)."""
    return security.split(".")[0].startswith(("50", "51", "52", "56", "58", "15", "16", "18"))


def is_bond(security: str) -> bool:
    """Convertible bonds: Shanghai 110/111/113/118 (118 = STAR), Shenzhen 123/127/128. T+0, 10-bond lots."""
    code, _, market = security.partition(".")
    return code.startswith(("110", "111", "113", "118") if market == "SH" else ("123", "127", "128") if market == "SZ" else ())


# Convertible bonds, from the Guojin fee page (0.2 per thousand, minimum 1 yuan Shanghai / 0.1 yuan Shenzhen). Checked against
# the real account's cash-flow statement of 2026-11-09: all 16 bond fills (11 gateway, 5 by hand) charged exactly this, with no
# transfer fee or stamp duty. The 0.1 yuan Shenzhen minimum has not been hit yet (every Shenzhen fill was about 1000 yuan).
BOND_RATE = Decimal("0.0002")
BOND_MIN_CENTS = {"SH": 100, "SZ": 10}


def fee_cents(security: str, side: str, gross_cents: int) -> int:
    """Total commission + transfer fee + stamp tax, in cents."""
    gross = Decimal(gross_cents)
    cents = lambda x: int(x.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if is_bond(security):
        return max(BOND_MIN_CENTS[security[-2:]], cents(gross * BOND_RATE))
    rate = ETF_RATE if is_fund(security) else STOCK_RATE
    total = max(MIN_COMMISSION_CENTS, cents(gross * rate))
    if not is_fund(security):
        if security.endswith(".SH"):
            total += max(1, cents(gross * TRANSFER_RATE))
        if side == "SELL":
            total += cents(gross * STAMP_RATE)
    return total
