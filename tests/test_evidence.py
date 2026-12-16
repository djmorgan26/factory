import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import PRACTICE_APP

from factory.cli import CONTRACTS_DIR, main
from factory.config import ProjectConfig, load_config
from factory.contracts import (
    CheckReport,
    CheckResult,
    Criterion,
    CriterionResult,
    EvidenceStatement,
    RunRecord,
    Task,
)
from factory.evidence import RunRecorder, criterion_coverage, load_statement, pr_body, verify_run
from factory.evidence.practice import differences, record_task_run, replay
from factory.evidence.recorder import RUNS_DIR, list_runs, new_run_id
from factory.evidence.workspace import changed_files, diff_since, sha256, snapshot
from factory.tasks import find_task

TASK = Task(
    id="D1",
    title="Demo",
    kind="bug",
    difficulty="easy",
    description="d",
    criteria=[Criterion(id="D1-1", text="one"), Criterion(id="D1-2", text="two")],
)


@pytest.fixture
def config() -> ProjectConfig:
    return ProjectConfig.model_validate(
        {"project": {"name": "demo"}, "checks": [{"name": "test", "run": ["pytest"]}]}
    )


def report(status: str = "pass") -> CheckReport:
    result = CheckResult(
        name="test",
        kind="pytest",
        command=["pytest"],
        status=status,
        exit_code=0 if status == "pass" else 1,
        duration_s=0.1,
        summary=[],
        output="",
    )
    return CheckReport(
        subject="demo",
        status="pass" if status == "pass" else "fail",
        started_at=datetime.now(UTC),
        duration_s=0.1,
        results=[result],
    )


def criteria(status: str = "pass") -> list[CriterionResult]:
    tests = lambda c: [] if status == "untested" else [f"t.py::{c.id}"]  # noqa: E731
    return [
        CriterionResult(id=c.id, text=c.text, status=status, tests=tests(c)) for c in TASK.criteria
    ]


def make_tree(tmp_path: Path) -> tuple[Path, bytes]:
    """A working copy with one modified, one added and one deleted file, and its diff."""
    work = tmp_path / "work"
    work.mkdir()
    (work / "keep.py").write_text("a = 1\n", encoding="utf-8")
    (work / "gone.py").write_text("b = 2\n", encoding="utf-8")
    base = snapshot(work)
    (work / "keep.py").write_text("a = 2\n", encoding="utf-8")
    (work / "gone.py").unlink()
    (work / "new.py").write_text("c = 3\n", encoding="utf-8")
    return work, diff_since(work, base)


def recorded(tmp_path: Path, config: ProjectConfig) -> tuple[Path, RunRecorder]:
    root = tmp_path / "project"
    root.mkdir()
    work, diff = make_tree(tmp_path)
    with RunRecorder(root, config, task=TASK, worker="fake", model="m1") as rec:
        rec.add_round(report("fail"), criteria("fail"))
        rec.add_round(report("pass"), criteria("pass"))
        rec.add_egress([{"ts": 1.0, "method": "CONNECT", "host": "pypi.org", "port": 443,
                         "allowed": True, "reason": "allowlisted"}])  # fmt: skip
        rec.set_diff(diff, tree=work)
        rec.add_usage(input_tokens=10, output_tokens=5, cost_usd=0.01)
    return root, rec


# Contracts


def test_schemas_are_exported():
    for name in ("run-record", "evidence"):
        assert (CONTRACTS_DIR / f"{name}.schema.json").is_file()
    schema = json.loads((CONTRACTS_DIR / "evidence.schema.json").read_text(encoding="utf-8"))
    assert set(schema["required"]) == {"subject", "predicate"}
    assert schema["properties"]["_type"]["const"] == "https://in-toto.io/Statement/v1"


def test_statement_uses_in_toto_field_names(tmp_path, config):
    root, rec = recorded(tmp_path, config)
    data = json.loads((rec.dir / "evidence.intoto.json").read_text(encoding="utf-8"))
    assert set(data) == {"_type", "subject", "predicateType", "predicate"}
    assert data["_type"] == "https://in-toto.io/Statement/v1"
    assert all(set(s) <= {"name", "digest", "mediaType"} for s in data["subject"])
    assert data["predicate"]["signature"] == "unsigned"
    assert data["predicate"]["approvals"] == []


def test_statement_rejects_subjects_without_digest(tmp_path, config):
    root, rec = recorded(tmp_path, config)
    data = json.loads((rec.dir / "evidence.intoto.json").read_text(encoding="utf-8"))
    EvidenceStatement.model_validate(data)
    for bad in ({**data, "subject": [{"name": "x"}]}, {**data, "subject": []}, {**data, "x": 1}):
        with pytest.raises(ValueError):
            EvidenceStatement.model_validate(bad)


