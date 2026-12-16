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


class Usage(Contract):
    """What a worker used, when its adapter can tell."""

    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None


class HandoffNote(Contract):
    """What the next person or agent needs to pick the work up."""

    schema_version: Literal["1"] = SCHEMA_VERSION
    what_changed: list[str]
    what_is_left: list[str]
    risks: list[str]
    next_step: str


WorkerStatus = Literal["done", "failed", "timeout", "error"]


class WorkerResult(Contract):
    """One worker's attempt at a task. The diff and duration are measured by the harness."""

    schema_version: Literal["1"] = SCHEMA_VERSION
    task_id: str
    worker: str
    status: WorkerStatus = Field(
        description="done: finished; failed: gave up or a step failed; timeout: hit its limit; "
        "error: the worker or its sandbox broke"
    )
    summary: str
    diff: str = Field(description="Changes made in the sandbox, as a git diff")
    duration_s: float
    usage: Usage | None = None
    handoff: HandoffNote


class TaskAttempt(Contract):
    """A worker's result on a task, and the checks run on its diff with the hidden tests."""

    schema_version: Literal["1"] = SCHEMA_VERSION
    task_id: str
    status: CheckStatus = Field(description="pass only when the worker finished and checks pass")
    reason: str
    duration_s: float
    result: WorkerResult
    evaluation: CheckReport | None = Field(description="None when the diff was not evaluated")


CONTRACTS: dict[str, type[Contract]] = {
    "task": Task,
    "check-report": CheckReport,
    "handoff-note": HandoffNote,
    "worker-result": WorkerResult,
    "task-attempt": TaskAttempt,
}
