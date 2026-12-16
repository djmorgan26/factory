"""Redaction: every secret value we hand out is scrubbed from text before it is shown."""

from __future__ import annotations

import logging
import threading

from pydantic import SecretStr

MASK = "[redacted]"

_values: set[str] = set()
_lock = threading.Lock()


def register(value: str | SecretStr) -> None:
    """Remember a value so `redact` removes it from any text."""
    raw = value.get_secret_value() if isinstance(value, SecretStr) else value
    if raw:
        with _lock:
            _values.add(raw)


def redact(text: str) -> str:
    """Replace every registered value in `text`. Longest first, so no part of one leaks."""
    with _lock:
        values = sorted(_values, key=len, reverse=True)
    for value in values:
        text = text.replace(value, MASK)
    return text


def clear() -> None:
    """Forget every registered value (for tests)."""
    with _lock:
        _values.clear()


class RedactFilter(logging.Filter):
    """A logging filter that redacts each record's final message."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = None
        return True
