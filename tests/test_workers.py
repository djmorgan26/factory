"""Worker interface, registry, scripted worker and diff apply, without Docker."""

import shutil
import subprocess

import pytest

from factory.config import ProjectConfig, WorkersSpec
from factory.contracts import Task, WorkerResult
from factory.sandbox.base import ExecResult
from factory.workers import WorkerError, adapter_names, create_worker, register, run_worker
from factory.workers.parallel import apply_diff
from factory.workers.testing import Run, ScriptedWorker, Write

TASK = Task(
    id="T9",
    title="t",
    kind="bug",
    difficulty="easy",
    description="d",
    criteria=[{"id": "T9-1", "text": "x"}],
)


class FakeSandbox:
    """Records commands; a command whose first word is in `outcomes` gets that result."""

    name = "fake"

    def __init__(self, outcomes=None):
        self.commands = []
        self.outcomes = outcomes or {}

    def exec(self, command, timeout_s=None, stdin=None):
        self.commands.append((list(command), timeout_s))
        code, timed_out = self.outcomes.get(command[0], (0, False))
        return ExecResult(list(command), code, "boom\n" if code else "", 0.01, timed_out)

    def diff(self):
        return "diff --git a/x b/x\n"

    def egress_log(self):
        return []


def test_workers_default_to_three_at_a_time():
    config = ProjectConfig.model_validate(
        {"project": {"name": "p"}, "checks": [{"name": "c", "run": ["x"]}]}
    )
    assert config.workers.max_parallel == 3
    with pytest.raises(ValueError):
        WorkersSpec(max_parallel=0)


def test_registry_builds_the_configured_adapter():
    register("test-scripted", lambda spec: ScriptedWorker(name="test-scripted"))
    assert "test-scripted" in adapter_names()
    assert create_worker(WorkersSpec(adapter="test-scripted")).name == "test-scripted"
    with pytest.raises(WorkerError, match="already registered"):
        register("test-scripted", lambda spec: ScriptedWorker())
    with pytest.raises(WorkerError, match="unknown worker adapter"):
        create_worker(WorkersSpec(adapter="nope"))
    with pytest.raises(WorkerError, match="no worker adapter"):
        create_worker(WorkersSpec())


def test_scripted_worker_runs_steps_in_the_sandbox():
    sandbox = FakeSandbox()
    worker = ScriptedWorker([Write("a/b.txt", "hi\n"), Run(["true"])])
    result = run_worker(worker, TASK, sandbox, timeout_s=60)
    assert isinstance(result, WorkerResult)
    assert result.status == "done" and result.diff.startswith("diff --git")
    assert result.handoff.what_changed == ["a/b.txt", "true"]
    assert all(0 < limit <= 60 for _, limit in sandbox.commands)


def test_scripted_worker_reports_failure_and_timeout():
    failing = run_worker(
        ScriptedWorker([Run(["false"]), Run(["true"])]),
        TASK,
        FakeSandbox({"false": (1, False)}),
        60,
    )
    assert failing.status == "failed" and failing.handoff.what_is_left == ["false", "true"]
    slow = run_worker(
        ScriptedWorker([Run(["sleep"])]), TASK, FakeSandbox({"sleep": (124, True)}), 60
    )
    assert slow.status == "timeout"


def test_a_worker_that_raises_gets_error_status():
    class Broken:
        name = "broken"

        def run(self, task, sandbox, timeout_s, feedback=()):
            raise RuntimeError("adapter crashed")

    result = run_worker(Broken(), TASK, FakeSandbox(), 60)
    assert result.status == "error" and "adapter crashed" in result.summary


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_apply_diff_uses_git_apply(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "app.py").write_bytes(b"print('hi')\n")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "base"]):
        subprocess.run([*git, *args], cwd=source, check=True)
    (source / "app.py").write_bytes(b"print('bye')\n")
    (source / "new.txt").write_bytes(b"new\n")
    subprocess.run([*git, "add", "-A"], cwd=source, check=True)
    diff = subprocess.run(
        [*git, "diff", "--cached"], cwd=source, check=True, capture_output=True
    ).stdout.decode()

    target = tmp_path / "target"
    target.mkdir()
    (target / "app.py").write_bytes(b"print('hi')\n")
    apply_diff(target, diff)
    assert (target / "app.py").read_bytes() == b"print('bye')\n"
    assert (target / "new.txt").read_bytes() == b"new\n"
    apply_diff(target, "")  # nothing to apply is fine
    with pytest.raises(RuntimeError, match="git apply"):
        apply_diff(target, diff)  # already applied, so it no longer fits
