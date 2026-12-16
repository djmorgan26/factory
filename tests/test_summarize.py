from factory.checks.summarize import MAX_LINES, MAX_WIDTH, summarize

PYTEST_OUTPUT = """\
..F.                                                                     [100%]
=================================== FAILURES ===================================
________________________ test_subtotal_counts_quantity _________________________

    def test_subtotal_counts_quantity(catalog):
>       assert cart.subtotal() == Decimal("1.50")
E       AssertionError: assert Decimal('0.50') == Decimal('1.50')
E        +  where Decimal('0.50') = subtotal()

tests/hidden/test_t01.py:20: AssertionError
=========================== short test summary info ============================
FAILED tests/hidden/test_t01.py::test_subtotal_counts_quantity - AssertionError
1 failed, 3 passed in 0.05s
"""

PYTEST_COLLECTION_ERROR = """\
==================================== ERRORS ====================================
__________________ ERROR collecting tests/hidden/test_t02.py ___________________
E   ModuleNotFoundError: No module named 'shop.pricing'
=========================== short test summary info ============================
ERROR tests/hidden/test_t02.py
!!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 0.08s
"""

RUFF_OUTPUT = """\
shop/cart.py:3:1: I001 [*] Import block is un-sorted or un-formatted
shop/tax.py:9:5: F841 Local variable `x` is assigned to but never used
Found 2 errors.
[*] 1 fixable with the `--fix` option.
"""


def test_pytest_keeps_failures_assertions_and_counts():
    lines = summarize("pytest", PYTEST_OUTPUT)
    assert lines == [
        "FAILED tests/hidden/test_t01.py::test_subtotal_counts_quantity - AssertionError",
        "E       AssertionError: assert Decimal('0.50') == Decimal('1.50')",
        "1 failed, 3 passed in 0.05s",
    ]


def test_pytest_collection_error_names_the_missing_module():
    lines = summarize("pytest", PYTEST_COLLECTION_ERROR)
    assert "ERROR tests/hidden/test_t02.py" in lines
    assert "E   ModuleNotFoundError: No module named 'shop.pricing'" in lines


def test_ruff_keeps_locations_and_count():
    assert summarize("ruff", RUFF_OUTPUT) == [
        "shop/cart.py:3:1: I001 [*] Import block is un-sorted or un-formatted",
        "shop/tax.py:9:5: F841 Local variable `x` is assigned to but never used",
        "Found 2 errors.",
    ]


def test_generic_and_unparseable_output_fall_back_to_the_tail():
    output = "\n".join(f"line {i}" for i in range(100))
    assert summarize("generic", output)[-1] == "line 99"
    assert summarize("pytest", "something odd happened") == ["something odd happened"]


def test_limits():
    output = "\n".join(f"FAILED t.py::test_{i} - " + "x" * 1000 for i in range(100))
    lines = summarize("pytest", output)
    assert len(lines) == MAX_LINES
    assert all(len(line) <= MAX_WIDTH for line in lines)
