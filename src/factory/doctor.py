"""Check that this machine has what the factory needs."""

from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import Literal

MIN_PYTHON = (3, 12)

# The CLIs agents and people use. Add a tool here and agents learn about it from `doctor`.
REQUIRED = [
    ("uv", ["uv", "--version"], "install from https://docs.astral.sh/uv/"),
    ("git", ["git", "--version"], "install git"),
]
OPTIONAL = [
    ("docker", ["docker", "info", "--format", "Docker {{.ServerVersion}}"], "needed for sandboxes"),
    ("ollama", ["ollama", "--version"], "local models for the fast tier"),
    ("gh", ["gh", "--version"], "GitHub: issues, pull requests, CI runs"),
    ("gcloud", ["gcloud", "--version"], "Google Cloud: secrets, state, infra"),
    ("terraform", ["terraform", "version"], "infrastructure as code in infra/"),
]


@dataclass(frozen=True)
class Finding:
    name: str
    status: Literal["pass", "warn", "fail"]
    detail: str


def _version(cmd: list[str]) -> str | None:
    if shutil.which(cmd[0]) is None:
        return None
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = (proc.stdout or proc.stderr).strip().splitlines()
    return out[0] if proc.returncode == 0 and out else None


def run_doctor() -> list[Finding]:
    findings = []

    py = sys.version_info
    findings.append(
        Finding(
            "python",
            "pass" if py[:2] >= MIN_PYTHON else "fail",
            f"{py.major}.{py.minor}.{py.micro} (needs {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+)",
        )
    )

    for name, cmd, hint in REQUIRED:
        found = _version(cmd)
        findings.append(Finding(name, "pass" if found else "fail", found or f"missing: {hint}"))

    for name, cmd, purpose in OPTIONAL:
        found = _version(cmd)
        detail = f"{found} ({purpose})" if found else f"missing; {purpose}"
        findings.append(Finding(name, "pass" if found else "warn", detail))
    return findings
