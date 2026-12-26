"""Write a run's record, diff and evidence under `.factory/runs/<run-id>/`.

Whoever drives a run (the loop runner, a practice task) makes one `RunRecorder`,
feeds it as the run goes, and calls `finish`:

    with RunRecorder(root, config, task=task, worker="claude-code", model=m) as rec:
        rec.add_round(report, criteria)      # after each round of checks
        rec.add_egress(sandbox.egress_log())
        rec.set_diff(sandbox.diff())
        rec.add_usage(input_tokens=..., output_tokens=..., cost_usd=...)
    # finish() runs on exit: status "error" if an exception escaped

`run.json` is rewritten after every step, so a crashed run still leaves a record.
"""

from __future__ import annotations

import platform
import secrets
from collections.abc import Iterable
from datetime import UTC, datetime
from functools import cache
from pathlib import Path

from pydantic import ValidationError

from factory import __version__
from factory.config import ConfigError, ProjectConfig
from factory.contracts import (
    CheckReport,
    CriterionResult,
    DiffDigest,
    EgressEntry,
    EvidenceStatement,
    Round,
    RunRecord,
    RunStatus,
    Task,
    ToolVersions,
    Usage,
    WorkerStatus,
)
from factory.doctor import _version
from factory.evidence.manifest import (
    DIFF_FILE,
    EVIDENCE_FILE,
    RUN_FILE,
    build_statement,
    check_reasons,
    encode,
    final_criteria,
)
from factory.evidence.workspace import changed_files, sha256

RUNS_DIR = Path(".factory") / "runs"


def new_run_id(started: datetime) -> str:
    """UTC start time to the microsecond, then a random suffix: sorts by time."""
    return f"{started.astimezone(UTC):%Y%m%dT%H%M%S%fZ}-{secrets.token_hex(3)}"


@cache
def _versions() -> tuple[str | None, str | None]:
    return _version(["git", "--version"]), _version(["docker", "--version"])


def tool_versions(model_gateway: str | None = None) -> ToolVersions:
    git, docker = _versions()
    return ToolVersions(
        factory=__version__,
        python=platform.python_version(),
        git=git,
        docker=docker,
        model_gateway=model_gateway,
    )


def run_dir(root: Path, run_id: str) -> Path:
    return root / RUNS_DIR / run_id


def load_record(root: Path, run_id: str) -> RunRecord:
    path = run_dir(root, run_id) / RUN_FILE
    if not path.is_file():
        raise ConfigError(f"no run {run_id} under {root / RUNS_DIR}")
    try:
        return RunRecord.model_validate_json(path.read_bytes())
    except ValidationError as exc:
        raise ConfigError(f"{path} is invalid: {exc}") from None


def list_runs(root: Path) -> list[RunRecord]:
    """Every readable run, oldest first."""
    base = root / RUNS_DIR
    folders = sorted(p for p in base.iterdir() if (p / RUN_FILE).is_file()) if base.is_dir() else []
    records = []
    for folder in folders:
        try:
            records.append(RunRecord.model_validate_json((folder / RUN_FILE).read_bytes()))
        except ValidationError:
            continue
    return records


