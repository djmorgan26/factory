"""The `Worker` interface: a task goes in, a result and a handoff note come out."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Protocol

from factory.contracts import HandoffNote, Task, Usage, WorkerResult, WorkerStatus
from factory.sandbox.base import Sandbox


class WorkerError(Exception):
    """A worker could not be created. The message says what to fix."""


@dataclass(frozen=True)
class WorkerOutput:
    """What an adapter reports. The harness adds what it measures (diff and duration)."""

    status: WorkerStatus
    summary: str
    handoff: HandoffNote
    usage: Usage | None = None


class Worker(Protocol):
    """What every worker provides, whatever drives it (a scripted list, Claude Code, Pi).

    A worker changes files only through `sandbox.exec`: it runs inside the sandbox
    and never on the host. It must return within `timeout_s`, with status
    `timeout` when it ran out of time.
    """

    name: str

    def run(self, task: Task, sandbox: Sandbox, timeout_s: float) -> WorkerOutput: ...


def run_worker(worker: Worker, task: Task, sandbox: Sandbox, timeout_s: float) -> WorkerResult:
    """Run a worker on a task in an open sandbox. A worker that raises gets status `error`."""
    start = time.monotonic()
    try:
        out = worker.run(task, sandbox, timeout_s)
    except Exception as exc:  # one broken worker must never take the caller down
        out = WorkerOutput(
            status="error",
            summary=f"{type(exc).__name__}: {exc}",
            handoff=HandoffNote(
                what_changed=[],
                what_is_left=[task.title],
                risks=["the worker stopped with an error; any changes are partial"],
                next_step="read the error and retry",
            ),
        )
    duration = time.monotonic() - start
    return WorkerResult(
        task_id=task.id,
        worker=worker.name,
        status=out.status,
        summary=out.summary,
        diff=sandbox.diff(),
        duration_s=round(duration, 3),
        usage=out.usage,
        handoff=out.handoff,
    )
