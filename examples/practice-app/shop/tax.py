"""Sales tax."""

from __future__ import annotations

from decimal import Decimal

TAX_RATES = {"CA": 0.0725, "NY": 0.04, "TX": 0.0625}


def tax_for(subtotal: Decimal, region: str) -> Decimal:
    rate = TAX_RATES.get(region, 0.0)
    return Decimal(round(float(subtotal) * rate, 2))
