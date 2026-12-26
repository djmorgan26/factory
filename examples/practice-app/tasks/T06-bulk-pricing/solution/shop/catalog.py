"""Products, prices and bulk pricing tiers."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CENT = Decimal("0.01")


class UnknownProduct(KeyError):
    """Raised for a SKU that is not in the catalog."""


@dataclass(frozen=True)
class Tier:
    min_qty: int
    percent_off: Decimal


@dataclass(frozen=True)
class Product:
    sku: str
    name: str
    price: Decimal
    tiers: tuple[Tier, ...] = field(default=())

    def line_total(self, quantity: int) -> Decimal:
        qualifying = [t.percent_off for t in self.tiers if quantity >= t.min_qty]
        percent_off = max(qualifying, default=Decimal("0"))
        amount = self.price * quantity * (1 - percent_off / 100)
        return amount.quantize(CENT, rounding=ROUND_HALF_UP)


class Catalog:
    def __init__(self, products: dict[str, Product]) -> None:
        self._products = dict(products)

    @classmethod
    def from_records(cls, records: list[dict]) -> Catalog:
        products = {}
        for r in records:
            tiers = tuple(
                Tier(min_qty=int(t["min_qty"]), percent_off=Decimal(str(t["percent_off"])))
                for t in r.get("tiers", [])
            )
            products[r["sku"]] = Product(
                sku=r["sku"], name=r["name"], price=Decimal(str(r["price"])), tiers=tiers
            )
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