def test_record_validates_and_holds_the_run(tmp_path, config):
    root, rec = recorded(tmp_path, config)
    record = RunRecord.model_validate_json((rec.dir / "run.json").read_bytes())
    assert (record.task_id, record.worker, record.model, record.status) == (
        "D1",
        "fake",
        "m1",
        "pass",
    )
    assert [r.number for r in record.rounds] == [1, 2]
    assert record.egress[0].host == "pypi.org"
    assert record.usage.cost_usd == 0.01
    assert record.versions.factory and record.versions.python
    assert record.ended_at >= record.started_at


# Digests and files


def test_changed_files_and_digests(tmp_path):
    work, diff = make_tree(tmp_path)
    files = {f.path: f for f in changed_files(diff, work)}
    assert {p: f.change for p, f in files.items()} == {
        "keep.py": "modified",
        "gone.py": "deleted",
        "new.py": "added",
    }
    assert files["keep.py"].sha256 == sha256((work / "keep.py").read_bytes())
    assert files["gone.py"].sha256 is None


def test_subjects_are_the_diff_and_existing_changed_files(tmp_path, config):
    root, rec = recorded(tmp_path, config)
    statement = load_statement(root, rec.run_id)
    names = [s.name for s in statement.subject]
    assert names[0] == f"{(RUNS_DIR / rec.run_id).as_posix()}/diff.patch"
    assert sorted(names[1:]) == ["keep.py", "new.py"]
    diff = (rec.dir / "diff.patch").read_bytes()
    assert statement.subject[0].digest == {"sha256": sha256(diff)}


def test_verify_passes_then_catches_a_tampered_diff(tmp_path, config, capsys):
    root, rec = recorded(tmp_path, config)
    assert verify_run(root, rec.run_id, tree=tmp_path / "work") == []
    assert main(["runs", "verify", rec.run_id, "--root", str(root)]) == 0
    with (rec.dir / "diff.patch").open("ab") as handle:
        handle.write(b"+sneaky = True\n")
    problems = verify_run(root, rec.run_id)
    assert any("diff.patch does not match its subject" in p for p in problems)
    assert main(["runs", "verify", rec.run_id, "--root", str(root)]) == 1
    assert "FAIL" in capsys.readouterr().out


def test_verify_catches_an_edited_record_and_changed_files(tmp_path, config):
    root, rec = recorded(tmp_path, config)
    run_json = rec.dir / "run.json"
    run_json.write_bytes(run_json.read_bytes().replace(b'"pass"', b'"fail"'))
    assert any("run.json does not match" in p for p in verify_run(root, rec.run_id))
    (tmp_path / "work" / "new.py").write_text("c = 4\n", encoding="utf-8")
    problems = verify_run(root, rec.run_id, tree=tmp_path / "work")
    assert any("new.py" in p for p in problems)


def test_unfinished_run_has_no_evidence(tmp_path, config):
    rec = RunRecorder(tmp_path, config, task=TASK)
    assert RunRecord.model_validate_json((rec.dir / "run.json").read_bytes()).status == "running"
    assert "no evidence yet" in verify_run(tmp_path, rec.run_id)[0]


def test_an_exception_finishes_the_run_as_error(tmp_path, config):
    with pytest.raises(RuntimeError), RunRecorder(tmp_path, config, task=TASK) as rec:
        rec.add_round(report("pass"), criteria("pass"))
        raise RuntimeError("worker crashed")
    assert rec.record.status == "error"
    assert verify_run(tmp_path, rec.run_id) == []


def test_status_needs_checks_passing_and_criteria_proven(tmp_path, config):
    for check, proven, expected in (
        ("pass", "pass", "pass"),
        ("pass", "untested", "fail"),
        ("fail", "pass", "fail"),
    ):
        rec = RunRecorder(tmp_path, config, task=TASK)
        rec.add_round(report(check), criteria(proven))
        assert rec.finish().status == expected, (check, proven)
    assert RunRecorder(tmp_path, config, task=TASK).finish().status == "error"


def test_run_ids_sort_by_time():
    start = datetime(2026, 1, 1, 23, 59, 59, 999999, tzinfo=UTC)
    times = [start + timedelta(microseconds=n) for n in (0, 1, 10**6, 10**9)]
    ids = [new_run_id(t) for t in times]
    assert sorted(ids) == ids
    assert len(set(ids)) == len(ids)


def test_runs_list_and_show(tmp_path, config, capsys):
    root, rec = recorded(tmp_path, config)
    assert [r.run_id for r in list_runs(root)] == [rec.run_id]
    assert main(["runs", "list", "--root", str(root)]) == 0
    assert rec.run_id in capsys.readouterr().out
    assert main(["runs", "show", rec.run_id, "--root", str(root), "--json"]) == 0
    assert RunRecord.model_validate_json(capsys.readouterr().out).run_id == rec.run_id
    assert main(["runs", "show", rec.run_id, "--root", str(root)]) == 0
    assert "D1-1" in capsys.readouterr().out
    assert main(["runs", "show", "nope", "--root", str(root)]) == 2


