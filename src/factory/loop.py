"""One task, worked until it holds: work, check, review, feed back, and stop for a reason.

Agents only write code and give opinions here. Everything that decides (which files are
off limits, whether checks pass, when to stop) is plain code, so no agent can argue its
way past it. Checks run in a second, fresh sandbox, so nothing the worker did to its own
machine can help them pass.
"""

from __future__ import annotations

import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path

from factory.checks import run_checks_in
from factory.checks.sabotage import changed_lines, sabotage
from factory.config import LoopSpec, ProjectConfig
from factory.contracts import CheckReport, RunRecord, StopReason, Task, Usage, WorkerResult
from factory.evidence.recorder import RunRecorder
from factory.evidence.workspace import changed_files
from factory.review import Reviewer, ReviewError
from factory.sandbox import SandboxError, open_sandbox
from factory.workers.base import Worker, run_worker


@dataclass(frozen=True)
class LoopResult:
    record: RunRecord
    result: WorkerResult  # the last round's

    @property
    def passed(self) -> bool:
        return self.record.stop_reason == "passed"


def run_loop(
    root: Path,
    config: ProjectConfig,
    task: Task,
    worker: Worker,
    *,
    reviewer: Reviewer | None = None,
    timeout_s: float | None = None,
) -> LoopResult:
    """Run rounds until one holds or a limit is hit, and leave a run record and evidence."""
    limit = timeout_s or config.workers.timeout_s
    # Hidden tests and known-good fixes never enter a worker's sandbox.
    exclude = [f"/{config.tasks.dir}"] if config.tasks else []
    feedback: list[str] = []
    seen: list[str] = []
    stop: StopReason = "max_rounds"
    model = getattr(getattr(worker, "spec", None), "model", None)
    with RunRecorder(
        root, config, task, worker=worker.name, model=model.name if model else None
    ) as recorder:
        with open_sandbox(root, config.sandbox, exclude, worker.needs) as sandbox:
            for number in range(1, config.loop.max_rounds + 1):
                result = run_worker(worker, task, sandbox, limit, feedback)
                recorder.set_diff(result.diff)
                add_usage(recorder, result.usage)
                report = check_diff(root, config, task, result.diff, exclude)
                findings = find_problems(config.loop, result, report)
                if not findings and reviewer:
                    try:
                        review = reviewer.review(task, result.diff, report)
                    except ReviewError as exc:
                        findings, stop = [f"review: {exc}"], "error"
                    else:
                        findings = [f"review: {f}" for f in review.findings]
                        add_usage(recorder, review.usage)
                recorder.add_round(report, worker_status=result.status, findings=findings)
                seen.append(fingerprint(findings))
                if stop == "error" or result.status == "error":
                    stop = "error"
                elif not findings:
                    stop = "passed"
                elif over_budget(config.loop, recorder.record.usage):
                    stop = "budget"
                elif is_stuck(seen, config.loop.stuck_after):
                    stop = "stuck"
                elif number < config.loop.max_rounds:
                    feedback = findings
                    continue
                break
            recorder.add_egress(sandbox.egress_log())
        recorder.record.stop_reason = stop
        recorder.finish({"passed": "pass", "error": "error"}.get(stop, "fail"))
    return LoopResult(recorder.record, result)


def check_diff(
    root: Path, config: ProjectConfig, task: Task, diff: str, exclude: Sequence[str] = ()
) -> CheckReport:
    """Apply a diff to a fresh copy of the project and run its checks there."""
    subject = f"{config.project.name}:{task.id}"
    if not diff.strip():
        return CheckReport(
            subject=subject, status="fail", started_at=datetime.now(UTC), duration_s=0, results=[]
        )
    with open_sandbox(root, config.sandbox, exclude) as sandbox:
        applied = sandbox.exec(
            ["git", "apply", "--whitespace=nowarn", "-"], stdin=diff.encode("utf-8")
        )
        if not applied.ok:
            raise SandboxError(f"the worker's diff does not apply: {applied.output.strip()}")
        report = run_checks_in(sandbox, config, subject)
        if config.sabotage.required and report.status == "pass":
            started = time.monotonic()
            result = sabotage(sandbox, config, changed_lines(diff))
            report.results.append(result)
            report.status = "pass" if result.status == "pass" else "fail"
            report.duration_s = round(report.duration_s + time.monotonic() - started, 3)
        return report


def find_problems(spec: LoopSpec, result: WorkerResult, report: CheckReport) -> list[str]:
    """Everything wrong with a round, in words the next round can act on."""
    problems = []
    if result.status != "done":
        problems.append(f"the last attempt stopped early ({result.status}): {result.summary}")
    if not result.diff.strip():
        return [*problems, "no file was changed"]
    for file in protected_changes(result.diff, spec.protected):
        problems.append(f"{file} is protected and was changed: put it back as it was")
    for check in report.results:
        if check.status != "pass":
            lines = [f"check '{check.name}' did not pass ({check.status}):", *check.summary]
            problems.append("\n  ".join(lines))
    return problems


def protected_changes(diff: str, patterns: Sequence[str]) -> list[str]:
    paths = [f.path for f in changed_files(diff.encode("utf-8"))]
    return [path for path in paths if any(fnmatchcase(path, pattern) for pattern in patterns)]


def fingerprint(findings: Sequence[str]) -> str:
    """The findings without numbers, so timings and line shifts do not hide a repeat."""
    return re.sub(r"\d+(\.\d+)?", "#", "\n".join(findings))


def is_stuck(seen: Sequence[str], stuck_after: int) -> bool:
    return len(seen) >= stuck_after and len(set(seen[-stuck_after:])) == 1


def over_budget(spec: LoopSpec, used: Usage | None) -> bool:
    if used is None:
        return False
    tokens = (used.input_tokens or 0) + (used.output_tokens or 0)
    return bool(
        (spec.max_tokens and tokens >= spec.max_tokens)
        or (spec.max_cost_usd and (used.cost_usd or 0) >= spec.max_cost_usd)
    )


def add_usage(recorder: RunRecorder, used: Usage | None) -> None:
    used = used or Usage()  # nothing reported means unknown, never zero
    recorder.add_usage(used.input_tokens, used.output_tokens, used.cost_usd)
