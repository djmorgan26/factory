from factory.cli import CONTRACTS_DIR, main
from factory.contracts import CheckReport, Task


def test_schema_files_are_up_to_date(capsys):
    assert main(["contracts", "export", "--check"]) == 0, capsys.readouterr().err


def test_check_finds_stale_files(tmp_path, capsys):
    (tmp_path / "task.schema.json").write_text("{}", encoding="utf-8")
    assert main(["contracts", "export", "--check", "--out", str(tmp_path)]) == 1
    assert "out of date" in capsys.readouterr().err


def test_contracts_dir_exists():
    assert (CONTRACTS_DIR / "task.schema.json").is_file()


def test_task_rejects_unknown_fields_and_bad_criterion_ids():
    base = {
        "id": "T1",
        "title": "t",
        "kind": "bug",
        "difficulty": "easy",
        "description": "d",
        "criteria": [{"id": "T1-1", "text": "x"}],
    }
    Task.model_validate(base)
    for bad in ({**base, "extra": 1}, {**base, "criteria": [{"id": "lower-1", "text": "x"}]}):
        try:
            Task.model_validate(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")


def test_report_schema_has_version():
    assert CheckReport.model_json_schema()["properties"]["schema_version"]["const"] == "1"
