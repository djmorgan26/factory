"""Give the same tasks to one or more workers and compare them on numbers.

Every worker gets the same words, sandbox, limits and hidden tests, so the difference in
the score is the harness (or the model, when that is what changed). With `scripted`, a
fixed script stands in for the model: free, repeatable, and only a test of the plumbing.
"""

from __future__ import annotations

import math
import os
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from statistics import median

from pydantic import ValidationError

from factory.config import ConfigError, ModelSpec, ProjectConfig, ReviewSpec, WorkersSpec
from factory.contracts import EvalReport, TaskAttempt, WorkerScore
from factory.evidence.recorder import new_run_id
from factory.review import create_reviewer
from factory.tasks import TaskBundle
from factory.workers import create_worker
from factory.workers.parallel import Job, run_parallel
from factory.workers.scripted_model import overlay, scripted_model

EVALS_DIR = Path(".factory") / "evals"
SCRIPTED_KEY_ENV = "FACTORY_SCRIPTED_MODEL_KEY"


def run_eval(
    root: Path,
    config: ProjectConfig,
    bundles: Sequence[TaskBundle],
    workers: Sequence[str],
    *,
    repeat: int = 1,
    scripted: bool = False,
) -> EvalReport:
    started, clock = datetime.now(UTC), time.monotonic()
    with _model(bundles) if scripted else _configured() as model:
        updates: dict = {"model": model} if model else {}
        jobs = []
        for name in workers:
            spec = config.workers.model_copy(update={"adapter": name, **updates})
            worker = create_worker(WorkersSpec.model_validate(spec.model_dump()))
            jobs += [Job(bundle, worker) for bundle in bundles for _ in range(repeat)]
        reviewer = create_reviewer(ReviewSpec() if scripted else config.review)
        attempts = run_parallel(root, config, jobs, reviewer=reviewer)
        model_name = model.name if model else config.workers.model.name
    report = EvalReport(
        eval_id=new_run_id(started),
        project=config.project.name,
        scripted=scripted,
        started_at=started,
        duration_s=round(time.monotonic() - clock, 3),
        repeat=repeat,
        scores=[score(name, model_name, attempts) for name in workers],
        attempts=attempts,
    )
    folder = root / EVALS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{report.eval_id}.json").write_text(
        report.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    return report


@contextmanager
def _configured() -> Iterator[None]:
    yield None


@contextmanager
def _model(bundles: Sequence[TaskBundle]) -> Iterator[ModelSpec]:
    """A stand-in model that replays each task's known-good fix."""
    scripts = {b.task.title: overlay(b.solution_dir) for b in bundles}
    with scripted_model(scripts) as server:
        os.environ[SCRIPTED_KEY_ENV] = server.key
        try:
            yield ModelSpec(base_url=server.base_url, name="scripted", api_key_env=SCRIPTED_KEY_ENV)
        finally:
            del os.environ[SCRIPTED_KEY_ENV]


def wilson(passed: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """95% interval for a pass rate; honest about how little a few runs prove."""
    if total == 0:
        return 0.0, 1.0
    rate = passed / total
    scale = 1 + z**2 / total
    middle = rate + z**2 / (2 * total)
    spread = z * math.sqrt(rate * (1 - rate) / total + z**2 / (4 * total**2))
    return max(0.0, (middle - spread) / scale), min(1.0, (middle + spread) / scale)


def score(name: str, model: str | None, attempts: Sequence[TaskAttempt]) -> WorkerScore:
    mine = [a for a in attempts if a.result.worker == name]
    passed = sum(a.status == "pass" for a in mine)
    low, high = wilson(passed, len(mine))

    def total(field: str):
        values = [getattr(a.usage, field) if a.usage else None for a in mine]
        known = [v for v in values if v is not None]
        return sum(known) if known and len(known) == len(values) else None

    return WorkerScore(
        worker=name,
        model=model,
        attempts=len(mine),
        passed=passed,
        pass_rate=round(passed / len(mine), 4) if mine else 0.0,
        pass_rate_low=round(low, 4),
        pass_rate_high=round(high, 4),
        median_rounds=median(a.rounds for a in mine) if mine else 0,
        median_duration_s=round(median(a.duration_s for a in mine), 3) if mine else 0,
        input_tokens=total("input_tokens"),
        output_tokens=total("output_tokens"),
        cost_usd=total("cost_usd"),
    )


def load_eval(path: Path) -> EvalReport:
    try:
        return EvalReport.model_validate_json(path.read_bytes())
    except (OSError, ValidationError) as exc:
        raise ConfigError(f"{path} is not an eval report: {exc}") from None


def previous(root: Path, report: EvalReport) -> EvalReport | None:
    """The last saved report of the same kind, to compare with."""
    folder = root / EVALS_DIR
    for path in sorted(folder.glob("*.json"), reverse=True):
        if path.stem < report.eval_id:
            found = load_eval(path)
            if found.scripted == report.scripted:
                return found
    return None


def render(report: EvalReport, before: EvalReport | None = None) -> str:
    lines = [f"  {'task':6} {'worker':12} {'result':8} rounds   time  why"]
    for a in report.attempts:
        lines.append(
            f"  {a.task_id:6} {a.result.worker:12} {a.status:8} {a.rounds:6} "
            f"{a.duration_s:5.0f}s  {a.reason}"
        )
    lines += ["", f"  {'worker':12} {'passed':>8} {'95% range':>11} rounds   time   tokens    cost"]
    old = {s.worker: s for s in before.scores} if before else {}
    for s in report.scores:
        tokens = "?" if s.input_tokens is None else f"{s.input_tokens + (s.output_tokens or 0)}"
        cost = "?" if s.cost_usd is None else f"${s.cost_usd:.4f}"
        line = (
            f"  {s.worker:12} {f'{s.passed}/{s.attempts}':>8} "
            f"{f'{s.pass_rate_low:.0%}-{s.pass_rate_high:.0%}':>11} {s.median_rounds:6g} "
            f"{s.median_duration_s:5.0f}s {tokens:>8} {cost:>7}"
        )
        if s.worker in old:
            change = s.pass_rate - old[s.worker].pass_rate
            line += f"   {change:+.0%} since {before.eval_id[:15]}"
        lines.append(line)
    if report.scripted:
        lines += ["", "  Scripted: this proves the plumbing works, not which worker is better."]
    return "\n".join(lines)
