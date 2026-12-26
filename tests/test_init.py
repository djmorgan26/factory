"""`factory init` on many kinds of project: the file it writes must load and make sense."""

import json

import pytest
from hypothesis import given
from hypothesis import strategies as st

from factory.cli import main
from factory.config import ConfigError, load_config
from factory.init import Found, config_text, write

PROJECTS = {
    "python with uv": (
        {"pyproject.toml": "[dependency-groups]\ndev = ['pytest', 'ruff']\n", "uv.lock": ""},
        {"lint": "uv run ruff", "test": "uv run pytest"},
    ),
    "python with requirements": ({"requirements.txt": "pytest\n"}, {"test": "pytest -q"}),
    "node with pnpm": (
        {"package.json": json.dumps({"scripts": {"test": "x", "lint": "y"}}), "pnpm-lock.yaml": ""},
        {"lint": "pnpm run lint", "test": "pnpm run test"},
    ),
    "node with no tests yet": (
        {"package.json": '{"scripts": {"test": "echo \\"Error: no test specified\\" && exit 1"}}'},
        {},
    ),
    "go": ({"go.mod": "module x"}, {"vet": "go vet", "test": "go test"}),
    "rust": ({"Cargo.toml": ""}, {"format": "cargo fmt", "test": "cargo test"}),
    "java": ({"pom.xml": "", "mvnw": ""}, {"test": "./mvnw"}),
    "kotlin": ({"build.gradle.kts": ""}, {"test": "gradle check"}),
    "dotnet": ({"App.sln": ""}, {"test": "dotnet test"}),
    "make": ({"Makefile": "test: build\n\ttrue\n"}, {"test": "make test"}),
    "broken package.json": ({"package.json": "{"}, {}),
    "nothing": ({}, {}),
}


@pytest.mark.parametrize("kind", PROJECTS)
def test_the_file_it_writes_runs_the_projects_own_checks(kind, tmp_path):
    files, expected = PROJECTS[kind]
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    write(tmp_path)
    checks = {c.name: " ".join(c.run) for c in load_config(tmp_path).checks}
    assert checks.keys() == expected.keys()
    assert all(checks[name].startswith(command) for name, command in expected.items())


def test_a_dockerfile_with_a_port_turns_readiness_on(tmp_path):
    (tmp_path / "Dockerfile").write_text("FROM x\nEXPOSE 9000/tcp\n")
    (tmp_path / "requirements.txt").write_text("fastapi\n")
    write(tmp_path)
    spec = load_config(tmp_path).readiness
    assert spec.port == 9000 and "odd-input" in [p.use for p in spec.probes]


def test_a_ready_image_needs_no_source(tmp_path):
    write(tmp_path, image="nginx:1.29-alpine", port=80)
    spec = load_config(tmp_path).readiness
    assert spec.image == "nginx:1.29-alpine" and "site-attack-scan" in [p.use for p in spec.probes]


def test_it_never_overwrites(tmp_path):
    (tmp_path / "factory.toml").write_text("mine")
    with pytest.raises(ConfigError, match="already exists"):
        write(tmp_path)
    assert (tmp_path / "factory.toml").read_text() == "mine"


def test_no_checks_is_an_error_not_a_pass(tmp_path, capsys):
    assert main(["init", str(tmp_path)]) == 0
    assert main(["check", str(tmp_path)]) != 0
    assert "no [[checks]]" in capsys.readouterr().err


@given(st.text(), st.text(min_size=1), st.none() | st.text())
def test_any_name_gives_a_file_that_loads(name, image, schema):
    import tomllib

    data = tomllib.loads(config_text(name, Found(port=80, schema=schema), image))
    assert data["project"]["name"] == name and data["readiness"]["image"] == image
