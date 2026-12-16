"""The `SecretStore` interface: secrets by name, with an expiry, never printed."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from pydantic import SecretStr

# Names work as environment variables and as Secret Manager ids alike.
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class SecretError(Exception):
    """A secret could not be read or written. The message says what to fix, never the value."""


@dataclass(frozen=True)
class SecretInfo:
    """What a store says about a secret. There is no value here on purpose."""

    name: str
    created: datetime | None = None
    expires: datetime | None = None
    version: str | None = None


class SecretStore(Protocol):
    """What every backend provides, whatever holds the values (Secret Manager, a .env file)."""

    tracks_expiry: bool
    """False when the backend cannot know when a value expires, so expiry rules do not apply."""

    def get(self, name: str) -> SecretStr:
        """The current value. It is registered for redaction before it is returned."""
        ...

    def set(self, name: str, value: SecretStr, days: int) -> SecretInfo:
        """Store a new value that expires after `days`, and destroy every older value."""
        ...

    def list(self) -> list[SecretInfo]:
        """Metadata for every secret the store holds, never values."""
        ...


def check_name(name: str) -> str:
    if not NAME.fullmatch(name):
        raise SecretError(
            f"bad secret name {name!r}: use letters, digits and underscores, "
            "and do not start with a digit"
        )
    return name
