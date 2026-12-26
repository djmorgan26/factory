"""Compare a run with an earlier one, so a change that makes the app worse fails even when
every limit is still met. Numbers from different machines should not be compared."""

from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError

from factory.config import ConfigError, ProbeSpec, WorseSpec
from factory.contracts import CheckReport, CheckResult

LAST = "last"


def load_baseline(against: str, reports: Path) -> dict[str, CheckResult]:
    """Earlier results by probe name, from a saved report or from this machine's own runs."""
    if against != LAST:
        path = Path(against)
        path = path / "report.json" if path.is_dir() else path
        try:
            report = CheckReport.model_validate_json(path.read_bytes())
        except (OSError, ValidationError) as problem:
            raise ConfigError(f"cannot read the earlier report {path}: {problem}") from None
        return {r.name: r for r in report.results}
    found: dict[str, CheckResult] = {}
    for path in sorted(reports.glob("*/report.json"), reverse=True):  # newest first
        try:
            report = CheckReport.model_validate_json(path.read_bytes())
        except ValidationError:
            continue  # written by an older version
        if not report.subject.endswith(" sabotage"):
            for result in report.results:
                if result.status == "pass":  # a run that failed is not a level to keep
                    found.setdefault(result.name, result)
    if not found:
        raise ConfigError("no earlier passing run on this machine to compare with")
    return found


def compare(result: CheckResult, probe: ProbeSpec, before: CheckResult | None) -> CheckResult:
    """The result with the earlier numbers beside it, failed if any got too much worse."""
    if before is None:
        return result
    problems = [
        problem
        for name, limit in probe.worse_if.items()
        if name in result.metrics and name in before.metrics
        if (problem := judge(name, before.metrics[name], result.metrics[name], limit))
    ]
    changed = {"baseline": {k: v for k, v in before.metrics.items() if k in result.metrics}}
    if problems and result.status == "pass":
        changed |= {"status": "fail", "summary": [*problems, *result.summary]}
    return result.model_copy(update=changed)


def judge(name: str, before: float, now: float, limit: WorseSpec) -> str | None:
    """What got worse, in words, or None. Changes smaller than `ignore` are noise."""
    change = now - before
    if limit.falls is not None:
        change, word, share = -change, "fell", limit.falls
    else:
        word, share = "rose", limit.rises
    if change <= limit.ignore or change <= abs(before) * share:
        return None
    amount = f" by {change / abs(before):.0%}" if before else ""
    return (
        f"worse than before: {name} {word}{amount}, from {before:g} to {now:g} (limit {share:.0%})"
    )
