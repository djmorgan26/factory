"""Parallel runs on the practice app: real sandboxes, real hidden tests, no model.

The scripted worker writes each task's known-good fix, so those tasks must pass.
A failing, a timing-out and a crashing task run alongside to prove isolation.
"""

import time

import pytest
from conftest import PRACTICE_APP

from factory.config import load_config
from factory.contracts import TaskAttempt
from factory.sandbox import SandboxNeeds
from factory.tasks import find_task
from factory.workers.parallel import Job, run_parallel
from factory.workers.testing import Run, ScriptedWorker, Write

pytestmark = pytest.mark.docker

SOLVED = ["T01", "T03", "T04"]


def solution_script(bundle) -> list[Write]:
    root = bundle.solution_dir
    return [
        Write(p.relative_to(root).as_posix(), p.read_text(encoding="utf-8"))
        for p in sorted(root.rglob("*"))
        if p.is_file()
    ]


class Crashing:
    name = "crashing"
    needs = SandboxNeeds()

    def run(self, task, sandbox, timeout_s, feedback=()):
        raise RuntimeError("adapter crashed")


def test_tasks_run_in_parallel_and_fail_in_isolation():
    config = load_config(PRACTICE_APP)
    bundle = {tid: find_task(PRACTICE_APP, config, tid) for tid in [*SOLVED, "T02", "T05", "T06"]}
    t02_partial = [w for w in solution_script(bundle["T02"]) if w.path.startswith("data/")]
    jobs = [Job(bundle[tid], ScriptedWorker(solution_script(bundle[tid]))) for tid in SOLVED]
    jobs += [
        Job(bundle["T02"], ScriptedWorker(t02_partial)),
        Job(bundle["T05"], ScriptedWorker([Run(["sleep", "600"])]), timeout_s=5),
        Job(bundle["T06"], Crashing()),
    ]

    start = time.monotonic()
    attempts = run_parallel(PRACTICE_APP, config, jobs)
    wall = time.monotonic() - start

    by_id = {a.task_id: a for a in attempts}
    for tid in SOLVED:
        a = by_id[tid]
        assert a.status == "pass", f"{tid}: {a.reason}\n{a.evaluation}"
        assert a.evaluation and {r.name for r in a.evaluation.results} == {"lint", "test"}
    assert by_id["T02"].status == "fail" and by_id["T02"].reason == "checks failed: test"
    assert by_id["T05"].status == "timeout" and by_id["T05"].evaluation is None
    assert by_id["T06"].status == "error" and "adapter crashed" in by_id["T06"].reason
    for a in attempts:
        TaskAttempt.model_validate_json(a.model_dump_json())

    total = sum(a.duration_s for a in attempts)
    lines = [f"  {a.task_id} {a.status:8} {a.duration_s:6.1f}s  {a.reason}" for a in attempts]
    lines.append(
        f"  wall {wall:.1f}s vs sum of tasks {total:.1f}s "
        f"({total / wall:.1f}x, max_parallel={config.workers.max_parallel})"
    )
    print("\n" + "\n".join(lines))
    assert wall < total * 0.75, "tasks did not run in parallel"
