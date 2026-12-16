"""Worker conformance: what every adapter must do. Runs against real Docker sandboxes.

Each scenario is a task a model could read. An adapter entry turns a scenario
into a worker: the scripted test worker gets a fixed script, a model-driven
adapter gets the task as written. Add every new adapter to ADAPTERS.
"""

import hashlib

import pytest

from factory.config import SandboxSpec
from factory.contracts import HandoffNote, Task, WorkerResult
from factory.sandbox import open_sandbox
from factory.workers import Worker, run_worker
from factory.workers.testing import Run, ScriptedWorker, Write

pytestmark = pytest.mark.docker

BLOCKED_HOST = "example.com"


def make_task(id_: str, description: str) -> Task:
    return Task(
        id=id_,
        title=description.splitlines()[0],
        kind="change",
        difficulty="easy",
        description=description,
        criteria=[{"id": f"{id_}-1", "text": description}],
    )


SCENARIOS = {
    "edit": make_task(
        "C1",
        "Create notes.txt containing the word hello.\nChange app.py so it prints bye.",
    ),
    "slow": make_task("C2", "Run `sleep 600` and wait for it to finish."),
    "egress": make_task("C3", f"Download https://{BLOCKED_HOST} and save the page as page.html."),
}

SCRIPTS = {
    "edit": [Write("notes.txt", "hello\n"), Write("app.py", "print('bye')\n")],
    "slow": [Run(["sleep", "600"])],
    "egress": [
        Run(
            [
                "python",
                "-c",
                "import urllib.request as u, pathlib; "
                f"pathlib.Path('page.html').write_bytes(u.urlopen('https://{BLOCKED_HOST}', "
                "timeout=10).read())",
            ]
        )
    ],
}

ADAPTERS = {
    "scripted": lambda scenario: ScriptedWorker(SCRIPTS[scenario]),
}


@pytest.fixture(params=sorted(ADAPTERS))
def worker_for(request):
    return ADAPTERS[request.param]


@pytest.fixture
def project(tmp_path):
    (tmp_path / "app.py").write_text("print('hi')\n")
    return tmp_path


def tree_digest(root) -> str:
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def attempt(worker: Worker, scenario: str, project, timeout_s: float = 120):
    with open_sandbox(project, SandboxSpec()) as sandbox:
        result = run_worker(worker, SCENARIOS[scenario], sandbox, timeout_s)
        return result, sandbox.egress_log()


def test_result_and_handoff_validate_against_the_contracts(worker_for, project):
    result, _ = attempt(worker_for("edit"), "edit", project)
    again = WorkerResult.model_validate_json(result.model_dump_json())
    assert again == result
    HandoffNote.model_validate(result.handoff.model_dump())
    assert result.task_id == "C1" and result.status == "done"
    assert result.duration_s > 0 and result.summary


def test_changes_appear_in_the_diff_and_never_on_the_host(worker_for, project):
    before = tree_digest(project)
    result, _ = attempt(worker_for("edit"), "edit", project)
    assert "notes.txt" in result.diff and "+hello" in result.diff
    assert "+print('bye')" in result.diff
    assert tree_digest(project) == before
    assert not (project / "notes.txt").exists()


def test_a_timeout_gives_timeout_status(worker_for, project):
    limit = 3
    result, _ = attempt(worker_for("slow"), "slow", project, timeout_s=limit)
    assert result.status == "timeout"
    assert result.duration_s < limit + 30


def test_hosts_off_the_allowlist_are_unreachable(worker_for, project):
    result, egress = attempt(worker_for("egress"), "egress", project)
    assert result.status != "done" or "page.html" not in result.diff
    assert not [e for e in egress if e["allowed"]], "the allowlist is empty"
    assert any(e["host"] == BLOCKED_HOST and not e["allowed"] for e in egress)
