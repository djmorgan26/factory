"""Pull the lines that matter out of a failed check's output.

A worker retries far better when it sees the failing test, the assertion
and the file location than when it sees a wall of logs.
"""

from __future__ import annotations

import re

MAX_LINES = 30
MAX_WIDTH = 300
TAIL_LINES = 20

_PYTEST_COUNTS = re.compile(r"^=*\s*\d+ (failed|passed|errors?|skipped)\b.*$")
_PYTEST_NOISE = re.compile(r"^E\s+\+\s+(where|and)\b")
_RUFF_LOCATION = re.compile(r"^[^\s:][^:]*:\d+:\d+: ")
_RUFF_COUNTS = re.compile(r"^Found \d+ errors?")


def summarize(kind: str, output: str) -> list[str]:
    lines = [line.rstrip() for line in output.splitlines()]
    if kind == "pytest":
        picked = _pytest(lines)
    elif kind == "ruff":
        picked = [ln for ln in lines if _RUFF_LOCATION.match(ln) or _RUFF_COUNTS.match(ln)]
    else:
        picked = []
    if not picked:
        picked = [ln for ln in lines if ln.strip()][-TAIL_LINES:]
    return [_clip(ln) for ln in _dedupe(picked)[:MAX_LINES]]


def _pytest(lines: list[str]) -> list[str]:
    outcomes = [ln for ln in lines if ln.startswith(("FAILED ", "ERROR "))]
    errors = [ln.strip() for ln in lines if ln.startswith("E   ") and not _PYTEST_NOISE.match(ln)][
        :15
    ]
    counts = [ln.strip("= ") for ln in lines if _PYTEST_COUNTS.match(ln)][-1:]
    return outcomes + errors + counts


def _dedupe(lines: list[str]) -> list[str]:
    seen: set[str] = set()
    return [ln for ln in lines if not (ln in seen or seen.add(ln))]


def _clip(line: str) -> str:
    return line if len(line) <= MAX_WIDTH else line[: MAX_WIDTH - 3] + "..."
