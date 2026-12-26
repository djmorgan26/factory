"""Evidence of a readiness run: complete, tied to the exact image, and broken by any edit."""

import shutil
import subprocess
from datetime import UTC, datetime

import pytest

from factory.cli import main
from factory.config import ConfigError, ProjectConfig
from factory.contracts import CheckReport, CheckResult, EvidenceStatement, ResourceDescriptor
from factory.readiness import evidence, report

IMAGE = ResourceDescriptor(name="shop:1", digest={"sha256": "ab" * 32})
CONFIG = {
    "project": {"name": "shop"},
    "requirements": [
        {"id": "LOAD-1", "text": "answers in time"},
        {"id": "UP-1", "text": "survives a restart"},
        {"id": "SEC-1", "text": "keeps data private"},
        {"id": "WEB-1", "text": "works with a keyboard"},
    ],
    "readiness": {
        "port": 80,
        "probes": [
            {"use": "steady-load", "proves": ["LOAD-1"], "env": {"BODY": "private words"}},
            {"use": "lost-replicas", "proves": ["UP-1"]},
            {"use": "site-attack-scan", "proves": ["SEC-1"]},
        ],
    },
}


def result(name, status, proves):
    return CheckResult(
        name=name, kind="load", command=["k6"], status=status, exit_code=0, duration_s=1,
        summary=[], output="", metrics={"p95_ms": 12.5}, proves=proves, files=[],
    )  # fmt: skip


@pytest.fixture
def saved(tmp_path):
    config = ProjectConfig.model_validate(CONFIG)
    statuses = ("pass", "fail", "error")
    results = [
        result(p.name, status, p.proves)
        for p, status in zip(config.readiness.probes, statuses, strict=True)
    ]
    run = CheckReport(
        subject="shop readiness", status="fail", started_at=datetime.now(UTC), duration_s=3,
        results=results, requirements=evidence.requirement_results(config, results),
    )  # fmt: skip
    folder = tmp_path / ".factory" / "readiness" / "run-1"
    report.save(run, folder)
    evidence.write(tmp_path, config, run, folder, IMAGE, [])
    return config, folder


def test_every_listed_requirement_is_proven_failed_or_not_tested(saved):
    _, folder = saved
    said = EvidenceStatement.model_validate_json((folder / evidence.EVIDENCE_FILE).read_bytes())
    found = {c.id: c.status for c in said.predicate.criteria}
    # A probe that could not run (SEC-1) says nothing, and nothing is not a pass.
    assert found == {"LOAD-1": "pass", "UP-1": "fail", "SEC-1": "untested", "WEB-1": "untested"}
    page = (folder / "report.html").read_text(encoding="utf-8")
    assert "WEB-1: works with a keyboard" in page and "Not tested" in page


def test_the_evidence_holds_the_image_the_limits_and_the_results(saved):
    _, folder = saved
    text = (folder / evidence.EVIDENCE_FILE).read_text(encoding="utf-8")
    said = EvidenceStatement.model_validate_json(text)
    assert said.subject[0] == IMAGE
    load = said.predicate.checks[0]
    assert load.limits["MAX_P95_MS"] == "500" and load.metrics == {"p95_ms": 12.5}
    assert "private words" not in text, "request bodies do not belong in evidence"


@pytest.mark.parametrize("name", ["report.json", "report.html", "junit.xml", "report.md"])
def test_an_edited_or_missing_file_is_noticed(saved, name):
    config, folder = saved
    assert evidence.verify(config, folder) == []
    (folder / name).write_text((folder / name).read_text(encoding="utf-8") + " ", encoding="utf-8")
    assert evidence.verify(config, folder) == [f"{name} was changed after the run"]
    (folder / name).unlink()
    assert evidence.verify(config, folder) == [f"missing {name}"]


def test_changing_a_result_in_the_evidence_alone_is_noticed(saved):
    config, folder = saved
    path = folder / evidence.EVIDENCE_FILE
    path.write_text(path.read_text().replace('"p95_ms": 12.5', '"p95_ms": 2.5'), encoding="utf-8")
    problems = evidence.verify(config, folder)
    assert problems == ["the evidence and the report give different results"]


def test_evidence_that_points_outside_its_folder_is_refused(saved):
    config, folder = saved
    (folder.parent / "report.md").write_text("x")
    path = folder / evidence.EVIDENCE_FILE
    path.write_text(path.read_text().replace('"report.md"', '"../report.md"'), encoding="utf-8")
    assert evidence.verify(config, folder) == ["missing ../report.md"]


def test_a_signature_counts_only_for_the_signer_you_name(saved, monkeypatch):
    config, folder = saved
    assert "not signed" in evidence.verify(config, folder, repository="me/shop")[0]
    (folder / evidence.SIGNATURE_FILE).write_text("{}")
    calls = []

    def ran(command, **_):
        calls.append(command)
        return subprocess.CompletedProcess(command, 1, "", "wrong repository")

    monkeypatch.setattr(evidence.subprocess, "run", ran)
    problems = evidence.verify(config, folder, repository="me/shop")
    assert problems == ["the signature does not hold: wrong repository"]
    assert calls[0][-6:-2] == ["github", "--repository", "me/shop", "--bundle"]


def test_edited_evidence_is_never_signed(saved):
    config, folder = saved
    (folder / "report.json").write_text("{}")
    with pytest.raises(ConfigError, match="not signing"):
        evidence.sign(config, folder)


def test_one_command_verifies_the_newest_run(saved, tmp_path, capsys):
    (tmp_path / "factory.toml").write_text('[project]\nname = "shop"\n')
    assert main(["readiness", "verify", "--root", str(tmp_path)]) == 0
    shown = capsys.readouterr().out
    assert (
        "FAILED      UP-1: survives a restart" in shown and "who made it was not checked" in shown
    )
    shutil.rmtree(tmp_path / ".factory")
    assert main(["readiness", "verify", "--root", str(tmp_path)]) != 0


def test_a_requirement_nobody_listed_is_a_config_error():
    probes = [{"use": "steady-load", "proves": ["LOAD-9"]}]
    with pytest.raises(ValueError, match="LOAD-9 is not in"):
        ProjectConfig.model_validate({**CONFIG, "readiness": {"port": 80, "probes": probes}})
