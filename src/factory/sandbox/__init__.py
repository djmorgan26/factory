"""Sandboxes: isolated copies of a project where untrusted commands run."""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import AbstractContextManager
from pathlib import Path

from factory.config import SandboxSpec
from factory.sandbox.base import ExecResult, ModelDoor, Sandbox, SandboxError, SandboxNeeds
from factory.sandbox.docker import open_docker_sandbox, remove

__all__ = [
    "ExecResult",
    "ModelDoor",
    "Sandbox",
    "SandboxError",
    "SandboxNeeds",
    "open_sandbox",
    "prune",
]


def open_sandbox(
    source: Path,
    spec: SandboxSpec,
    exclude: Sequence[str] = (),
    needs: SandboxNeeds | None = None,
) -> AbstractContextManager[Sandbox]:
    """Open a sandbox on a copy of `source`, using the provider the spec names."""
    if spec.provider == "docker":
        return open_docker_sandbox(source, spec, exclude, needs or SandboxNeeds())
    raise SandboxError(f"unknown sandbox provider: {spec.provider}")


def prune() -> int:
    """Remove sandboxes left behind by a crash. Returns how many objects went."""
    return remove()
