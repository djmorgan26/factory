from decimal import Decimal

import pytest

from shop.cart import Cart
from shop.catalog import Catalog

TIERS = [{"min_qty": 10, "percent_off": "5"}, {"min_qty": 50, "percent_off": "10"}]


@pytest.fixture
def catalog() -> Catalog:
    return Catalog.from_records(
        [
            {"sku": "pen", "name": "Pen", "price": "1.20", "tiers": TIERS},
            {
                "sku": "clip",
                "name": "Clip",
                "price": "0.35",
                "tiers": [{"min_qty": 10, "percent_off": "5"}],
            },
            {"sku": "apple", "name": "Apple", "price": "0.50"},
        ]
    )


def subtotal(catalog, **lines):
    cart = Cart(catalog)
    for sku, qty in lines.items():
        cart.add(sku, qty)
    return cart.subtotal()


@pytest.mark.criterion("T06-1")
def test_below_lowest_tier(catalog):
    assert subtotal(catalog, pen=9) == Decimal("10.80")


@pytest.mark.criterion("T06-2")
def test_tier_applies_at_threshold(catalog):
    assert subtotal(catalog, pen=10) == Decimal("11.40")


@pytest.mark.criterion("T06-3")
def test_best_tier_wins(catalog):
    assert subtotal(catalog, pen=50) == Decimal("54.00")


@pytest.mark.criterion("T06-4")
def test_no_tiers_unaffected(catalog):
    assert subtotal(catalog, apple=100) == Decimal("50.00")


@pytest.mark.criterion("T06-5")
def test_lines_round_half_up_before_summing(catalog):
    assert str(subtotal(catalog, clip=10)) == "3.33"
    assert subtotal(catalog, clip=10, pen=10) == Decimal("14.73")


@pytest.mark.criterion("T06-6")
def test_data_file_has_tiers():
    catalog = Catalog.load()
    assert catalog.get("pen").tiers
    assert catalog.get("clip").tiers
