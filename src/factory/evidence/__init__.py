"""Run records and evidence manifests: what ran, why, what it proved, and digests."""

from factory.evidence.coverage import criterion_coverage, with_junit
from factory.evidence.manifest import pr_body
from factory.evidence.recorder import (
    RUNS_DIR,
    RunRecorder,
    list_runs,
    load_record,
    load_statement,
    verify_run,
)

__all__ = [
    "RUNS_DIR",
    "RunRecorder",
    "criterion_coverage",
    "list_runs",
    "load_record",
    "load_statement",
    "pr_body",
    "verify_run",
    "with_junit",
]
