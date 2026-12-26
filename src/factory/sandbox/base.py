"""The `Sandbox` interface: an isolated copy of a project where untrusted commands run."""

from __future__ import annotations

import io
import os
import tarfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path
from typing import Protocol

from pydantic import SecretStr


class SandboxError(Exception):
    """A sandbox could not be created or used. The message says what to fix."""


@dataclass(frozen=True)
class ExecResult:
    command: list[str]
    exit_code: int
    output: str
    duration_s: float
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


@dataclass(frozen=True)
class ModelDoor:
    """Lets a sandbox call one model endpoint without ever holding its key.

    The sandbox gets a plain URL (`Sandbox.model_url`). Outside the sandbox, the egress
    proxy adds the key, forwards the call to `upstream` and counts it against `max_calls`.
    """

    upstream: str
    api_key: SecretStr | None = None
    max_calls: int | None = None
    network: str | None = None


@dataclass(frozen=True)
class SandboxNeeds:
    """What a worker needs its sandbox to have, beyond the defaults."""

    dockerfile: Path | None = None  # a layer on top of the sandbox image
    build_args: Mapping[str, str] = field(default_factory=dict)
    model: ModelDoor | None = None


class Sandbox(Protocol):
    """What every sandbox provides, whatever runs it (Docker now, Kubernetes later).

    A sandbox starts as a copy of a project, holds no credentials, reaches only
    allowlisted hosts, and is destroyed when its context manager exits.
    """

    name: str
    model_url: str | None

    def exec(
        self, command: Sequence[str], timeout_s: float | None = None, stdin: bytes | None = None
    ) -> ExecResult:
        """Run a command in the project folder. Output is stdout and stderr combined."""
        ...

    def diff(self) -> str:
        """Changes made inside the sandbox since it was created, as a git diff."""
        ...

    def egress_log(self) -> list[dict]:
        """Every outbound request the sandbox made, and whether it was allowed."""
        ...


def is_excluded(rel: Path, patterns: Iterable[str]) -> bool:
    """Plain names match any part of the path; names starting with '/' match from the root.

    A match on a folder excludes everything inside it.
    """
    parts = rel.parts
    for pattern in patterns:
        if pattern.startswith("/"):
            prefixes = ("/".join(parts[: i + 1]) for i in range(len(parts)))
            if any(fnmatch(prefix, pattern[1:]) for prefix in prefixes):
                return True
        elif any(fnmatch(part, pattern) for part in parts):
            return True
    return False


def workspace_tar(source: Path, exclude: Iterable[str]) -> bytes:
    """Pack a project folder for upload. Excluded folders are never entered, and
    symlinks are kept as links, never followed."""
    patterns = list(exclude)
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for folder, dirs, files in os.walk(source):
            base = Path(folder)
            dirs[:] = sorted(
                d for d in dirs if not is_excluded((base / d).relative_to(source), patterns)
            )
            for name in [*dirs, *sorted(files)]:
                path = base / name
                rel = path.relative_to(source)
                if is_excluded(rel, patterns):
                    continue
                info = tar.gettarinfo(str(path), arcname=rel.as_posix())
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                if info.isfile():
                    with path.open("rb") as handle:
                        tar.addfile(info, handle)
                elif info.isdir() or info.issym():
                    tar.addfile(info)
    return buffer.getvalue()
