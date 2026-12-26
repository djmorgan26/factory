"""Worker conformance: what every adapter must do. Runs against real Docker sandboxes.

Each scenario is a task a model could read. An adapter entry turns a scenario
into a worker. The scripted test worker gets a fixed script; a real agent harness
runs for real against a scripted model, so this costs nothing and repeats exactly.
Add every new adapter to HARNESSES.
"""

import hashlib
import shlex
import tempfile
from pathlib import Path

import pytest

from factory.config import SandboxSpec, WorkersSpec
from factory.contracts import HandoffNote, Task, WorkerResult
from factory.sandbox import open_sandbox
from factory.workers import Worker, create_worker, run_worker
from factory.workers.scripted_model import scripted_model, write_file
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

HARNESSES = ("deepagents", "pi")
KEY_ENV = "FACTORY_TEST_MODEL_KEY"


def as_shell(step: Write | Run) -> str:
    return (
        write_file(step.path, step.content) if isinstance(step, Write) else shlex.join(step.command)
    )


@pytest.fixture
def model(monkeypatch):
    scripts = {SCENARIOS[k].title: [as_shell(s) for s in steps] for k, steps in SCRIPTS.items()}
    with scripted_model(scripts) as server:
        monkeypatch.setenv(KEY_ENV, server.key)
        yield server


@pytest.fixture(params=["scripted", *HARNESSES])
def worker_for(request, model):
    if request.param == "scripted":
        return lambda scenario, **_: ScriptedWorker(SCRIPTS[scenario])

    def build(scenario, **limits):
        endpoint = {"base_url": model.base_url, "name": "scripted", "api_key_env": KEY_ENV}
        return create_worker(WorkersSpec(adapter=request.param, model=endpoint, **limits))

    return build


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
    with open_sandbox(project, SandboxSpec(), needs=worker.needs) as sandbox:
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
    limit = 8  # a harness needs a few seconds to reach the slow step
    result, _ = attempt(worker_for("slow"), "slow", project, timeout_s=limit)
    assert result.status == "timeout"
    assert result.duration_s < limit + 30


def test_hosts_off_the_allowlist_are_unreachable(worker_for, project):
    result, egress = attempt(worker_for("egress"), "egress", project)
    assert result.status != "done" or "page.html" not in result.diff
    allowed = {e["reason"] for e in egress if e["allowed"]}
    assert allowed <= {"model door"}, "the allowlist is empty"
    assert any(e["host"] == BLOCKED_HOST and not e["allowed"] for e in egress)


@pytest.mark.parametrize("harness", HARNESSES)
def test_a_harness_stops_at_the_model_call_limit(harness, model):
    endpoint = {"base_url": model.base_url, "name": "scripted", "api_key_env": KEY_ENV}
    spec = WorkersSpec(adapter=harness, model=endpoint, max_model_calls=1)
    with tempfile.TemporaryDirectory() as folder:
        Path(folder, "app.py").write_text("print('hi')\n")
        result, _ = attempt(create_worker(spec), "edit", Path(folder))
    assert result.status == "failed" and model.calls == 1, result.summary


def test_the_model_key_never_enters_the_sandbox(model, project):
    endpoint = {"base_url": model.base_url, "name": "scripted", "api_key_env": KEY_ENV}
    worker = create_worker(WorkersSpec(adapter="pi", model=endpoint))
    with open_sandbox(project, SandboxSpec(), needs=worker.needs) as sandbox:
        run_worker(worker, SCENARIOS["edit"], sandbox, 120)
        search = f"env; cat /proc/[0-9]*/environ; grep -rs '{model.key}' /tmp /work /home"
        seen = sandbox.exec(["sh", "-c", search]).output
        host = model.base_url.split("/")[2].split(":")[1]
        direct = f"http://host.docker.internal:{host}/v1/models"
        around = ["python", "-c", f"import urllib.request as u; u.urlopen('{direct}', timeout=5)"]
        assert not sandbox.exec(around).ok, "only the model door reaches the model"
    assert model.key not in seen


def test_deep_agents_brings_the_projects_notes_and_skills(model, project):
    (project / "AGENTS.md").write_text("Always say plover.\n")
    skill = project / ".agents" / "skills" / "ferry"
    skill.mkdir(parents=True)
    text = "---\nname: ferry\ndescription: Crosses the wide river.\n---\n\nSECRET-STEP\n"
    (skill / "SKILL.md").write_text(text)
    endpoint = {"base_url": model.base_url, "name": "scripted", "api_key_env": KEY_ENV}
    result, _ = attempt(
        create_worker(WorkersSpec(adapter="deepagents", model=endpoint)), "edit", project
    )
    first = str(model.requests[0]["messages"])
    tools = {t["function"]["name"] for t in model.requests[0]["tools"]}
    assert result.status == "done", result.summary
    assert "Always say plover." in first, "AGENTS.md is always loaded"
    assert "Crosses the wide river." in first and "SECRET-STEP" not in first, "loaded on demand"
    assert {"execute", "read_file", "write_file", "edit_file", "task"} <= tools