def test_runs_are_kept_out_of_git_anywhere(tmp_path, config):
    root, _ = recorded(tmp_path, config)
    assert (root / ".factory" / ".gitignore").read_text(encoding="utf-8") == "*\n"


def test_pr_body_is_generated_from_the_evidence(tmp_path, config):
    root, rec = recorded(tmp_path, config)
    statement = load_statement(root, rec.run_id)
    body = pr_body(statement)
    for heading in ("## Summary", "## Acceptance criteria", "## Checks", "## Evidence"):
        assert heading in body
    assert "| D1-1 one | pass | `t.py::D1-1` |" in body
    assert statement.predicate.run_record.digest["sha256"] in body
    assert "unsigned" in body and "fake (m1)" in body
    assert not any(chr(c) in body for c in (0x2013, 0x2014)), "no en or em dashes"


# Criterion coverage


def test_criteria_map_from_markers_and_junit(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_demo.py").write_text(
        "import pytest\n"
        "@pytest.mark.criterion('D1-1')\n"
        "def test_one(): pass\n"
        "@pytest.mark.criterion('D1-1')\n"
        "@pytest.mark.parametrize('x', [1, 2])\n"
        "def test_one_more(x): pass\n"
        "@pytest.mark.criterion('D1-2')\n"
        "class TestTwo:\n"
        "    def test_two(self): pass\n",
        encoding="utf-8",
    )
    junit = tmp_path / "junit.xml"
    junit.write_text(
        '<testsuites><testsuite name="pytest">'
        '<testcase classname="tests.test_demo" name="test_one"/>'
        '<testcase classname="tests.test_demo" name="test_one_more[1]"/>'
        '<testcase classname="tests.test_demo" name="test_one_more[2]"><skipped/></testcase>'
        '<testcase classname="tests.test_demo.TestTwo" name="test_two"><failure/></testcase>'
        "</testsuite></testsuites>",
        encoding="utf-8",
    )
    extra = Criterion(id="D1-3", text="three")
    results = {r.id: r for r in criterion_coverage([*TASK.criteria, extra], [junit], tmp_path)}
    assert results["D1-1"].status == "pass"
    assert results["D1-1"].tests == [
        "tests/test_demo.py::test_one",
        "tests/test_demo.py::test_one_more[1]",
        "tests/test_demo.py::test_one_more[2]",
    ]
    assert results["D1-2"].status == "fail"
    assert results["D1-2"].tests == ["tests/test_demo.py::TestTwo::test_two"]
    assert results["D1-3"].status == "untested"


# A real practice task, end to end


@pytest.fixture(scope="module")
def practice(tmp_path_factory):
    """A copy of the practice app, so runs never land in the repo."""
    root = tmp_path_factory.mktemp("practice") / "app"
    shutil.copytree(PRACTICE_APP, root, ignore=shutil.ignore_patterns(".venv", ".factory"))
    return root, load_config(root)


@pytest.mark.integration
def test_practice_task_with_its_fix_proves_every_criterion(practice):
    root, config = practice
    record = record_task_run(root, config, find_task(root, config, "T01"), with_solution=True)
    assert record.status == "pass"
    assert {c.id: c.status for c in record.rounds[-1].criteria} == {
        "T01-1": "pass",
        "T01-2": "pass",
    }
    assert [f.path for f in record.diff.files] == ["shop/cart.py"]
    assert verify_run(root, record.run_id) == []
    assert "| T01-1 " in pr_body(load_statement(root, record.run_id))


@pytest.mark.integration
def test_failed_practice_run_replays_from_its_record(practice, capsys):
    root, config = practice
    record = record_task_run(root, config, find_task(root, config, "T01"), with_solution=False)
    assert record.status == "fail"
    assert {c.id: c.status for c in record.rounds[-1].criteria} == {
        "T01-1": "fail",
        "T01-2": "fail",
    }
    original, replayed = replay(root, config, record.run_id)
    assert differences(original, replayed) == []
    assert replayed.report.status == "fail"
    assert main(["runs", "replay", record.run_id, "--root", str(root)]) == 0
    assert "replay matches the record" in capsys.readouterr().out


@pytest.mark.integration
def test_replay_applies_the_recorded_diff(practice):
    root, config = practice
    record = record_task_run(root, config, find_task(root, config, "T01"), with_solution=True)
    original, replayed = replay(root, config, record.run_id)
    assert replayed.report.status == "pass"
    assert differences(original, replayed) == []


def test_cli_lists_runs_command(capsys):
    with pytest.raises(SystemExit):
        main(["runs", "--help"])
    out = capsys.readouterr().out
    for action in ("list", "show", "verify", "replay"):
        assert action in out
