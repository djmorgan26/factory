from decimal import Decimal

import pytest

from shop.cart import Cart
from shop.catalog import Catalog
from shop.pricing import InvalidDiscountCode, load_discounts


@pytest.fixture
def cart() -> Cart:
    return Cart(
        Catalog.from_records(
            [
                {"sku": "notebook", "name": "Notebook", "price": "3.75"},
                {"sku": "backpack", "name": "Backpack", "price": "39.99"},
            ]
        )
    )


@pytest.mark.criterion("T02-1")
def test_percent_code(cart):
    cart.add("backpack")
    cart.apply_code("SAVE10")
    assert cart.total() == Decimal("35.99")


@pytest.mark.criterion("T02-2")
def test_fixed_code(cart):
    cart.add("backpack")
    cart.apply_code("FIVEOFF")
    assert cart.total() == Decimal("34.99")


@pytest.mark.criterion("T02-3")
def test_total_never_negative(cart):
    cart.add("notebook")
    cart.apply_code("FIVEOFF")
    assert cart.total() == Decimal("0.00")


@pytest.mark.criterion("T02-4")
def test_unknown_code(cart):
    cart.add("notebook")
    with pytest.raises(InvalidDiscountCode):
        cart.apply_code("NOPE")
    assert cart.total() == Decimal("3.75")


@pytest.mark.criterion("T02-5")
def test_codes_come_from_data_file():
    assert {"SAVE10", "FIVEOFF"} <= set(load_discounts())


@pytest.mark.criterion("T02-6")
def test_rounds_half_up(cart):
    cart.add("notebook")
    cart.apply_code("SAVE10")
    assert str(cart.total()) == "3.38"
