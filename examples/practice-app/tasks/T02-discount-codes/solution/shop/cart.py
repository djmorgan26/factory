"""A shopping cart."""

from __future__ import annotations

from decimal import Decimal

from shop.catalog import Catalog, UnknownProduct
from shop.pricing import Discount, InvalidDiscountCode, load_discounts


class Cart:
    def __init__(self, catalog: Catalog) -> None:
        self.catalog = catalog
        self._lines: dict[str, int] = {}
        self._discount: Discount | None = None

    def add(self, sku: str, quantity: int = 1) -> None:
        if quantity < 1:
            raise ValueError("quantity must be at least 1")
        if sku not in self.catalog:
            raise UnknownProduct(sku)
        self._lines[sku] = self._lines.get(sku, 0) + quantity

    def remove(self, sku: str) -> None:
        self._lines.pop(sku, None)

    def lines(self) -> dict[str, int]:
        return dict(self._lines)

    def subtotal(self) -> Decimal:
        return sum((self.catalog.price(sku) for sku in self._lines), Decimal("0"))

    def apply_code(self, code: str) -> None:
        discounts = load_discounts()
        if code not in discounts:
            raise InvalidDiscountCode(code)
        self._discount = discounts[code]

    def total(self) -> Decimal:
        subtotal = self.subtotal()
        return self._discount.apply(subtotal) if self._discount else subtotal
