"""Sales tax."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

TAX_RATES = {"CA": Decimal("0.0725"), "NY": Decimal("0.04"), "TX": Decimal("0.0625")}
CENT = Decimal("0.01")


def tax_for(subtotal: Decimal, region: str) -> Decimal:
    rate = TAX_RATES.get(region, Decimal("0"))
    return (subtotal * rate).quantize(CENT, rounding=ROUND_HALF_UP)
