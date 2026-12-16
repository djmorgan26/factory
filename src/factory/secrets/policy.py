"""Expiry rules for secrets. A personal Google account has no org policy, so this code is it."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from factory.config import SecretsSpec
from factory.secrets.base import SecretError, SecretInfo


@dataclass(frozen=True)
class Finding:
    name: str
    level: Literal["fail", "warn"]
    problem: str


def validate_days(days: int, spec: SecretsSpec) -> int:
    if not 1 <= days <= spec.max_days:
        raise SecretError(f"days must be from 1 to {spec.max_days}, got {days}")
    return days


def expiry(now: datetime, days: int) -> datetime:
    return now + timedelta(days=days)


def days_left(info: SecretInfo, now: datetime) -> int | None:
    return None if info.expires is None else (info.expires - now).days


def check(
    infos: Iterable[SecretInfo],
    now: datetime,
    spec: SecretsSpec,
    required: Iterable[str] = (),
    tracks_expiry: bool = True,
) -> list[Finding]:
    """Findings for required names that are missing and, when the store tracks expiry,
    secrets that never expire, have expired, are valid too long or expire soon."""
    infos = list(infos)
    have = {i.name for i in infos}
    findings = [Finding(n, "fail", "missing from the store") for n in required if n not in have]
    if not tracks_expiry:
        return findings
    for info in infos:
        if info.expires is None:
            findings.append(Finding(info.name, "fail", "never expires"))
            continue
        if info.expires <= now:
            findings.append(Finding(info.name, "fail", "expired"))
            continue
        if info.created and info.expires - info.created > timedelta(days=spec.max_days):
            valid = math.ceil((info.expires - info.created) / timedelta(days=1))
            findings.append(
                Finding(info.name, "fail", f"valid for {valid} days, more than {spec.max_days}")
            )
        left = info.expires - now
        if left <= timedelta(days=spec.warn_days):
            findings.append(Finding(info.name, "warn", f"expires in {left.days} days"))
    return findings
