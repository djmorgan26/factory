import json

import pytest

from factory.cli import main


def test_help_lists_commands(capsys):
    with pytest.raises(SystemExit):
        main(["--help"])
    out = capsys.readouterr().out
    for command in ("check", "task", "doctor", "contracts", "secrets"):
        assert command in out


def test_doctor_json(capsys):
    main(["doctor", "--json"])
    findings = json.loads(capsys.readouterr().out)
    from factory.doctor import OPTIONAL, REQUIRED

    expected = {"python"} | {name for name, *_ in REQUIRED + OPTIONAL}
    assert {f["name"] for f in findings} == expected
    assert all(f["status"] in {"pass", "warn", "fail"} for f in findings)


def test_config_errors_exit_2(tmp_path, capsys):
    assert main(["check", str(tmp_path)]) == 2
    assert "no factory.toml" in capsys.readouterr().err


def test_verify_needs_ids_or_all(capsys):
    from conftest import PRACTICE_APP

    assert main(["task", "verify", "--root", str(PRACTICE_APP)]) == 2


def test_check_json_validates_against_the_contract(tmp_path, capsys):
    import sys

    from factory.contracts import CheckReport

    run = json.dumps([sys.executable, "-c", "pass"])
    toml = f'[project]\nname = "demo"\n\n[[checks]]\nname = "ok"\nrun = {run}\n'
    (tmp_path / "factory.toml").write_text(toml, encoding="utf-8")
    assert main(["check", str(tmp_path), "--json"]) == 0
    report = CheckReport.model_validate_json(capsys.readouterr().out)
    assert report.status == "pass"
    assert report.subject == "demo"


def test_sandbox_run_needs_a_command(capsys):
    assert main(["sandbox", "run", "--"]) == 2
    assert "give a command" in capsys.readouterr().err
