"""`factory init`: look at a project and write a factory.toml that works for it.

Reads only file names and a few well-known files, and never overwrites anything. What it
cannot know (limits, paths) goes in as a commented starting point.
"""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from factory.config import CONFIG_FILE, ConfigError

SKIP = {"node_modules", "vendor", "dist", "build", "target", "tests", "test"}
SCHEMAS = ("openapi.json", "openapi.yaml", "openapi.yml", "swagger.json")


@dataclass
class Found:
    """What the project already uses."""

    checks: list[tuple[str, str, list[str]]] = field(default_factory=list)  # name, kind, command
    port: int | None = None
    schema: str | None = None
    notes: list[str] = field(default_factory=list)


def look(root: Path) -> Found:
    found = Found()
    for detect in (_python, _node, _go, _rust, _java, _dotnet):
        detect(root, found)
    if not found.checks:
        _make(root, found)
    dockerfile = root / "Dockerfile"
    if dockerfile.is_file():
        ports = re.findall(r"^EXPOSE\s+(\d+)", _read(dockerfile), re.MULTILINE | re.IGNORECASE)
        if ports:
            found.port = int(ports[0])
            found.notes.append(f"a Dockerfile that listens on port {ports[0]}")
    names = [p.name for p in root.iterdir()]
    found.schema = next((f"/{n}" for n in SCHEMAS if n in names), found.schema)
    return found


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _python(root: Path, found: Found) -> None:
    project = root / "pyproject.toml"
    loose = [root / n for n in ("requirements.txt", "requirements-dev.txt", "setup.cfg", "tox.ini")]
    text = "\n".join(_read(p) for p in [project, *loose] if p.is_file())
    if not text:
        return
    runner = ["uv", "run"] if (root / "uv.lock").is_file() else []
    if (root / "poetry.lock").is_file():
        runner = ["poetry", "run"]
    found.notes.append("Python")
    if re.search(r"\bruff\b", text):
        command = [*runner, "ruff", "check", "--output-format", "concise", "."]
        found.checks.append(("lint", "ruff", command))
    if re.search(r"\bmypy\b", text):
        found.checks.append(("types", "generic", [*runner, "mypy", "."]))
    if re.search(r"\bpytest\b", text):
        found.checks.append(("test", "pytest", [*runner, "pytest", "-q"]))
    if re.search(r"\bfastapi\b", text, re.IGNORECASE):
        found.schema = "/openapi.json"


def _node(root: Path, found: Found) -> None:
    package = root / "package.json"
    if not package.is_file():
        return
    try:
        scripts = json.loads(_read(package)).get("scripts") or {}
    except (json.JSONDecodeError, AttributeError):
        return
    managers = {"pnpm-lock.yaml": "pnpm", "yarn.lock": "yarn", "bun.lock": "bun"}
    manager = next((m for lock, m in managers.items() if (root / lock).is_file()), "npm")
    found.notes.append(f"Node with {manager}")
    for name in ("lint", "typecheck", "test"):
        # What `npm init` writes when there are no tests.
        if name in scripts and "no test specified" not in str(scripts[name]):
            found.checks.append((name, "generic", [manager, "run", name]))


def _go(root: Path, found: Found) -> None:
    if (root / "go.mod").is_file():
        found.notes.append("Go")
        found.checks.append(("vet", "generic", ["go", "vet", "./..."]))
        found.checks.append(("test", "generic", ["go", "test", "./..."]))


def _rust(root: Path, found: Found) -> None:
    if (root / "Cargo.toml").is_file():
        found.notes.append("Rust")
        found.checks.append(("format", "generic", ["cargo", "fmt", "--check"]))
        found.checks.append(("test", "generic", ["cargo", "test"]))


def _java(root: Path, found: Found) -> None:
    if (root / "pom.xml").is_file():
        wrapped = (root / "mvnw").is_file()
        found.notes.append("Java with Maven")
        found.checks.append(("test", "generic", ["./mvnw" if wrapped else "mvn", "-q", "verify"]))
    elif any((root / n).is_file() for n in ("build.gradle", "build.gradle.kts")):
        wrapped = (root / "gradlew").is_file()
        found.notes.append("Java or Kotlin with Gradle")
        found.checks.append(("test", "generic", ["./gradlew" if wrapped else "gradle", "check"]))


