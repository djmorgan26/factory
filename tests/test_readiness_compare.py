"""Comparing a run with an earlier one: what counts as worse, and what is only noise."""

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from factory.config import ConfigError, ProbeSpec, WorseSpec
from factory.contracts import CheckReport, CheckResult
from factory.readiness.compare import compare, judge, load_baseline
from factory.readiness.report import html, save

NUMBERS = st.floats(min_value=0, max_value=1e9)


def result(status="pass", **metrics) -> CheckResult:
    return CheckResult(
        name="steady-load", kind="load", command=["x"], status=status, exit_code=0, duration_s=1,
        summary=[], output="", metrics=metrics,
    )  # fmt: skip


def report(*results, subject="shop readiness") -> CheckReport:
    return CheckReport(
        subject=subject, status="pass", started_at="2026-01-01T00:00:00Z", duration_s=1,
        results=results,
    )  # fmt: skip


@pytest.mark.parametrize(
    ("before", "now", "limit", "words"),
    [
        (100, 150, {"rises": 0.5}, None),
        (100, 151, {"rises": 0.5}, "p95_ms rose by 51%, from 100 to 151 (limit 50%)"),
        (1, 9, {"rises": 0.5, "ignore": 20}, None),
        (100, 10, {"rises": 0.5}, None),
        (300, 200, {"falls": 0.3}, "p95_ms fell by 33%, from 300 to 200 (limit 30%)"),
        (300, 900, {"falls": 0.3}, None),
        (0, 5, {"rises": 0.5}, "p95_ms rose, from 0 to 5 (limit 50%)"),
    ],
)
def test_worse_is_judged_by_direction_share_and_size(before, now, limit, words):
    found = judge("p95_ms", before, now, WorseSpec(**limit))
    assert found == (words and f"worse than before: {words}")


@given(NUMBERS, NUMBERS, st.floats(0, 1), st.floats(0, 100))
def test_the_same_number_or_a_better_one_is_never_worse(a, b, share, ignore):
    low, high = sorted((a, b))
    assert judge("x", high, low, WorseSpec(rises=share, ignore=ignore)) is None
    assert judge("x", low, high, WorseSpec(falls=share, ignore=ignore)) is None


def test_a_probe_that_got_worse_fails_and_shows_both_numbers():
    probe = ProbeSpec.model_validate({"use": "steady-load"})
    found = compare(result(p95_ms=400), probe, result(p95_ms=100, gone=1))
    assert found.status == "fail" and "from 100 to 400" in found.summary[0]
    assert found.baseline == {"p95_ms": 100}
    assert "was 100" in html(report(found))


def test_a_new_probe_has_nothing_to_compare_with():
    probe = ProbeSpec.model_validate({"use": "steady-load"})
    assert compare(result(p95_ms=400), probe, None) == result(p95_ms=400)


def test_last_finds_the_newest_pass_of_each_probe(tmp_path):
    runs = [
        ("1", report(result(p95_ms=1))),
        ("2", report(result(p95_ms=2))),
        ("3", report(result("fail", p95_ms=3))),
        ("4", report(result(p95_ms=4), subject="shop sabotage")),
    ]
    for name, one in runs:
        save(one, tmp_path / name)
    (tmp_path / "5").mkdir()
    (tmp_path / "5" / "report.json").write_text("{}")
    assert load_baseline("last", tmp_path)["steady-load"].metrics == {"p95_ms": 2}
    assert load_baseline(str(tmp_path / "1"), tmp_path)["steady-load"].metrics == {"p95_ms": 1}


@pytest.mark.parametrize("against", ["last", "missing.json"])
def test_no_earlier_run_says_so(against, tmp_path):
    with pytest.raises(ConfigError, match="earlier"):
        load_baseline(against, tmp_path)


@pytest.mark.parametrize("limit", [{}, {"rises": 1, "falls": 1}])
def test_a_number_gets_worse_in_one_direction(limit):
    with pytest.raises(ValidationError, match="give one"):
        WorseSpec(**limit)
