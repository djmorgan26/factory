"""The `Worker` interface: a task goes in, a result and a handoff note come out."""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from factory.contracts import HandoffNote, Task, Usage, WorkerResult, WorkerStatus
from factory.evidence.workspace import changed_files
from factory.sandbox.base import Sandbox, SandboxNeeds


class WorkerError(Exception):
    """A worker could not be created. The message says what to fix."""


@dataclass(frozen=True)
class WorkerOutput:
    """What an adapter reports. The harness adds what it measures (diff and duration)."""

    status: WorkerStatus
    summary: str
    handoff: HandoffNote | None = None  # None: the harness writes it from what it measured
    usage: Usage | None = None


class Worker(Protocol):
    """What every worker provides, whatever drives it (a script, Deep Agents, Pi).

    A worker changes files only through `sandbox.exec`. The agent loop may run on the
    host and send only its tools into the sandbox (Deep Agents), or run inside it (Pi,
    which reaches its model through `sandbox.model_url`). It must return within
    `timeout_s`, with status `timeout` when it ran out of time. One worker serves many
    tasks at once, so it keeps no state between runs.
    """

    name: str
    needs: SandboxNeeds  # what its sandbox must have

    def run(
        self, task: Task, sandbox: Sandbox, timeout_s: float, feedback: Sequence[str] = ()
    ) -> WorkerOutput:
        """Work on the task. `feedback` is what was wrong with the last round's result."""
        ...


def run_worker(
    worker: Worker, task: Task, sandbox: Sandbox, timeout_s: float, feedback: Sequence[str] = ()
) -> WorkerResult:
    """Run a worker on a task in an open sandbox. A worker that raises gets status `error`."""
    start = time.monotonic()
    try:
        out = worker.run(task, sandbox, timeout_s, feedback)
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
    diff = sandbox.diff()
    done = out.status == "done"
    handoff = out.handoff or HandoffNote(
        what_changed=[f"{f.change} {f.path}" for f in changed_files(diff.encode())],
        what_is_left=[] if done else [task.title],
        risks=[] if done else [f"the worker stopped early: {out.status}"],
        next_step="run the checks" if done else "read the summary and retry",
    )
    return WorkerResult(
        task_id=task.id,
        worker=worker.name,
        status=out.status,
        summary=out.summary,
        diff=diff,
        duration_s=round(duration, 3),
        usage=out.usage,
        handoff=handoff,
    )
