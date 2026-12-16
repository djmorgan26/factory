"""Sales tax. Rates live in data/tax_rates.json."""

from __future__ import annotations

import json
from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CENT = Decimal("0.01")


class UnknownRegion(KeyError):
    """Raised for a region with no tax rate."""


def load_tax_rates(path: Path | None = None) -> dict[str, Decimal]:
    path = path or DATA_DIR / "tax_rates.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {region: Decimal(str(rate)) for region, rate in raw.items()}


def tax_for(subtotal: Decimal, region: str, rates: Mapping[str, Decimal] | None = None) -> Decimal:
    rates = load_tax_rates() if rates is None else rates
    if region not in rates:
        raise UnknownRegion(region)
    return (subtotal * rates[region]).quantize(CENT, rounding=ROUND_HALF_UP)
