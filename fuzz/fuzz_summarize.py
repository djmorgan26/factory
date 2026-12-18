"""Fuzz the check output summarizer, which reads whatever a check printed.

The summary must never raise, must stay within its line and width limits, must only
quote lines that are in the output, and must be empty only when the output is blank.
"""

from __future__ import annotations

import contextlib
import sys

try:
    import atheris
except ImportError:  # tests/test_fuzz.py replays the corpus without atheris
    atheris = None

with atheris.instrument_imports(include=["factory"]) if atheris else contextlib.nullcontext():
    from factory.checks.summarize import MAX_LINES, MAX_WIDTH, summarize

KINDS = ("pytest", "ruff", "generic")


def test_one_input(data: bytes) -> None:
    kind = KINDS[data[0] % len(KINDS)] if data else "generic"
    output = data[1:].decode("utf-8", "replace")
    lines = summarize(kind, output)

    assert len(lines) <= MAX_LINES
    assert bool(lines) == any(line.strip() for line in output.splitlines())
    for line in lines:
        assert len(line) <= MAX_WIDTH
        clipped = len(line) == MAX_WIDTH and line.endswith("...")
        assert (line[:-3] if clipped else line) in output, "summary line not in the output"


def main() -> None:
    atheris.Setup(sys.argv, test_one_input)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
