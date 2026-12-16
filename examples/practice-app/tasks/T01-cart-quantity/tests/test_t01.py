from decimal import Decimal

import pytest

from shop.cart import Cart
from shop.catalog import Catalog


@pytest.fixture
def catalog() -> Catalog:
    return Catalog.from_records(
        [
            {"sku": "apple", "name": "Apple", "price": "0.50"},
            {"sku": "pen", "name": "Pen", "price": "1.20"},
        ]
    )


@pytest.mark.criterion("T01-1")
def test_subtotal_multiplies_price_by_quantity(catalog):
    cart = Cart(catalog)
    cart.add("apple", 3)
    assert cart.subtotal() == Decimal("1.50")


@pytest.mark.criterion("T01-2")
def test_same_sku_twice_accumulates(catalog):
    cart = Cart(catalog)
    cart.add("pen", 2)
    cart.add("pen", 1)
    cart.add("apple")
    assert cart.lines() == {"pen": 3, "apple": 1}
    assert cart.subtotal() == Decimal("4.10")
