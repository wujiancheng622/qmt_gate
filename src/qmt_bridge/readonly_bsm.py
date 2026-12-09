"""BSM validation shared by the gateway and the generated QMT core."""

import math

from numbers import Real


class QmtReadInputError(ValueError):
    pass


class QmtReadUnsupported(NotImplementedError):
    pass


def finite_real(value):
    if not isinstance(value, Real) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def rounding_tol(x, y):
    return 0.00005 + 4 * 2.220446049250313e-16 * max(1, abs(x), abs(y))


def validate_bsm(mode, opt_type, target_price, strike_price, risk_free, days,
                 sigma=None, opt_price=None, dividend=0.0):
    if mode not in ('bsm_price', 'bsm_iv') or opt_type not in ('C', 'P'):
        raise QmtReadInputError('invalid BSM mode or option type')
    if type(days) is not int or not 1 <= days <= 36500:
        raise QmtReadInputError('days must be an integer from 1 to 36500')
    required = (target_price, strike_price, risk_free, dividend)
    optional = (value for value in (sigma, opt_price) if value is not None)
    if not all(map(finite_real, required)) or not all(map(finite_real, optional)):
        raise QmtReadInputError('BSM numeric parameters must be finite real numbers')
    if target_price <= 0 or strike_price <= 0 or risk_free <= -1 or dividend != 0:
        raise QmtReadInputError('BSM requires positive prices, risk_free > -1 and zero dividend')
    if mode == 'bsm_price' and (sigma is None or sigma <= 0):
        raise QmtReadInputError('sigma must be positive for mode=price')
    if mode == 'bsm_iv' and (opt_price is None or opt_price <= 0):
        raise QmtReadInputError('opt_price must be positive for mode=iv')
    try:
        discount = math.exp(-(days / 365.0) * math.log1p(risk_free))
        discounted_strike = strike_price * discount
    except OverflowError:
        raise QmtReadInputError('invalid discounted strike') from None
    if not 0 < discount < math.inf or not 0 < discounted_strike < math.inf:
        raise QmtReadInputError('invalid discounted strike')
    if opt_type == 'C':
        lower, upper = max(0, target_price - discounted_strike), target_price
    else:
        lower, upper = max(0, discounted_strike - target_price), discounted_strike
    if lower >= upper:
        raise QmtReadInputError('degenerate no-arbitrage bounds')
    if mode == 'bsm_iv':
        if opt_price < lower - rounding_tol(opt_price, lower) or opt_price > upper + rounding_tol(opt_price, upper):
            raise QmtReadInputError('option price outside no-arbitrage bounds')
        if not lower < opt_price < upper:
            raise QmtReadInputError('rounded price does not identify a finite positive IV')
    return lower, upper
