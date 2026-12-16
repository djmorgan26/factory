"""The evidence manifest: an in-toto Statement v1 about a run's diff and changed files.

Statement fields follow https://github.com/in-toto/attestation/blob/main/spec/v1/statement.md.
It is written unsigned for now and says so (`predicate.signature`). Signing
(Sigstore) will wrap the bytes from `encode(statement)` in an envelope, so
nothing here changes when it arrives.
"""

from __future__ import annotations

from pydantic import BaseModel

from factory.config import ProjectConfig
from factory.contracts import (
    CheckRan,
    CriterionResult,
    EvidencePredicate,
    EvidenceStatement,
    ResourceDescriptor,
    RunRecord,
)
from factory.evidence.workspace import sha256

RUN_FILE, EVIDENCE_FILE, DIFF_FILE = "run.json", "evidence.intoto.json", "diff.patch"
DIFF_MEDIA_TYPE = "text/x-diff"
JSON_MEDIA_TYPE = "application/json"


def encode(model: BaseModel) -> bytes:
    """The exact bytes written to disk and hashed (aliases on, so in-toto's `_type`)."""
    return (model.model_dump_json(indent=2, by_alias=True) + "\n").encode("utf-8")


def check_reasons(config: ProjectConfig) -> dict[str, str]:
    """Why each configured check runs."""
    proving = set(config.tasks.hidden_test_checks) if config.tasks else set()
    return {
        c.name: "runs the tests that prove the task's criteria"
        if c.name in proving
        else "required for every change by factory.toml"
        for c in config.checks
    }


def final_criteria(record: RunRecord) -> list[CriterionResult]:
    """What the last round proved; every criterion is untested if nothing ran."""
    if record.rounds and record.rounds[-1].criteria:
        return record.rounds[-1].criteria
    return [
        CriterionResult(id=c.id, text=c.text, status="untested", tests=[]) for c in record.criteria
    ]


def subjects(record: RunRecord, run_dir: str, diff_sha256: str) -> list[ResourceDescriptor]:
    """The diff, then each changed file that still exists, named by project path."""
    diff = ResourceDescriptor(
        name=f"{run_dir}/{DIFF_FILE}", digest={"sha256": diff_sha256}, mediaType=DIFF_MEDIA_TYPE
    )
    files = record.diff.files if record.diff else []
    return [diff] + [
        ResourceDescriptor(name=f.path, digest={"sha256": f.sha256}) for f in files if f.sha256
    ]


def build_statement(
    record: RunRecord, run_dir: str, run_json: bytes, reasons: dict[str, str]
) -> EvidenceStatement:
    last = record.rounds[-1].report.results if record.rounds else []
    checks = [
        CheckRan(
            name=r.name,
            kind=r.kind,
            status=r.status,
            reason=reasons.get(r.name, "requested for this run"),
            command=r.command,
            duration_s=r.duration_s,
        )
        for r in last
    ]
    predicate = EvidencePredicate(
        run_id=record.run_id,
        project=record.project,
        task_id=record.task_id,
        task_title=record.task_title,
        status=record.status,
        rounds=len(record.rounds),
        criteria=final_criteria(record),
        checks=checks,
        versions=record.versions,
        worker=record.worker,
        model=record.model,
        trace_id=record.trace_id,
        run_record=ResourceDescriptor(
            name=RUN_FILE,
            uri=f"{run_dir}/{RUN_FILE}",
            digest={"sha256": sha256(run_json)},
            mediaType=JSON_MEDIA_TYPE,
        ),
    )
    diff_sha = record.diff.sha256 if record.diff else sha256(b"")
    return EvidenceStatement(subject=subjects(record, run_dir, diff_sha), predicate=predicate)


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def pr_body(statement: EvidenceStatement) -> str:
    """A pull request body for a run, generated from its evidence alone."""
    p = statement.predicate
    task = f"{p.task_id}: {p.task_title}" if p.task_id else "no task"
    worker = f"{p.worker} ({p.model})" if p.worker and p.model else p.worker or "no worker"
    lines = [
        "## Summary",
        "",
        f"Run `{p.run_id}` on {p.project}, {task}.",
        f"Result: **{p.status.upper()}** after {p.rounds} round(s). Worker: {worker}.",
        "",
        "## Acceptance criteria",
        "",
        "| Criterion | Result | Proven by |",
        "|---|---|---|",
    ]
    for c in p.criteria:
        tests = ", ".join(f"`{t}`" for t in c.tests) or "no tagged test"
        lines.append(f"| {c.id} {_cell(c.text)} | {c.status} | {tests} |")
    lines += ["", "## Checks", "", "| Check | Result | Why it ran | Time |", "|---|---|---|---|"]
    for k in p.checks:
        lines.append(f"| {k.name} | {k.status} | {_cell(k.reason)} | {k.duration_s:.1f}s |")
    v = p.versions
    versions = [f"factory {v.factory}", f"python {v.python}"] + [
        x for x in (v.git, v.docker, v.model_gateway) if x
    ]
    lines += [
        "",
        "## Evidence",
        "",
        f"- Manifest: in-toto Statement v1, predicate `{statement.predicateType}`, {p.signature}"
        " (digests only; signing comes later).",
        f"- Run record: `{p.run_record.uri}` sha256 `{p.run_record.digest['sha256']}`",
        f"- Trace: `{p.trace_id}`" if p.trace_id else "- Trace: none recorded",
        f"- Versions: {', '.join(versions)}",
        "- Subjects:",
    ]
    lines += [f"  - `{s.name}` sha256 `{(s.digest or {})['sha256']}`" for s in statement.subject]
    approvals = [f"- {a.by} at {a.at:%Y-%m-%d %H:%M} UTC" for a in p.approvals] or ["None yet."]
    lines += ["", "## Approvals", "", *approvals]
    return "\n".join(lines) + "\n"
