"""Secrets by name: Secret Manager or a .env file, always with an expiry, never printed."""

from __future__ import annotations

from pathlib import Path

from factory.config import SecretsSpec
from factory.secrets.base import SecretError, SecretInfo, SecretStore
from factory.secrets.env import EnvStore, read_env_file
from factory.secrets.gcp import GcpStore
from factory.secrets.redaction import redact, register

__all__ = [
    "SecretError",
    "SecretInfo",
    "SecretStore",
    "open_store",
    "redact",
    "register",
    "required_names",
]


def required_names(root: Path, spec: SecretsSpec) -> list[str]:
    """Every secret name the project needs, from its example file."""
    return sorted(read_env_file(root / spec.example_file))


def open_store(root: Path, spec: SecretsSpec) -> SecretStore:
    """Open the store the spec names. Paths in the spec are relative to `root`."""
    if spec.backend == "env":
        return EnvStore(root / spec.env_file, known=required_names(root, spec))
    if spec.backend == "gcp":
        return GcpStore(spec)
    raise SecretError(f"unknown secrets backend: {spec.backend}")