def _dotnet(root: Path, found: Found) -> None:
    if any(p.suffix in (".sln", ".slnx", ".csproj") for p in root.iterdir()):
        found.notes.append(".NET")
        found.checks.append(("test", "generic", ["dotnet", "test"]))


def _make(root: Path, found: Found) -> None:
    makefile = root / "Makefile"
    if makefile.is_file():
        targets = set(re.findall(r"^([a-z][\w-]*):", _read(makefile), re.MULTILINE))
        for name in ("lint", "test", "check"):
            if name in targets:
                found.checks.append((name, "generic", ["make", name]))
        if found.checks:
            found.notes.append("a Makefile")


def write(
    root: Path, image: str | None = None, port: int | None = None, schema: str | None = None
) -> tuple[Path, Found]:
    path = root / CONFIG_FILE
    if path.exists():
        raise ConfigError(f"{path} already exists; it was not changed")
    if not root.is_dir():
        raise ConfigError(f"not a folder: {root}")
    if image and not port:
        raise ConfigError("--image needs --port: where does the app listen?")
    found = look(root)
    found.port, found.schema = port or found.port, schema or found.schema
    text = config_text(root.resolve().name, found, image)
    tomllib.loads(text)  # never leave a broken file behind
    path.write_text(text, encoding="utf-8")
    return path, found


def _toml(value: object) -> str:
    """Strings and lists of strings are almost the same in JSON and TOML."""
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def config_text(name: str, found: Found, image: str | None = None) -> str:
    lines = ["# Written by `factory init`. Change anything.", "", "[project]"]
    lines += [f"name = {_toml(name)}", ""]
    if not found.checks:
        lines += [
            "# No lint or test command was found. Add yours:",
            "# [[checks]]",
            '# name = "test"',
            '# run = ["your", "test", "command"]',
            "",
        ]
    for check, kind, command in found.checks:
        lines += ["[[checks]]", f"name = {_toml(check)}", f"kind = {_toml(kind)}"]
        lines += [f"run = {_toml(command)}", ""]
    return "\n".join([*lines, *_readiness(found, image)]).rstrip() + "\n"


def _readiness(found: Found, image: str | None) -> list[str]:
    head = ["# Is the running app ready for real use? `factory readiness list` shows every probe."]
    if not found.port:
        return [
            *head,
            "# To turn this on, say which port the app listens on. It needs a Dockerfile, or",
            '# `image = "name:tag"` for one that is already built.',
            "# [readiness]",
            "# port = 8080",
            "#",
            "# [[readiness.probes]]",
            '# use = "steady-load"',
        ]
    lines = [*head, "[readiness]", f"port = {found.port}"]
    if image:
        lines.append(f"image = {_toml(image)}")
    lines += [
        '# health = "/healthz"  # a path that answers 200 once the app is ready',
        "",
        "# The limits below are guesses until you replace them with your requirements.",
        "[[readiness.probes]]",
        'use = "steady-load"',
        'env = { REQUEST_PATH = "/", RATE = "20", MAX_P95_MS = "500" }',
        '# proves = [{ id = "LOAD-1", text = "95% of requests answer within 500 ms" }]',
        "",
        "[[readiness.probes]]",
        'use = "lost-replicas"',
        'env = { REQUEST_PATH = "/" }',
        "",
        "[[readiness.probes]]",
        'use = "more-replicas"',
        'env = { REQUEST_PATH = "/" }',
        "",
        "[[readiness.probes]]",
        'use = "image-contents"',
        '# accept = [{ id = "CVE-...", reason = "why it is safe here", until = 2027-01-31 }]',
        "",
    ]
    if found.schema:
        for probe in ("odd-input", "api-attack-scan"):
            lines += ["[[readiness.probes]]", f"use = {_toml(probe)}"]
            lines += [f"env = {{ SCHEMA = {_toml(found.schema)} }}", ""]
    else:
        lines += [
            "[[readiness.probes]]",
            'use = "site-attack-scan"',
            "",
            "# With an OpenAPI schema, use these in place of site-attack-scan:",
            '# use = "odd-input" and use = "api-attack-scan", env = { SCHEMA = "/openapi.json" }',
        ]
    return lines
