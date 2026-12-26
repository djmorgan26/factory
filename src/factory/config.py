"""Project configuration, read from `factory.toml` at a repo's root."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

CONFIG_FILE = "factory.toml"
MAX_SECRET_DAYS = 365  # Owner's rule (decision 0015): no secret value lives longer than this.


class ConfigError(Exception):
    """The project config is missing or invalid. The message says what to fix."""


class _Spec(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProjectSpec(_Spec):
    name: str


class CheckSpec(_Spec):
    name: str
    run: list[str] = Field(min_length=1, description="Command as an argument list, no shell")
    kind: Literal["pytest", "ruff", "generic"] = "generic"
    timeout_s: int = Field(default=600, gt=0)


class TasksSpec(_Spec):
    dir: str = "tasks"
    hidden_tests_into: str = "tests/hidden"
    hidden_test_checks: list[str] = Field(
        default_factory=lambda: ["test"],
        description="Checks that run the hidden tests; only these may fail on an unsolved task",
    )
    exclude: list[str] = Field(
        default_factory=lambda: [
            ".venv",
            "__pycache__",
            ".pytest_cache",
            ".ruff_cache",
            ".git",
            ".factory",
        ]
    )


class SandboxSpec(_Spec):
    """Where untrusted commands run: an isolated copy of the project, with limits."""

    provider: Literal["docker"] = "docker"
    image: str = Field(
        default="factory-sandbox", description="Image name; the tag is a hash of its inputs"
    )
    base_image: str | None = Field(
        default=None,
        description="Another base image, pinned by digest; unset uses the sandbox Dockerfile's",
    )
    cpus: float = Field(default=2.0, gt=0)
    memory: str = Field(default="2g", pattern=r"^\d+[kmg]$")
    pids: int = Field(default=512, gt=0)
    tmp_size: str = Field(default="512m", pattern=r"^\d+[kmg]$")
    timeout_s: int = Field(default=600, gt=0, description="Default limit for one command")
    allow_hosts: list[str] = Field(
        default_factory=list,
        description="Reachable hosts: 'host' (ports 80 and 443), '*.example.com' for "
        "subdomains, or either with ':port'",
    )
    allow_private: bool = Field(
        default=False, description="Let allowed hosts resolve to private or local addresses"
    )
    exclude: list[str] = Field(
        default_factory=lambda: [
            ".git",
            ".venv",
            "__pycache__",
            ".pytest_cache",
            ".ruff_cache",
            ".env",
            ".env.*",
            "node_modules",
            "apm_modules",
            ".factory",
        ],
        description="Never copied in. Names match at any depth; '/name' matches at the root",
    )


class WorkersSpec(_Spec):
    """Who does the work on a task, and how many tasks run at once."""

    adapter: str | None = Field(default=None, description="A registered worker adapter name")
    max_parallel: int = Field(default=3, gt=0, description="Tasks that run at the same time")
    timeout_s: int = Field(default=1800, gt=0, description="Default limit for one task")


class SecretsSpec(_Spec):
    """Where secrets live, and how long a value may stay valid."""

    backend: Literal["env", "gcp"] = "env"
    project: str | None = Field(default=None, description="Google Cloud project, for gcp")
    default_days: int = Field(default=90, gt=0, description="Validity when none is given")
    max_days: int = Field(
        default=MAX_SECRET_DAYS,
        gt=0,
        le=MAX_SECRET_DAYS,
        description="Longest validity after a value is set; a hard rule, never above 365",
    )
    warn_days: int = Field(default=30, ge=0, description="Warn this many days before expiry")
    env_file: str = Field(default=".env", description="Values for the env backend; never commit")
    example_file: str = Field(
        default=".env.example", description="Every secret name the project needs, no values"
    )

    @model_validator(mode="after")
    def _consistent(self) -> SecretsSpec:
        if self.default_days > self.max_days:
            raise ValueError("default_days must not be more than max_days")
        if self.backend == "gcp" and not self.project:
            raise ValueError("the gcp backend needs a project")
        return self


class ProjectConfig(_Spec):
    project: ProjectSpec
    checks: list[CheckSpec] = Field(min_length=1)
    tasks: TasksSpec | None = None
    sandbox: SandboxSpec = Field(default_factory=SandboxSpec)
    workers: WorkersSpec = Field(default_factory=WorkersSpec)
    secrets: SecretsSpec = Field(default_factory=SecretsSpec)

    @model_validator(mode="after")
    def _unique_check_names(self) -> ProjectConfig:
        names = [c.name for c in self.checks]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ValueError(f"check names must be unique, repeated: {', '.join(dupes)}")
        return self


def load_config(root: Path) -> ProjectConfig:
    path = root / CONFIG_FILE
    if not path.is_file():
        raise ConfigError(f"no {CONFIG_FILE} in {root}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from None
    try:
        return ProjectConfig.model_validate(data)
    except ValidationError as exc:
        lines = [f"{path} is invalid:"]
        for err in exc.errors():
            where = ".".join(str(p) for p in err["loc"]) or "(top level)"
            lines.append(f"  {where}: {err['msg']}")
        raise ConfigError("\n".join(lines)) from None
