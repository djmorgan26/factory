import inspect
import json
from decimal import Decimal

import pytest

from shop import tax


@pytest.mark.criterion("T05-1")
def test_rates_load_from_data_file():
    rates = tax.load_tax_rates()
    assert rates["CA"] == Decimal("0.0725")
    assert rates["NY"] == Decimal("0.04")
    assert rates["TX"] == Decimal("0.0625")


@pytest.mark.criterion("T05-2")
def test_new_region_needs_no_code_change(tmp_path):
    path = tmp_path / "rates.json"
    path.write_text(json.dumps({"WA": "0.065"}), encoding="utf-8")
    rates = tax.load_tax_rates(path)
    assert tax.tax_for(Decimal("100.00"), "WA", rates=rates) == Decimal("6.50")


@pytest.mark.criterion("T05-3")
def test_unknown_region_raises():
    with pytest.raises(tax.UnknownRegion):
        tax.tax_for(Decimal("10.00"), "ZZ")


@pytest.mark.criterion("T05-4")
def test_no_rates_in_code():
    source = inspect.getsource(tax)
    assert not hasattr(tax, "TAX_RATES")
    for rate in ("0.0725", "0.0625"):
        assert rate not in source
