"""Fuzz the .env parser in factory.secrets.

The parser must only ever raise SecretError, and its messages must name the line,
never its contents, since a line may hold a secret. Any value written double-quoted,
with the parser's escapes, must read back unchanged.
"""

from __future__ import annotations

import contextlib
import sys

try:
    import atheris
except ImportError:  # tests/test_fuzz.py replays the corpus without atheris
    atheris = None

with atheris.instrument_imports(include=["factory"]) if atheris else contextlib.nullcontext():
    from factory.secrets.base import NAME, SecretError
    from factory.secrets.env import parse_env

REASONS = {
    "expected NAME=value",
    "missing closing quote",
    "unexpected text after the closing quote",
}
ESCAPES = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\r": "\\r", "\t": "\\t"}


def test_one_input(data: bytes) -> None:
    text = data.decode("utf-8", "replace")
    try:
        values = parse_env(text)
    except SecretError as exc:
        source, number, reason = str(exc).split(":", 2)
        assert source == ".env" and number.isdigit(), str(exc)
        assert reason.strip() in REASONS, "error text may hold line contents"
    else:
        assert all(NAME.fullmatch(name) for name in values)

    quoted = "".join(ESCAPES.get(char, char) for char in text)
    assert parse_env(f'KEY="{quoted}"') == {"KEY": text}, "quoted value changed"


def main() -> None:
    atheris.Setup(sys.argv, test_one_input)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
