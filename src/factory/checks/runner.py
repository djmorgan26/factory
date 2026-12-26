"""Run checks as plain argument lists, the same way on every operating system."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

from factory.checks.summarize import summarize
from factory.config import CheckSpec, ConfigError, ProjectConfig
from factory.contracts import CheckReport, CheckResult
from factory.sandbox.base import Sandbox

OUTPUT_LIMIT = 20_000
_DROPPED_ENV = ("VIRTUAL_ENV", "FORCE_COLOR", "CLICOLOR_FORCE")
# Tools that wrap to terminal width keep whole lines, and nothing prints colour codes.
_OUTPUT_ENV = {"NO_COLOR": "1", "COLUMNS": "200"}


def run_check(spec: CheckSpec, cwd: Path) -> CheckResult:
    def result(status, exit_code, duration, summary, output=""):
        return CheckResult(
            name=spec.name,
            kind=spec.kind,
            command=spec.run,
            status=status,
            exit_code=exit_code,
            duration_s=round(duration, 3),
            summary=summary,
            output=output[-OUTPUT_LIMIT:],
        )

    exe = shutil.which(spec.run[0])
    if exe is None:
        return result("error", None, 0.0, [f"command not found: {spec.run[0]}"])

    start = time.perf_counter()
    try:
        proc = subprocess.run(
            [exe, *spec.run[1:]],
            cwd=cwd,
            env=_check_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=spec.timeout_s,
        )
    except subprocess.TimeoutExpired as exc:
        output = _text(exc.stdout) + _text(exc.stderr)
        return result(
            "timeout",
            None,
            time.perf_counter() - start,
            [f"timed out after {spec.timeout_s}s", *summarize("generic", output)],
            output,
        )
    except OSError as exc:
        return result("error", None, time.perf_counter() - start, [f"could not start: {exc}"])

    duration = time.perf_counter() - start
    output = proc.stdout + proc.stderr
    if proc.returncode == 0:
        return result("pass", 0, duration, [], output)
    return result("fail", proc.returncode, duration, summarize(spec.kind, output), output)


def run_checks(
    root: Path, config: ProjectConfig, only: list[str] | None = None, subject: str | None = None
) -> CheckReport:
    specs = config.checks
    if only:
        unknown = sorted(set(only) - {c.name for c in specs})
        if unknown:
            raise ConfigError(f"unknown check: {', '.join(unknown)}")
        specs = [c for c in specs if c.name in only]

    if not specs:  # nothing checked is not a pass
        raise ConfigError("factory.toml has no [[checks]]: add the commands that test this project")
    started = datetime.now(UTC)
    start = time.perf_counter()
    results = [run_check(spec, root) for spec in specs]
    return CheckReport(
        subject=subject or config.project.name,
        status="pass" if all(r.status == "pass" for r in results) else "fail",
        started_at=started,
        duration_s=round(time.perf_counter() - start, 3),
        results=results,
    )


def run_checks_in(sandbox: Sandbox, config: ProjectConfig, subject: str) -> CheckReport:
    """Run every check inside a sandbox, for code that must not run on the host."""
    if not config.checks:
        raise ConfigError("factory.toml has no [[checks]]: add the commands that test this project")
    started = datetime.now(UTC)
    start = time.perf_counter()
    results = []
    for spec in config.checks:
        env = [f"{k}={v}" for k, v in _OUTPUT_ENV.items()]
        done = sandbox.exec(["env", *env, *spec.run], timeout_s=spec.timeout_s)
        if done.timed_out:
            status, summary = "timeout", [f"timed out after {spec.timeout_s}s"]
        elif done.exit_code == 0:
            status, summary = "pass", []
        else:
            status, summary = "fail", summarize(spec.kind, done.output)
        results.append(
            CheckResult(
                name=spec.name,
                kind=spec.kind,
                command=spec.run,
                status=status,
                exit_code=None if done.timed_out else done.exit_code,
                duration_s=done.duration_s,
                summary=summary,
                output=done.output[-OUTPUT_LIMIT:],
            )
        )
    return CheckReport(
        subject=subject,
        status="pass" if all(r.status == "pass" for r in results) else "fail",
        started_at=started,
        duration_s=round(time.perf_counter() - start, 3),
        results=results,
    )


def _check_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _DROPPED_ENV}
    return {**env, **_OUTPUT_ENV}


def _text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else value
