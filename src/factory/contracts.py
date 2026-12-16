"""Versioned data contracts shared by every part of the factory.

The JSON Schemas in `contracts/` are generated from these models with
`factory contracts export`, and a test fails if they drift. Bump
SCHEMA_VERSION on any change that breaks existing readers.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION: Literal["1"] = "1"


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Criterion(Contract):
    """One acceptance criterion. Tests reference it by ID, never by issue number."""

    id: str = Field(pattern=r"^[A-Z][A-Z0-9]*-\d+(\.\d+)*$", examples=["AUTH-3.2"])
    text: str


class Task(Contract):
    """A unit of work for a worker: what to change and how it is proven."""

    schema_version: Literal["1"] = SCHEMA_VERSION
    id: str
    title: str
    kind: Literal["bug", "feature", "change"]
    difficulty: Literal["easy", "medium", "hard"]
    description: str
    criteria: list[Criterion] = Field(min_length=1)


CheckStatus = Literal["pass", "fail", "error", "timeout"]


class CheckResult(Contract):
    """The outcome of one check, shaped so a person or a worker can act on it."""

    name: str
    kind: str
    command: list[str]
    status: CheckStatus
    exit_code: int | None
    duration_s: float
    summary: list[str] = Field(description="The few lines needed to act on a failure")
    output: str = Field(description="Combined stdout and stderr, trimmed to the last part")


class CheckReport(Contract):
    """Every check run against one subject (a repo, or a task's staged copy)."""

    schema_version: Literal["1"] = SCHEMA_VERSION
    subject: str
    status: Literal["pass", "fail"]
    started_at: datetime
    duration_s: float
    results: list[CheckResult]


CONTRACTS: dict[str, type[Contract]] = {
    "task": Task,
    "check-report": CheckReport,
}