class RunRecorder:
    def __init__(
        self,
        root: Path,
        config: ProjectConfig,
        task: Task | None = None,
        *,
        worker: str | None = None,
        model: str | None = None,
        trace_id: str | None = None,
        model_gateway: str | None = None,
    ) -> None:
        self.root = root.resolve()
        self.config = config
        started = datetime.now(UTC)
        self.record = RunRecord(
            run_id=new_run_id(started),
            project=config.project.name,
            task_id=task.id if task else None,
            task_title=task.title if task else None,
            criteria=list(task.criteria) if task else [],
            worker=worker,
            model=model,
            trace_id=trace_id,
            started_at=started,
            status="running",
            versions=tool_versions(model_gateway),
        )
        self.dir = run_dir(self.root, self.record.run_id)
        self.dir.mkdir(parents=True)
        # Keep runs out of Git even in a project whose .gitignore does not list them.
        marker = self.root / RUNS_DIR.parent / ".gitignore"
        if not marker.exists():
            marker.write_text("*\n", encoding="utf-8")
        self._diff = b""
        self._save()

    @property
    def run_id(self) -> str:
        return self.record.run_id

    def _save(self) -> None:
        (self.dir / RUN_FILE).write_bytes(encode(self.record))

    def set_worker(self, worker: str, model: str | None = None) -> None:
        self.record.worker, self.record.model = worker, model
        self._save()

    def set_trace(self, trace_id: str) -> None:
        self.record.trace_id = trace_id
        self._save()

    def add_round(
        self,
        report: CheckReport,
        criteria: list[CriterionResult] | None = None,
        *,
        worker_status: WorkerStatus | None = None,
        findings: Iterable[str] = (),
    ) -> Round:
        """Record one round's check report, what it proves and what was still wrong."""
        round_ = Round(
            number=len(self.record.rounds) + 1,
            report=report,
            criteria=criteria or [],
            worker_status=worker_status,
            findings=list(findings),
        )
        self.record.rounds.append(round_)
        self._save()
        return round_

    def add_egress(self, entries: Iterable[dict | EgressEntry]) -> None:
        """Add egress proxy log entries, as `Sandbox.egress_log()` returns them."""
        self.record.egress += [EgressEntry.model_validate(e) for e in entries]
        self._save()

    def set_diff(self, diff: str | bytes, tree: Path | None = None) -> None:
        """The run's changes as a git diff; with `tree`, changed files are hashed there."""
        self._diff = diff.encode("utf-8") if isinstance(diff, str) else diff
        self.record.diff = DiffDigest(
            sha256=sha256(self._diff), files=changed_files(self._diff, tree)
        )
        (self.dir / DIFF_FILE).write_bytes(self._diff)
        self._save()

    def add_usage(
        self,
        input_tokens: int | None = 0,
        output_tokens: int | None = 0,
        cost_usd: float | None = 0.0,
    ) -> None:
        """Add to the run's totals. One unknown amount makes that total unknown, not lower."""
        before = self.record.usage or Usage(input_tokens=0, output_tokens=0, cost_usd=0.0)

        def add(total, more):
            return None if total is None or more is None else total + more

        cost = add(before.cost_usd, cost_usd)
        self.record.usage = Usage(
            input_tokens=add(before.input_tokens, input_tokens),
            output_tokens=add(before.output_tokens, output_tokens),
            cost_usd=None if cost is None else round(cost, 6),
        )
        self._save()

    def _status(self) -> RunStatus:
        if not self.record.rounds:
            return "error"
        last = self.record.rounds[-1]
        proven = all(c.status == "pass" for c in last.criteria)
        return "pass" if last.report.status == "pass" and proven else "fail"

    def finish(self, status: RunStatus | None = None) -> RunRecord:
        """Close the run and write its evidence. The status defaults to the last round's:
        pass only if every check passed and every criterion is proven."""
        if self.record.ended_at is not None:
            return self.record
        if self.record.diff is None:
            self.set_diff(b"")
        self.record.status = status or self._status()
        self.record.ended_at = datetime.now(UTC)
        run_json = encode(self.record)
        (self.dir / RUN_FILE).write_bytes(run_json)
        statement = build_statement(
            self.record,
            run_dir=(RUNS_DIR / self.run_id).as_posix(),
            run_json=run_json,
            reasons=check_reasons(self.config),
        )
        (self.dir / EVIDENCE_FILE).write_bytes(encode(statement))
        return self.record

    def __enter__(self) -> RunRecorder:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.finish("error" if exc_type is not None else None)


def load_statement(root: Path, run_id: str) -> EvidenceStatement:
    path = run_dir(root, run_id) / EVIDENCE_FILE
    if not path.is_file():
        raise ConfigError(f"run {run_id} has no evidence yet (still running, or it crashed)")
    try:
        return EvidenceStatement.model_validate_json(path.read_bytes())
    except ValidationError as exc:
        raise ConfigError(f"{path} is invalid: {exc}") from None


def verify_run(root: Path, run_id: str, tree: Path | None = None) -> list[str]:
    """Recompute every digest and compare it with the manifest; returns the problems.

    With `tree` (a working copy after the run), changed files are hashed there too.
    """
    folder = run_dir(root, run_id)
    try:
        record, statement = load_record(root, run_id), load_statement(root, run_id)
    except ConfigError as exc:
        return [str(exc)]
    missing = [name for name in (RUN_FILE, DIFF_FILE) if not (folder / name).is_file()]
    if missing:
        return [f"missing {', '.join(missing)}"]
    problems = []
    diff = (folder / DIFF_FILE).read_bytes()
    rel = (RUNS_DIR / run_id).as_posix()
    by_name = {s.name: (s.digest or {}).get("sha256") for s in statement.subject}

    if by_name.pop(f"{rel}/{DIFF_FILE}", None) != sha256(diff):
        problems.append(f"{DIFF_FILE} does not match its subject digest")
    if record.diff is None or record.diff.sha256 != sha256(diff):
        problems.append(f"{DIFF_FILE} does not match the digest in {RUN_FILE}")
    run_json = (folder / RUN_FILE).read_bytes()
    if statement.predicate.run_record.digest != {"sha256": sha256(run_json)}:
        problems.append(f"{RUN_FILE} does not match the manifest's run_record digest")

    in_diff = {f.path: f.sha256 for f in changed_files(diff, tree) if f.change != "deleted"}
    recorded = {f.path: f.sha256 for f in (record.diff.files if record.diff else []) if f.sha256}
    if set(recorded) - set(in_diff):
        problems.append(f"files hashed but not in the diff: {sorted(set(recorded) - set(in_diff))}")
    if by_name != recorded:
        problems.append("changed-file subjects do not match the run record")
    if tree is not None:
        changed = sorted(p for p, digest in by_name.items() if in_diff.get(p) != digest)
        if changed:
            problems.append(f"files in {tree} differ from their subjects: {changed}")

    p = statement.predicate
    if (p.run_id, p.task_id, p.status) != (record.run_id, record.task_id, record.status):
        problems.append("the manifest's run, task or status differs from the run record")
    if p.criteria != final_criteria(record):
        problems.append("the manifest's criteria results differ from the run record")
    return problems
