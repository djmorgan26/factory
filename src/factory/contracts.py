"""Versioned data contracts shared by every part of the factory.

The JSON Schemas in `contracts/` are generated from these models with
`factory contracts export`, and a test fails if they drift. Bump
SCHEMA_VERSION on any change that breaks existing readers.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, get_args

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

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
    metrics: dict[str, float] = Field(
        default_factory=dict, description="Numbers the check measured, such as requests per second"
    )
    baseline: dict[str, float] = Field(
        default_factory=dict, description="The same numbers from the run this was compared with"
    )
    proves: list[Criterion] = Field(
        default_factory=list, description="The requirements this check proves"
    )
    files: list[str] = Field(
        default_factory=list, description="What it saved, as paths beside the report"
    )


CriterionStatus = Literal["pass", "fail", "untested"]


class CriterionResult(Contract):
    """Whether a criterion is proven, from the tests tagged with its ID."""

    id: str
    text: str
    status: CriterionStatus = Field(description="untested: no test tagged with it passed or failed")
    tests: list[str] = Field(description="Test IDs tagged with this criterion")


class CheckReport(Contract):
    """Every check run against one subject (a repo, or a task's staged copy)."""

    schema_version: Literal["1"] = SCHEMA_VERSION
    subject: str
    status: Literal["pass", "fail"]
    started_at: datetime
    duration_s: float
    results: list[CheckResult]
    requirements: list[CriterionResult] = Field(
        default_factory=list, description="Every requirement the project lists, tested or not"
    )


class Usage(Contract):
    """Tokens and cost, when known. None means the adapter could not tell, not zero."""

    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    cost_usd: float | None = Field(default=None, ge=0)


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


StopReason = Literal["passed", "max_rounds", "stuck", "budget", "error"]


class TaskAttempt(Contract):
    """A worker's result on a task, and the checks run on its diff with the hidden tests."""

    schema_version: Literal["1"] = SCHEMA_VERSION
    task_id: str
    status: CheckStatus = Field(description="pass only when the worker finished and checks pass")
    reason: str
    duration_s: float
    result: WorkerResult = Field(description="The last round's result")
    rounds: int = Field(default=1, ge=0)
    stop_reason: StopReason | None = None
    run_id: str | None = Field(default=None, description="The run record with every round")
    usage: Usage | None = Field(default=None, description="Total over all rounds")
    evaluation: CheckReport | None = Field(description="None when the diff was not evaluated")


# Run records and evidence. A run is one attempt at a task: rounds of work and
# checks, ending in a run record and an evidence manifest (an in-toto Statement).

RunStatus = Literal["running", "pass", "fail", "error"]


class Round(Contract):
    """One round of a run: the checks after a worker's attempt, and what they prove."""

    number: int = Field(ge=1)
    report: CheckReport
    criteria: list[CriterionResult] = Field(default_factory=list)
    worker_status: WorkerStatus | None = None
    findings: list[str] = Field(
        default_factory=list, description="What had to be fixed; fed back to the next round"
    )


class EgressEntry(Contract):
    """One outbound request from a sandbox, as its egress proxy logged it."""

    ts: float
    method: str
    host: str
    port: int
    allowed: bool
    reason: str


class ChangedFile(Contract):
    path: str
    change: Literal["added", "modified", "deleted", "renamed"]
    sha256: str | None = Field(description="Digest of the file after the run; None if deleted")


class DiffDigest(Contract):
    sha256: str = Field(description="Digest of diff.patch, byte for byte")
    files: list[ChangedFile]


class ToolVersions(Contract):
    factory: str
    python: str
    git: str | None
    docker: str | None
    model_gateway: str | None = None


class RunRecord(Contract):
    """Everything needed to debug, replay and prove one run."""

    schema_version: Literal["1"] = SCHEMA_VERSION
    run_id: str = Field(description="Sorts by start time")
    project: str
    task_id: str | None
    task_title: str | None = None
    criteria: list[Criterion] = Field(default_factory=list)
    worker: str | None = None
    model: str | None = None
    trace_id: str | None = None
    started_at: datetime
    ended_at: datetime | None = None
    status: RunStatus
    rounds: list[Round] = Field(default_factory=list)
    stop_reason: StopReason | None = None
    egress: list[EgressEntry] = Field(default_factory=list)
    diff: DiffDigest | None = None
    usage: Usage | None = None
    versions: ToolVersions


InTotoStatementType = Literal["https://in-toto.io/Statement/v1"]
EvidencePredicateType = Literal["https://github.com/djmorgan26/factory/contracts/evidence/v1"]
INTOTO_STATEMENT_TYPE: str = get_args(InTotoStatementType)[0]
EVIDENCE_PREDICATE_TYPE: str = get_args(EvidencePredicateType)[0]


class ResourceDescriptor(Contract):
    """An in-toto ResourceDescriptor; field names follow the spec exactly."""

    name: str | None = None
    uri: str | None = None
    digest: dict[str, str] | None = None
    content: str | None = None
    downloadLocation: str | None = None  # in-toto field name
    mediaType: str | None = None  # in-toto field name
    annotations: dict[str, object] | None = None

    @model_serializer(mode="wrap")
    def _omit_unset(self, handler: SerializerFunctionWrapHandler) -> dict:
        return {k: v for k, v in handler(self).items() if v is not None}


class CheckRan(Contract):
    name: str
    kind: str
    status: CheckStatus
    reason: str = Field(description="Why this check ran")
    command: list[str]
    duration_s: float
    limits: dict[str, str] = Field(default_factory=dict, description="What it was held to")
    metrics: dict[str, float] = Field(default_factory=dict, description="What it measured")


class Approval(Contract):
    by: str
    at: datetime
    role: str | None = None


class EvidencePredicate(Contract):
    """The factory's evidence for one run: what was proven, by which checks, with what."""

    schema_version: Literal["1"] = SCHEMA_VERSION
    run_id: str
    project: str
    task_id: str | None
    task_title: str | None = None
    status: RunStatus
    rounds: int
    criteria: list[CriterionResult]
    checks: list[CheckRan]
    versions: ToolVersions
    worker: str | None = None
    model: str | None = None
    trace_id: str | None = None
    approvals: list[Approval] = Field(default_factory=list)
    tools: list[ResourceDescriptor] = Field(
        default_factory=list, description="Images that did the testing, by digest"
    )
    source: ResourceDescriptor | None = Field(default=None, description="The commit tested")
    run_record: ResourceDescriptor = Field(description="The full record, by path and sha256")
    signature: Literal["unsigned"] = Field(
        default="unsigned",
        description="This file cannot hold its own signature. If it was signed, that stands "
        "beside it in a .sigstore.json file",
    )


class EvidenceStatement(Contract):
    """An in-toto Statement v1 whose subjects are the diff and the changed files."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    type: InTotoStatementType = Field(default=INTOTO_STATEMENT_TYPE, alias="_type")
    subject: list[ResourceDescriptor] = Field(min_length=1)
    predicateType: EvidencePredicateType = EVIDENCE_PREDICATE_TYPE  # in-toto field name
    predicate: EvidencePredicate

    @model_validator(mode="after")
    def _subjects_have_digests(self) -> EvidenceStatement:
        if any(not s.digest for s in self.subject):
            raise ValueError("every subject must have a digest")
        return self


class WorkerScore(Contract):
    """How one worker did over every task it was given."""

    worker: str
    model: str | None
    attempts: int
    passed: int
    pass_rate: float
    pass_rate_low: float = Field(description="Lower end of the 95% Wilson interval")
    pass_rate_high: float = Field(description="Upper end of the 95% Wilson interval")
    median_rounds: float
    median_duration_s: float
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None


class EvalReport(Contract):
    """The same tasks given to one or more workers, graded by the same hidden tests."""

    schema_version: Literal["1"] = SCHEMA_VERSION
    eval_id: str = Field(description="Sorts by start time")
    project: str
    scripted: bool = Field(description="True: a fixed script stood in for the model, so scores "
                           "prove the plumbing and say nothing about quality")  # fmt: skip
    started_at: datetime
    duration_s: float
    repeat: int
    scores: list[WorkerScore]
    attempts: list[TaskAttempt]


CONTRACTS: dict[str, type[Contract]] = {
    "task": Task,
    "check-report": CheckReport,
    "handoff-note": HandoffNote,
    "worker-result": WorkerResult,
    "task-attempt": TaskAttempt,
    "run-record": RunRecord,
    "evidence": EvidenceStatement,
    "eval-report": EvalReport,
}
