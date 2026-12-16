from decimal import Decimal

import pytest

from shop.cart import Cart
from shop.catalog import Catalog, UnknownProduct
from shop.inventory import Inventory
from shop.tax import tax_for


@pytest.fixture
def catalog() -> Catalog:
    return Catalog.load()


def test_one_item_subtotal(catalog):
    cart = Cart(catalog)
    cart.add("apple")
    assert cart.subtotal() == Decimal("0.50")


def test_remove_item(catalog):
    cart = Cart(catalog)
    cart.add("apple")
    cart.remove("apple")
    assert cart.lines() == {}
    assert cart.subtotal() == Decimal("0")


def test_unknown_product(catalog):
    with pytest.raises(UnknownProduct):
        Cart(catalog).add("banana")


def test_quantity_must_be_positive(catalog):
    with pytest.raises(ValueError):
        Cart(catalog).add("apple", 0)


def test_tax_texas():
    assert tax_for(Decimal("20.00"), "TX") == Decimal("1.25")


def test_inventory_reserve():
    stock = Inventory({"pen": 5})
    stock.reserve("pen", 2)
    assert stock.available("pen") == 3
