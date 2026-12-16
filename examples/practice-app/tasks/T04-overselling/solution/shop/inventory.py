"""Stock levels."""

from __future__ import annotations


class OutOfStock(Exception):
    """Raised when a reservation asks for more than is available."""


def _check_quantity(quantity: int) -> None:
    if quantity < 1:
        raise ValueError("quantity must be at least 1")


class Inventory:
    def __init__(self, stock: dict[str, int]) -> None:
        self._stock = dict(stock)

    def available(self, sku: str) -> int:
        return self._stock.get(sku, 0)

    def reserve(self, sku: str, quantity: int) -> None:
        _check_quantity(quantity)
        have = self.available(sku)
        if quantity > have:
            raise OutOfStock(f"{sku}: wanted {quantity}, have {have}")
        self._stock[sku] = have - quantity

    def release(self, sku: str, quantity: int) -> None:
        _check_quantity(quantity)
        self._stock[sku] = self.available(sku) + quantity
