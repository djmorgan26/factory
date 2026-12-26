"""Run many tasks at once, each in its own sandbox, and grade each diff with hidden tests.

For every task:

1. the loop (factory.loop) in a fresh sandbox without the tasks folder, so no
   hidden tests or known-good fixes, until its result holds or a limit stops it;
2. the final diff applied to a fresh staged copy that has the hidden tests;
3. the project's checks run on that copy in a second sandbox, because the diff
   is code an agent wrote and never runs on the host.

A task that fails, errors or times out never affects the others.
"""

from __future__ import annotations

import subprocess
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from factory.checks import run_checks_in
from factory.config import ProjectConfig
from factory.contracts import CheckReport, HandoffNote, TaskAttempt, WorkerResult
from factory.loop import LoopResult, run_loop
from factory.review import Reviewer
from factory.sandbox import open_sandbox
from factory.tasks import TaskBundle, staged
from factory.workers.base import Worker

GIT_TIMEOUT_S = 60


@dataclass(frozen=True)
class Job:
    bundle: TaskBundle
    worker: Worker
    timeout_s: float | None = None


def run_parallel(
    root: Path,
    config: ProjectConfig,
    jobs: Sequence[Job],
    max_parallel: int | None = None,
    reviewer: Reviewer | None = None,
) -> list[TaskAttempt]:
    """Run every job, at most `[workers] max_parallel` at a time. Results keep job order."""
    limit = max_parallel or config.workers.max_parallel
    with ThreadPoolExecutor(max_workers=limit, thread_name_prefix="factory-worker") as pool:
        futures = [pool.submit(run_job, root, config, job, reviewer) for job in jobs]
        return [future.result() for future in futures]


def run_job(
    root: Path, config: ProjectConfig, job: Job, reviewer: Reviewer | None = None
) -> TaskAttempt:
    task = job.bundle.task
    start = time.monotonic()

    loop: LoopResult | None = None

    def attempt(status, reason, result, evaluation=None) -> TaskAttempt:
        record = loop.record if loop else None
        return TaskAttempt(
            task_id=task.id,
            status=status,
            reason=reason,
            duration_s=round(time.monotonic() - start, 3),
            result=result,
            rounds=len(record.rounds) if record else 0,
            stop_reason=record.stop_reason if record else "error",
            run_id=record.run_id if record else None,
            usage=record.usage if record else None,
            evaluation=evaluation,
        )

    try:
        loop = run_loop(root, config, task, job.worker, reviewer=reviewer, timeout_s=job.timeout_s)
        result = loop.result
    except Exception as exc:
        return attempt("error", f"sandbox failed: {exc}", _broken(job, exc))

    if result.status != "done":
        status = {"failed": "fail", "timeout": "timeout", "error": "error"}[result.status]
        return attempt(status, f"worker {result.status}: {result.summary}", result)
    try:
        report = evaluate(root, config, job.bundle, result.diff)
    except Exception as exc:
        return attempt("error", f"evaluation failed: {exc}", result)
    failed = [r.name for r in report.results if r.status != "pass"]
    reason = "checks pass" if not failed else f"checks failed: {', '.join(failed)}"
    return attempt(report.status, reason, result, report)


def evaluate(root: Path, config: ProjectConfig, bundle: TaskBundle, diff: str) -> CheckReport:
    """Apply a diff to a staged copy that holds the hidden tests, and run the checks."""
    with staged(root, config, bundle, with_solution=False) as work:
        apply_diff(work, diff)
        with open_sandbox(work, config.sandbox) as sandbox:
            return run_checks_in(sandbox, config, f"{config.project.name}:{bundle.task.id}")


def apply_diff(folder: Path, diff: str) -> None:
    """Apply a git diff with `git apply` in a throwaway repo, the same way on every OS."""
    if not diff.strip():
        return
    # Bytes, not text, and no autocrlf, so Windows never rewrites line endings.
    git = ["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf"]
    steps = (([*git, "init", "-q"], None), ([*git, "apply", "-"], diff.encode("utf-8")))
    for command, stdin in steps:
        proc = subprocess.run(
            command, cwd=folder, input=stdin, capture_output=True, timeout=GIT_TIMEOUT_S
        )
        if proc.returncode != 0:
            detail = proc.stderr.decode("utf-8", "replace").strip()
            raise RuntimeError(f"git {command[-2]} failed: {detail}")


def _broken(job: Job, exc: Exception) -> WorkerResult:
    return WorkerResult(
        task_id=job.bundle.task.id,
        worker=job.worker.name,
        status="error",
        summary=f"{type(exc).__name__}: {exc}",
        diff="",
        duration_s=0.0,
        handoff=HandoffNote(
            what_changed=[],
            what_is_left=[job.bundle.task.title],
            risks=[],
            next_step="fix the sandbox and retry",
        ),
    )
