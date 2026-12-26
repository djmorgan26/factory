"""Do a project's own tests notice when the code changes? Break changed lines and see.

Each small break (a `>` for a `>=`, a number one higher) runs against the tests in a
sandbox. One that no test notices is a line somebody could get wrong unseen. The breaking is
done by existing tools: Cosmic Ray for Python, Stryker for JavaScript and TypeScript.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

from factory.config import CheckSpec, ConfigError, ProjectConfig, SabotageSpec
from factory.contracts import CheckReport, CheckResult
from factory.sandbox import Sandbox, open_sandbox

NAME = "tests notice changes"
JAVASCRIPT = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx")
SHOWN = 20
Lines = Mapping[str, set[int]]  # changed line numbers by file

_FILE, _HUNK = (
    re.compile(r"^\+\+\+ (?:b/)?(.*?)\t?$"),
    re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@"),
)

_PICK = Path(__file__).with_name("pick_breaks.py")


@dataclass
class Tally:
    noticed: int = 0
    unnoticed: list[str] = field(default_factory=list)
    not_reached: int = 0
    files_not_reached: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def check_tests(root: Path, config: ProjectConfig, base: str | None = None) -> CheckReport:
    """Break every line changed since `base`, in a sandboxed copy of the project."""
    started, clock = datetime.now(UTC), time.monotonic()
    changed = changed_since(root, base or config.sabotage.base)
    with open_sandbox(root, config.sandbox) as sandbox:
        result = sabotage(sandbox, config, changed)
    return CheckReport(
        subject=config.project.name,
        status="pass" if result.status == "pass" else "fail",
        started_at=started,
        duration_s=round(time.monotonic() - clock, 3),
        results=[result],
    )


def sabotage(sandbox: Sandbox, config: ProjectConfig, changed: Lines) -> CheckResult:
    """The verdict on the tests, for a sandbox that already holds the changed code."""
    spec, clock = config.sabotage, time.monotonic()
    check = next((c for c in config.checks if c.name == spec.check), None)
    if check is None:
        raise ConfigError(f"[sabotage] check = {spec.check!r} is not one of the [[checks]]")
    changed = {p: n for p, n in sorted(changed.items()) if n and _is_source(p, spec)}
    tally = Tally()
    if changed:
        before = sandbox.exec(check.run, timeout_s=check.timeout_s)
        if not before.ok:
            tally.problems.append(f"check '{check.name}' must pass before the code is broken")
        else:
            end = clock + spec.timeout_s
            patience = max(10, round(before.duration_s * 5))  # a break can cause an endless loop
            python = {p: n for p, n in changed.items() if p.endswith(".py")}
            if python:
                _python(sandbox, spec, check, python, end, patience, tally)
            for path in [p for p in changed if p.endswith(JAVASCRIPT)]:
                _javascript(sandbox, spec, check, path, changed[path], end, patience, tally)
    return _verdict(spec, changed, tally, time.monotonic() - clock)


def _verdict(spec: SabotageSpec, changed: Lines, tally: Tally, duration_s: float) -> CheckResult:
    tried = tally.noticed + len(tally.unnoticed)
    share = tally.noticed / tried if tried else 1.0
    failed = tried > 0 and share < spec.min_noticed
    left = tally.not_reached or tally.files_not_reached
    status = "error" if tally.problems else "fail" if failed else "pass"
    if status == "pass" and left and not tried:
        status = "timeout"  # nothing was tried, so nothing was shown
    summary = list(tally.problems)
    if failed:
        summary.append(
            f"tests noticed {share:.0%} of the breaks, and {spec.min_noticed:.0%} is needed. "
            "Add or sharpen a test for each line below"
        )
    summary += tally.unnoticed[:SHOWN]
    if len(tally.unnoticed) > SHOWN:
        summary.append(f"and {len(tally.unnoticed) - SHOWN} more")
    if left:
        files = (
            f" and all of {', '.join(tally.files_not_reached)}" if tally.files_not_reached else ""
        )
        summary.append(
            f"out of time ({spec.timeout_s}s) with {tally.not_reached} breaks{files} not tried"
        )
    if not changed:
        summary.append("no changed line of code to break")
    return CheckResult(
        name=NAME,
        kind="sabotage",
        command=["factory", "check", "--sabotage"],
        status=status,
        exit_code=None,
        duration_s=round(duration_s, 3),
        summary=summary,
        output="\n".join(tally.unnoticed),
        metrics={
            "breaks_tried": tried,
            "unnoticed": len(tally.unnoticed),
            "not_tried": tally.not_reached,
            "noticed_share": round(share, 3),
        },
    )


def _python(
    box: Sandbox,
    spec: SabotageSpec,
    check: CheckSpec,
    changed: Lines,
    end: float,
    patience: int,
    tally: Tally,
) -> None:
    config, session = "/tmp/sabotage.toml", "/tmp/sabotage.sqlite"
    # The tool puts its own Python first in PATH, where the project's packages are missing.
    path = box.exec(["printenv", "PATH"]).output.strip()
    settings = {
        "module-path": list(changed),
        "timeout": float(patience),
        "excluded-modules": [],
        "test-command": shlex.join(["env", "-u", "VIRTUAL_ENV", f"PATH={path}", *check.run]),
    }
    lines = ["[cosmic-ray]", *(f"{k} = {json.dumps(v)}" for k, v in settings.items())]
    lines += ["[cosmic-ray.distributor]", 'name = "local"']
    box.exec(["tee", config], stdin="\n".join(lines).encode())
    wanted = json.dumps({path: sorted(numbers) for path, numbers in changed.items()})
    steps = [
        # Tests that cannot even start here would look like tests that notice everything.
        ["cosmic-ray", "baseline", config],
        ["cosmic-ray", "init", config, session],
        ["python", "-c", _PICK.read_text(encoding="utf-8"), session, wanted, str(spec.per_line)],
    ]
    for step in steps:
        done = box.exec([*spec.python_tool, *step], timeout_s=_left(end))
        if done.timed_out:
            tally.files_not_reached += changed
            return
        if not done.ok:
            tally.problems.append(f"could not plan the breaks: {done.output.strip()[-800:]}")
            return
    # Running out of time is fine: what was tried so far is already saved.
    box.exec([*spec.python_tool, "cosmic-ray", "exec", config, session], timeout_s=_left(end))
    dump = box.exec([*spec.python_tool, "cosmic-ray", "dump", session], timeout_s=120)
    read_cosmic_ray(dump.output, tally)


def read_cosmic_ray(dump: str, tally: Tally) -> None:
    for line in dump.splitlines():
        if not line.startswith("["):
            continue
        item, result = json.loads(line)
        if result is None:
            tally.not_reached += 1
        elif result["test_outcome"] == "survived":
            at = item["mutations"][0]
            changes = [
                x for x in (result["diff"] or "").splitlines() if x[:3] not in ("---", "+++")
            ]
            old = next((x[1:].strip() for x in changes if x.startswith("-")), "?")
            new = next((x[1:].strip() for x in changes if x.startswith("+")), "nothing")
            where = f"{at['module_path']}:{at['start_pos'][0]}"
            tally.unnoticed.append(f"{where}: no test noticed `{old}` becoming `{new}`")
        elif result["worker_outcome"] in ("normal", "timeout"):
            tally.noticed += 1


def _javascript(
    box: Sandbox,
    spec: SabotageSpec,
    check: CheckSpec,
    path: str,
    lines: set[int],
    end: float,
    patience: int,
    tally: Tally,
) -> None:
    report, config = "/tmp/stryker.json", "/tmp/stryker.config.json"
    if _left(end) <= 1:
        tally.files_not_reached.append(path)
        return
    settings = {
        "testRunner": "command",
        "commandRunner": {"command": shlex.join(check.run)},
        "mutate": [f"{path}:{first}-{last}" for first, last in _ranges(lines)],
        "reporters": ["json"],
        "jsonReporter": {"fileName": report},
        "tempDirName": "/tmp/stryker",
        "timeoutMS": patience * 1000,
        "allowEmpty": True,
    }
    box.exec(["rm", "-f", report])
    box.exec(["tee", config], stdin=json.dumps(settings).encode())
    done = box.exec([*spec.javascript_tool, "run", config], timeout_s=_left(end))
    if done.timed_out:
        tally.files_not_reached.append(path)
        return
    saved = box.exec(["cat", report])
    if not saved.ok:
        tally.problems.append(f"could not break {path}: {done.output.strip()[-800:]}")
        return
    read_stryker(saved.output, tally)


def read_stryker(report: str, tally: Tally) -> None:
    for path, file in json.loads(report)["files"].items():
        source = file["source"].splitlines()
        for m in file["mutants"]:
            if m["status"] in ("Killed", "Timeout"):
                tally.noticed += 1
            elif m["status"] in ("Survived", "NoCoverage"):
                start, end = m["location"]["start"], m["location"]["end"]
                old = source[start["line"] - 1].strip()
                same_line = start["line"] == end["line"]
                part = source[start["line"] - 1][start["column"] - 1 : end["column"] - 1]
                new = m.get("replacement", "nothing").strip()
                was = f"`{part}` in `{old}`" if same_line else f"`{old}` and on"
                tally.unnoticed.append(
                    f"{path}:{start['line']}: no test noticed {was} becoming `{new[:120]}`"
                )


def _left(end: float) -> float:
    return max(1.0, round(end - time.monotonic(), 1))


def _is_source(path: str, spec: SabotageSpec) -> bool:
    if not path.endswith((".py", *JAVASCRIPT)):
        return False
    name = PurePosixPath(path).name
    return not any(fnmatchcase(path, p) or fnmatchcase(name, p) for p in spec.exclude)


def _ranges(lines: Iterable[int]) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    for line in sorted(lines):
        if ranges and line == ranges[-1][1] + 1:
            ranges[-1] = (ranges[-1][0], line)
        else:
            ranges.append((line, line))
    return ranges


def changed_lines(diff: str) -> dict[str, set[int]]:
    """Lines a git diff adds or changes, numbered as they are afterwards."""
    found: dict[str, set[int]] = {}
    path, at, left = None, 0, 0
    for line in diff.splitlines():
        if left <= 0 and (header := _FILE.match(line)):
            path = None if header[1] == "/dev/null" else header[1].strip('"')
        elif hunk := _HUNK.match(line):
            at, left = int(hunk[1]), int(hunk[2] or 1)
        elif left > 0 and path and line[:1] in ("+", " ", ""):
            if line.startswith("+"):
                found.setdefault(path, set()).add(at)
            at, left = at + 1, left - 1
    return found


def changed_since(root: Path, base: str) -> dict[str, set[int]]:
    """Lines changed since the branch left `base`, saved or not, below the project's folder."""

    def git(*args: str) -> str:
        done = subprocess.run(
            ["git", "-c", "core.quotepath=false", *args], cwd=root, capture_output=True
        )
        if done.returncode:
            detail = done.stderr.decode("utf-8", "replace").strip()
            raise ConfigError(f"cannot compare with {base!r} (set it with --base): {detail}")
        return done.stdout.decode("utf-8", "replace")

    start = git("merge-base", "HEAD", base).strip()
    diff = ["diff", "--unified=0", "--no-color", "--no-ext-diff", "--no-renames", "--relative"]
    found = changed_lines(git(*diff, "--src-prefix=a/", "--dst-prefix=b/", start, "--", "."))
    for path in git("ls-files", "--others", "--exclude-standard").splitlines():
        if path.endswith((".py", *JAVASCRIPT)):
            text = (root / path).read_text(encoding="utf-8", errors="replace")
            found[path] = set(range(1, len(text.splitlines()) + 1))
    return found
