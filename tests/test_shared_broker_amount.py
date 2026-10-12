"""Native money tails must not block real fills or change client budgets."""
import pytest

from qmt_bridge.app.services.shared_account import broker_amount_cents, to_cents


def test_observed_native_440_yuan_binary_tail_is_exactly_44000_cents():
    assert broker_amount_cents(440.00000000000006) == 44000
    with pytest.raises(ValueError): to_cents(440.00000000000006)


@pytest.mark.parametrize("value",[12.001,440.0001,float('nan'),float('inf'),-1,True,'440.00000000000006'])
def test_fractional_cent_or_invalid_money_is_not_relabelled_as_roundoff(value):
    with pytest.raises(ValueError): broker_amount_cents(value)
