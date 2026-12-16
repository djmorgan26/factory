import pytest

from shop.inventory import Inventory, OutOfStock


@pytest.mark.criterion("T04-1")
def test_cannot_oversell():
    stock = Inventory({"pen": 5})
    with pytest.raises(OutOfStock):
        stock.reserve("pen", 10)
    assert stock.available("pen") == 5


@pytest.mark.criterion("T04-1")
def test_unknown_sku_has_no_stock():
    with pytest.raises(OutOfStock):
        Inventory({}).reserve("pen", 1)


@pytest.mark.criterion("T04-2")
def test_reserve_within_stock():
    stock = Inventory({"pen": 5})
    stock.reserve("pen", 5)
    assert stock.available("pen") == 0


@pytest.mark.criterion("T04-3")
def test_release_returns_stock():
    stock = Inventory({"pen": 5})
    stock.reserve("pen", 3)
    stock.release("pen", 2)
    assert stock.available("pen") == 4


@pytest.mark.criterion("T04-4")
@pytest.mark.parametrize("quantity", [0, -1])
def test_quantity_must_be_positive(quantity):
    stock = Inventory({"pen": 5})
    with pytest.raises(ValueError):
        stock.reserve("pen", quantity)
    with pytest.raises(ValueError):
        stock.release("pen", quantity)
