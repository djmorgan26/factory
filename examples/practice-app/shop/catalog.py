"""Products and prices."""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


class UnknownProduct(KeyError):
    """Raised for a SKU that is not in the catalog."""


@dataclass(frozen=True)
class Product:
    sku: str
    name: str
    price: Decimal


class Catalog:
    def __init__(self, products: dict[str, Product]) -> None:
        self._products = dict(products)

    @classmethod
    def from_records(cls, records: list[dict]) -> Catalog:
        products = {
            r["sku"]: Product(sku=r["sku"], name=r["name"], price=Decimal(str(r["price"])))
            for r in records
        }
        return cls(products)

    @classmethod
    def load(cls, path: Path | None = None) -> Catalog:
        path = path or DATA_DIR / "products.json"
        return cls.from_records(json.loads(path.read_text(encoding="utf-8")))

    def __contains__(self, sku: object) -> bool:
        return sku in self._products

    def skus(self) -> list[str]:
        return sorted(self._products)

    def get(self, sku: str) -> Product:
        try:
            return self._products[sku]
        except KeyError:
            raise UnknownProduct(sku) from None

    def price(self, sku: str) -> Decimal:
        return self.get(sku).price
