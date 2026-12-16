"""Record and replay runs of practice tasks, with no worker involved.

`record_task_run` is the "fake run" of phase 0: it stages a task (optionally with
its known-good fix as the run's diff), runs the checks and records the result.
`replay` stages the same task, applies a recorded diff and runs the checks again,
so a failed run can be reproduced from its record alone.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from factory.checks import run_checks
from factory.config import ConfigError, ProjectConfig
from factory.contracts import CheckReport, CriterionResult, Round, RunRecord, Task
from factory.evidence.coverage import criterion_coverage, with_junit
from factory.evidence.manifest import DIFF_FILE
from factory.evidence.recorder import RunRecorder, load_record, run_dir
from factory.evidence.workspace import apply_diff, diff_since, snapshot
from factory.tasks import TaskBundle, find_task, staged


def run_task_checks(
    work: Path, config: ProjectConfig, task: Task, subject: str
) -> tuple[CheckReport, list[CriterionResult]]:
    """Run every check in a staged copy and map the task's criteria to results."""
    with tempfile.TemporaryDirectory(prefix="factory-junit-", ignore_cleanup_errors=True) as tmp:
        out = Path(tmp)
        report = run_checks(work, with_junit(config, out), subject=subject)
        return report, criterion_coverage(task.criteria, sorted(out.glob("*.xml")), work)


def record_task_run(
    root: Path, config: ProjectConfig, bundle: TaskBundle, with_solution: bool
) -> RunRecord:
    """Record one round on a task: as shipped (an empty diff), or with its fix as the diff."""
    with RunRecorder(root, config, task=bundle.task) as recorder:
        with staged(root, config, bundle, with_solution=False) as work:
            base = snapshot(work)
            if with_solution:
                shutil.copytree(bundle.solution_dir, work, dirs_exist_ok=True)
            recorder.set_diff(diff_since(work, base), tree=work)
            subject = f"{config.project.name}:{bundle.task.id}:{recorder.run_id}"
            recorder.add_round(*run_task_checks(work, config, bundle.task, subject))
    return recorder.record


def replay(root: Path, config: ProjectConfig, run_id: str) -> tuple[RunRecord, Round]:
    """Apply a run's recorded diff to a fresh copy of its task and run the checks again."""
    record = load_record(root, run_id)
    if record.task_id is None:
        raise ConfigError(f"run {run_id} has no task, so there is nothing to replay it on")
    bundle = find_task(root, config, record.task_id)
    diff = (run_dir(root, run_id) / DIFF_FILE).read_bytes()
    with staged(root, config, bundle, with_solution=False) as work:
        apply_diff(work, diff)
        subject = f"{config.project.name}:{bundle.task.id}:{run_id}:replay"
        report, criteria = run_task_checks(work, config, bundle.task, subject)
    return record, Round(number=len(record.rounds) or 1, report=report, criteria=criteria)


def differences(record: RunRecord, replayed: Round) -> list[str]:
    """How a replay's results differ from the run's last round; empty if they match."""
    if not record.rounds:
        return ["the run has no rounds to compare with"]
    last = record.rounds[-1]
    then = {r.name: r.status for r in last.report.results}
    then |= {c.id: c.status for c in last.criteria}
    now = {r.name: r.status for r in replayed.report.results}
    now |= {c.id: c.status for c in replayed.criteria}
    return [
        f"{name}: {then.get(name, 'absent')} then, {now.get(name, 'absent')} now"
        for name in sorted(then.keys() | now.keys())
        if then.get(name) != now.get(name)
    ]
