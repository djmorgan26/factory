import pytest

from factory.config import ConfigError, load_config


def write(tmp_path, text):
    (tmp_path / "factory.toml").write_text(text, encoding="utf-8")
    return tmp_path


def test_valid_config(tmp_path):
    config = load_config(
        write(
            tmp_path,
            """
[project]
name = "demo"

[[checks]]
name = "test"
kind = "pytest"
run = ["pytest", "-q"]
""",
        )
    )
    assert config.project.name == "demo"
    assert config.checks[0].timeout_s == 600
    assert config.tasks is None


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="no factory.toml"):
        load_config(tmp_path)


def test_errors_name_the_field(tmp_path):
    with pytest.raises(ConfigError) as exc:
        load_config(write(tmp_path, '[project]\nname = "demo"\n\n[[checks]]\nname = "lint"\n'))
    assert "checks.0.run" in str(exc.value)


def test_unknown_keys_are_rejected(tmp_path):
    with pytest.raises(ConfigError, match="shell"):
        load_config(
            write(
                tmp_path,
                """
[project]
name = "demo"

[[checks]]
name = "lint"
run = ["ruff"]
shell = true
""",
            )
        )


def test_check_names_must_be_unique(tmp_path):
    with pytest.raises(ConfigError, match="repeated: lint"):
        load_config(
            write(
                tmp_path,
                """
[project]
name = "demo"

[[checks]]
name = "lint"
run = ["ruff"]

[[checks]]
name = "lint"
run = ["ruff"]
""",
            )
        )


def test_bad_toml(tmp_path):
    with pytest.raises(ConfigError):
        load_config(write(tmp_path, "[project\n"))
