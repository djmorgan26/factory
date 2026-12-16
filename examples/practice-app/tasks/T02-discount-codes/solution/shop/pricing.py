"""Discount codes."""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Literal

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CENT = Decimal("0.01")
ZERO = Decimal("0")


class InvalidDiscountCode(ValueError):
    """Raised for a code that is not in the discounts file."""


@dataclass(frozen=True)
class Discount:
    kind: Literal["percent", "fixed"]
    value: Decimal

    def apply(self, amount: Decimal) -> Decimal:
        if self.kind == "percent":
            result = amount * (1 - self.value / 100)
        else:
            result = amount - self.value
        return max(result, ZERO).quantize(CENT, rounding=ROUND_HALF_UP)


def load_discounts(path: Path | None = None) -> dict[str, Discount]:
    path = path or DATA_DIR / "discounts.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {code: Discount(d["kind"], Decimal(d["value"])) for code, d in raw.items()}
