from decimal import Decimal

import pytest

from shop.tax import tax_for


@pytest.mark.criterion("T03-1")
def test_rounds_half_up():
    assert tax_for(Decimal("10.00"), "CA") == Decimal("0.73")


@pytest.mark.criterion("T03-2")
@pytest.mark.parametrize(
    ("subtotal", "region", "expected"),
    [("10.00", "CA", "0.73"), ("19.99", "NY", "0.80"), ("10.00", "NY", "0.40")],
)
def test_exact_cents(subtotal, region, expected):
    result = tax_for(Decimal(subtotal), region)
    assert isinstance(result, Decimal)
    assert str(result) == expected
