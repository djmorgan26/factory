"""Practice tasks: a description, hidden acceptance tests and a known-good fix.

A task folder looks like this:

    tasks/T01-cart-quantity/
        task.toml       the Task contract (title, kind, criteria, ...)
        tests/          hidden tests, copied in only when the task is checked
        solution/       files overlaid on the app to apply the known-good fix

Tasks are staged into a temporary copy of the app, so the original repo is
never touched and the hidden tests never sit where a worker could read them.
"""

from __future__ import annotations

import fnmatch
import shutil
import tempfile
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from factory.checks import run_checks
from factory.config import ConfigError, ProjectConfig, TasksSpec
from factory.contracts import CheckReport, Task

TASK_FILE = "task.toml"


@dataclass(frozen=True)
class TaskBundle:
    task: Task
    path: Path

    @property
    def tests_dir(self) -> Path:
        return self.path / "tests"

    @property
    def solution_dir(self) -> Path:
        return self.path / "solution"


def _spec(config: ProjectConfig) -> TasksSpec:
    if config.tasks is None:
        raise ConfigError("this project has no [tasks] section in factory.toml")
    return config.tasks


def load_tasks(root: Path, config: ProjectConfig) -> list[TaskBundle]:
    tasks_root = root / _spec(config).dir
    bundles = []
    for folder in sorted(p for p in tasks_root.iterdir() if (p / TASK_FILE).is_file()):
        bundles.append(TaskBundle(task=load_task_file(folder / TASK_FILE), path=folder))
    return bundles


def load_task_file(file: Path) -> Task:
    try:
        return Task.model_validate(tomllib.loads(file.read_text(encoding="utf-8")))
    except (tomllib.TOMLDecodeError, ValidationError) as exc:
        raise ConfigError(f"{file} is invalid: {exc}") from None


def find_task(root: Path, config: ProjectConfig, task_id: str) -> TaskBundle:
    for bundle in load_tasks(root, config):
        if bundle.task.id == task_id:
            return bundle
    raise ConfigError(f"no task with id {task_id}")


@contextmanager
def staged(
    root: Path, config: ProjectConfig, bundle: TaskBundle, with_solution: bool
) -> Iterator[Path]:
    """A temporary copy of the app with the hidden tests (and optionally the fix) added."""
    spec = _spec(config)
    with tempfile.TemporaryDirectory(prefix="factory-task-", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp) / "app"

        def ignore(directory: str, names: list[str]) -> set[str]:
            skipped = {n for n in names if any(fnmatch.fnmatch(n, p) for p in spec.exclude)}
            if Path(directory).resolve() == root.resolve():
                skipped.add(spec.dir)
            return skipped

        shutil.copytree(root, work, ignore=ignore)
        if with_solution:
            if not bundle.solution_dir.is_dir():
                raise ConfigError(f"task {bundle.task.id} has no solution folder")
            shutil.copytree(bundle.solution_dir, work, dirs_exist_ok=True)
        if bundle.tests_dir.is_dir():
            shutil.copytree(bundle.tests_dir, work / spec.hidden_tests_into, dirs_exist_ok=True)
        yield work


def expectation(config: ProjectConfig, report: CheckReport, with_solution: bool) -> str | None:
    """Why a verify result is not what a well-formed task should give, or None if it is.

    With the fix, every check passes. As shipped, the hidden tests fail and every
    other check passes, so a task can never "fail" because of something unrelated.
    """
    failed = {r.name for r in report.results if r.status != "pass"}
    if with_solution:
        return f"failed with the fix: {', '.join(sorted(failed))}" if failed else None
    allowed = set(_spec(config).hidden_test_checks)
    if not failed:
        return "passed without the fix, so the hidden tests prove nothing"
    if failed - allowed:
        return f"failed for an unrelated reason: {', '.join(sorted(failed - allowed))}"
    return None


def verify(
    root: Path, config: ProjectConfig, bundle: TaskBundle, with_solution: bool
) -> CheckReport:
    subject = f"{config.project.name}:{bundle.task.id}" + ("+solution" if with_solution else "")
    with staged(root, config, bundle, with_solution) as work:
        return run_checks(work, config, subject=subject)
