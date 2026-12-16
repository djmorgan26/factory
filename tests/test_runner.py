import sys

import pytest

from factory.checks import run_check, run_checks
from factory.config import CheckSpec, ConfigError, ProjectConfig, ProjectSpec

PY = sys.executable


def spec(name, code, **kw):
    return CheckSpec(name=name, run=[PY, "-c", code], **kw)


def test_pass(tmp_path):
    result = run_check(spec("ok", "print('fine')"), tmp_path)
    assert result.status == "pass"
    assert result.exit_code == 0
    assert result.summary == []
    assert "fine" in result.output


def test_fail_has_summary(tmp_path):
    result = run_check(spec("bad", "import sys; print('broken thing'); sys.exit(3)"), tmp_path)
    assert result.status == "fail"
    assert result.exit_code == 3
    assert result.summary == ["broken thing"]


def test_timeout(tmp_path):
    result = run_check(spec("slow", "import time; time.sleep(5)", timeout_s=1), tmp_path)
    assert result.status == "timeout"
    assert result.summary[0] == "timed out after 1s"


def test_command_not_found(tmp_path):
    result = run_check(CheckSpec(name="x", run=["no-such-command-xyz"]), tmp_path)
    assert result.status == "error"
    assert result.summary == ["command not found: no-such-command-xyz"]


def test_runs_in_the_given_directory(tmp_path):
    (tmp_path / "marker.txt").write_text("here", encoding="utf-8")
    result = run_check(spec("cwd", "print(open('marker.txt').read())"), tmp_path)
    assert result.output.strip() == "here"


def test_virtual_env_is_not_inherited(tmp_path, monkeypatch):
    monkeypatch.setenv("VIRTUAL_ENV", "/somewhere/else")
    code = "import os; print(os.environ.get('VIRTUAL_ENV', 'unset'))"
    assert run_check(spec("env", code), tmp_path).output.strip() == "unset"


def config(*checks):
    return ProjectConfig(project=ProjectSpec(name="demo"), checks=list(checks))


def test_report_fails_if_any_check_fails(tmp_path):
    report = run_checks(tmp_path, config(spec("a", "pass"), spec("b", "raise SystemExit(1)")))
    assert report.status == "fail"
    assert [r.status for r in report.results] == ["pass", "fail"]


def test_only_selects_checks(tmp_path):
    report = run_checks(tmp_path, config(spec("a", "pass"), spec("b", "x")), only=["a"])
    assert [r.name for r in report.results] == ["a"]
    with pytest.raises(ConfigError, match="unknown check: c"):
        run_checks(tmp_path, config(spec("a", "pass")), only=["c"])
