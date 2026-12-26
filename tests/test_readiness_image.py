"""What is inside an image. The rules need no Docker; the real scans run with the cluster tests."""

import json
import os
from datetime import date, timedelta

import pytest

from factory.config import AcceptSpec, ConfigError, ProbeSpec, load_config
from factory.readiness import image_scan, run_readiness
from factory.readiness.image_scan import Found, judge, read

TODAY = date(2026, 6, 1)
LIMITS = {"severity": "HIGH", "license": "CRITICAL", "only_fixable": True}
OLD = Found("vulnerability", "CVE-1", "openssl", "CRITICAL", "1.0", "1.1")


def accept(**changes):
    given = {"id": "CVE-1", "reason": "not reachable", "until": TODAY}
    return AcceptSpec.model_validate({**given, **changes})


def test_only_findings_at_or_above_the_limit_count():
    found = [
        OLD,
        Found("vulnerability", "CVE-2", "zlib", "MEDIUM", "1", "2"),
        Found("vulnerability", "CVE-3", "zlib", "CRITICAL", "1", ""),  # nothing to update to
        Found("license", "GPL-2.0", "bash", "HIGH"),
        Found("license", "AGPL-3.0", "db", "CRITICAL"),
        Found("secret", "aws-key", "/app/.env", "CRITICAL"),
    ]
    verdict = judge(found, [], LIMITS, TODAY)
    assert verdict.metrics == {
        "vulnerabilities_to_fix": 1,
        "secrets_to_fix": 1,
        "licenses_to_fix": 1,
        "accepted": 0,
    }
    fix = "openssl 1.0: 1 known, worst is critical (CVE-1); fixed in 1.1"
    assert fix in verdict.problems
    everything = judge(found, [], {**LIMITS, "only_fixable": False}, TODAY)
    assert everything.metrics["vulnerabilities_to_fix"] == 2


def test_an_accepted_finding_stops_counting_until_its_date():
    verdict = judge([OLD], [accept()], LIMITS, TODAY)
    assert not verdict.problems and verdict.metrics["accepted"] == 1
    assert verdict.notes == ["accepted until 2026-06-01: CVE-1 (not reachable)"]
    late = judge([OLD], [accept()], LIMITS, TODAY + timedelta(days=1))
    assert late.problems and "CVE-1 was accepted until 2026-06-01, which has passed" in late.notes


def test_accepting_covers_only_the_package_it_names():
    assert judge([OLD], [accept(where="curl*")], LIMITS, TODAY).problems
    assert not judge([OLD], [accept(where="open*")], LIMITS, TODAY).problems


def test_an_acceptance_nothing_needs_any_more_is_pointed_out():
    assert judge([], [accept()], LIMITS, TODAY).notes == ["nothing to accept any more: CVE-1"]


@pytest.mark.parametrize("missing", ["reason", "until"])
def test_accepting_needs_a_reason_and_an_end_date(missing):
    given = {"id": "CVE-1", "reason": "not reachable", "until": "2026-06-01"}
    del given[missing]
    with pytest.raises(ValueError, match=missing):
        ProbeSpec.model_validate({"use": "image-contents", "accept": [given]})


def test_a_report_with_nothing_in_it_is_no_findings():
    assert read({}) == read({"Results": None}) == read({"Results": [{"Target": "x"}]}) == []


CONFIG = """
[project]
name = "library"

[readiness]
[[readiness.probes]]
use = "image-contents"
env = { %s }
"""
cluster = pytest.mark.cluster


@pytest.fixture
def scan(tmp_path):
    def run(dockerfile, env="", sabotage=False):
        (tmp_path / "factory.toml").write_text(CONFIG % env)
        (tmp_path / "Dockerfile").write_text(dockerfile)
        report, folder = run_readiness(tmp_path, load_config(tmp_path), sabotage=sabotage)
        return report.results[0], folder

    return run


@cluster
def test_planted_problems_are_found_and_the_parts_are_listed(scan, tmp_path):
    dashes = "-" * 5
    key = [f"{dashes}BEGIN RSA PRIVATE KEY{dashes}", os.urandom(300).hex()]
    (tmp_path / "id_rsa").write_text("\n".join([*key, f"{dashes}END RSA PRIVATE KEY{dashes}"]))
    old = "Metadata-Version: 2.1\nName: urllib3\nVersion: 1.24.1\n"
    (tmp_path / "METADATA").write_text(old)
    copies = ["COPY id_rsa /app/", "COPY METADATA /app/urllib3-1.24.1.dist-info/"]
    result, folder = scan("\n".join(["FROM python:3.13-slim", *copies, ""]))
    assert result.status == "fail"
    assert any(line.startswith("secret in /app/id_rsa") for line in result.summary)
    assert any(line.startswith("urllib3 1.24.1:") for line in result.summary), result.summary
    parts = json.loads((folder / result.files[0]).read_text(encoding="utf-8"))
    assert parts["bomFormat"] == "CycloneDX" and parts["specVersion"]
    assert "urllib3" in {c["name"] for c in parts["components"]}


@cluster
def test_the_scan_notices_a_planted_key_and_nothing_else_counts(scan):
    result, _ = scan("FROM python:3.13-slim\n", sabotage=True)
    assert result.status == "pass" and result.metrics["secrets_to_fix"] == 1
    assert result.metrics["vulnerabilities_to_fix"] == 0


@cluster
@pytest.mark.parametrize(("days", "status"), [(3, "pass"), (8, "error")])
def test_without_internet_a_saved_database_works_until_it_is_too_old(
    days, status, scan, monkeypatch
):
    image_scan.refresh_database(ProbeSpec(use="image-contents"), "db", timedelta(days=7))
    monkeypatch.setattr(image_scan, "_age", lambda *_: timedelta(days=days))
    unreachable = 'FAIL_ON = "CRITICAL", SCAN = "vuln", DATABASE = "127.0.0.1:1/nothing:2"'
    result, _ = scan("FROM alpine:3.20\nRUN rm -rf /lib/apk/db\n", unreachable)
    assert result.status == status, result.summary
    if status == "error":
        assert (
            "8 days old, too old to trust (limit 7), and could not be updated" in result.summary[0]
        )


@cluster
def test_a_limit_that_is_no_severity_is_refused(scan):
    with pytest.raises(ConfigError, match="'SEVERE' is not in"):
        scan("FROM alpine:3.20\n", 'FAIL_ON = "severe"')
