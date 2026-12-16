"""Project configuration, read from `factory.toml` at a repo's root."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

CONFIG_FILE = "factory.toml"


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
        default_factory=lambda: [".venv", "__pycache__", ".pytest_cache", ".ruff_cache", ".git"]
    )


class ProjectConfig(_Spec):
    project: ProjectSpec
    checks: list[CheckSpec] = Field(min_length=1)
    tasks: TasksSpec | None = None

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
