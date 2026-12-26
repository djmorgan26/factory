"""Test tooling: a worker that follows a fixed script instead of a model.

It lets the conformance suite and the parallel runner be tested without any
model, cost or sign-in. It is never registered as an adapter for real runs.
"""

from __future__ import annotations

import base64
import time
from collections.abc import Sequence
from dataclasses import dataclass, field

from factory.contracts import HandoffNote, Task
from factory.sandbox.base import Sandbox, SandboxNeeds
from factory.workers.base import WorkerOutput

# Writes a file from base64 so any content survives the trip through argv.
_WRITE = 'mkdir -p "$(dirname "$1")" && printf %s "$2" | base64 -d > "$1"'


@dataclass(frozen=True)
class Write:
    path: str
    content: str


@dataclass(frozen=True)
class Run:
    command: list[str]


Step = Write | Run


@dataclass
class ScriptedWorker:
    """Runs its steps in order inside the sandbox and stops at the first failure."""

    steps: list[Step] = field(default_factory=list)
    name: str = "scripted"
    needs: SandboxNeeds = field(default_factory=SandboxNeeds)

    def run(
        self, task: Task, sandbox: Sandbox, timeout_s: float, feedback: Sequence[str] = ()
    ) -> WorkerOutput:
        deadline = time.monotonic() + timeout_s
        done: list[str] = []
        for step in self.steps:
            left = deadline - time.monotonic()
            if left <= 0:
                return self._output("timeout", f"ran out of time after {len(done)} step(s)", done)
            if isinstance(step, Write):
                encoded = base64.b64encode(step.content.encode()).decode()
                command, label = ["sh", "-c", _WRITE, "write", step.path, encoded], step.path
            else:
                command, label = step.command, " ".join(step.command)
            result = sandbox.exec(command, timeout_s=left)
            if result.timed_out:
                return self._output("timeout", f"timed out on: {label}", done)
            if not result.ok:
                tail = result.output.strip().splitlines()[-3:]
                return self._output("failed", f"exit {result.exit_code} on: {label}", done, tail)
            done.append(label)
        return self._output("done", f"ran {len(done)} step(s)", done)

    def _output(
        self, status, summary: str, done: list[str], risks: list[str] | None = None
    ) -> WorkerOutput:
        left = [s.path if isinstance(s, Write) else " ".join(s.command) for s in self.steps]
        return WorkerOutput(
            status=status,
            summary=summary,
            handoff=HandoffNote(
                what_changed=done,
                what_is_left=left[len(done) :],
                risks=risks or [],
                next_step="run the checks" if status == "done" else "fix the failing step",
            ),
        )
