"""A shopping cart."""

from __future__ import annotations

from decimal import Decimal

from shop.catalog import Catalog, UnknownProduct


class Cart:
    def __init__(self, catalog: Catalog) -> None:
        self.catalog = catalog
        self._lines: dict[str, int] = {}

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
        return sum(
            (self.catalog.get(sku).line_total(qty) for sku, qty in self._lines.items()),
            Decimal("0"),
        )

    def total(self) -> Decimal:
        return self.subtotal()
