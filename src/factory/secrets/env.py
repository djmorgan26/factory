"""The env backend: a `.env` file plus the process environment. Read-only.

For people without Google Cloud, and for offline use. The environment wins over the file.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping
from pathlib import Path

from pydantic import SecretStr

from factory.secrets.base import NAME, SecretError, SecretInfo, check_name
from factory.secrets.redaction import register

_LINE = re.compile(rf"\s*(?:export\s+)?({NAME.pattern})\s*=(.*)")
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}
# Only these end a line. str.splitlines() also splits on form feeds, U+2028 and other
# characters that may sit inside a quoted value.
_NEWLINE = re.compile(r"\r\n?|\n")


def _quoted(rest: str, where: str) -> str:
    """Parse a quoted value. Double quotes take escapes; single quotes are literal."""
    quote, out, i = rest[0], [], 1
    while i < len(rest):
        char = rest[i]
        if char == quote:
            tail = rest[i + 1 :].strip()
            if tail and not tail.startswith("#"):
                raise SecretError(f"{where}: unexpected text after the closing quote")
            return "".join(out)
        if char == "\\" and quote == '"' and i + 1 < len(rest):
            nxt = rest[i + 1]
            out.append(_ESCAPES.get(nxt, "\\" + nxt))
            i += 2
            continue
        out.append(char)
        i += 1
    raise SecretError(f"{where}: missing closing quote")


def parse_env(text: str, source: str = ".env") -> dict[str, str]:
    """Parse .env text: `KEY=value`, optional `export`, `#` comments, single or double quotes.

    Errors name the line, never its contents, since a line may hold a value.
    """
    values: dict[str, str] = {}
    for number, line in enumerate(_NEWLINE.split(text), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        where = f"{source}:{number}"
        match = _LINE.fullmatch(line)
        if not match:
            raise SecretError(f"{where}: expected NAME=value")
        name, raw = match.group(1), match.group(2)
        rest = raw.strip()
        if rest[:1] in ("'", '"'):
            values[name] = _quoted(rest, where)
        else:
            # A '#' starts a comment only after whitespace, so `KEY=a#b` keeps its '#'.
            values[name] = re.split(r"\s#", raw, maxsplit=1)[0].strip()
    return values


def read_env_file(path: Path) -> dict[str, str]:
    """Values from a .env file, or nothing when it does not exist."""
    if not path.is_file():
        return {}
    return parse_env(path.read_text(encoding="utf-8"), source=path.name)


class EnvStore:
    """Values from `env_file`, overridden by the environment.

    `known` are names worth looking for in the environment (from .env.example), so `list`
    does not report every variable the shell happens to have.
    """

    tracks_expiry = False

    def __init__(
        self,
        env_file: Path,
        known: Iterable[str] = (),
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self.env_file = env_file
        self.known = list(known)
        self.environ = os.environ if environ is None else environ

    def _values(self) -> dict[str, str]:
        values = read_env_file(self.env_file)
        for name in {*values, *self.known}:
            if self.environ.get(name):
                values[name] = self.environ[name]
        return {name: value for name, value in values.items() if value}

    def get(self, name: str) -> SecretStr:
        value = self._values().get(check_name(name))
        if value is None:
            raise SecretError(f"{name} is not set in {self.env_file.name} or the environment")
        register(value)
        return SecretStr(value)

    def set(self, name: str, value: SecretStr, days: int) -> SecretInfo:
        raise SecretError(
            f"the env backend is read-only: edit {self.env_file.name} yourself, "
            'or set backend = "gcp" under [secrets] in factory.toml'
        )

    def list(self) -> list[SecretInfo]:
        return [SecretInfo(name=name) for name in sorted(self._values())]
