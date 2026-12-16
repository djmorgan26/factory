"""The gcp backend: Google Secret Manager.

The SDK is an optional dependency (`factory[gcp]`) and is imported only when a client is
first needed, so the rest of the factory imports no vendor SDK.

Free tier limits are per billing account: 6 active secret versions and 10,000 reads a
month. Disabled versions still count, so setting a value destroys every older version.
Google deletes a secret for good at its `expire_time`.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from factory.config import SecretsSpec
from factory.secrets import policy
from factory.secrets.base import SecretError, SecretInfo, check_name
from factory.secrets.redaction import register

LABELS = {"managed-by": "factory"}
NOT_FOUND = 404


def make_client() -> Any:
    """A Secret Manager client signed in with Application Default Credentials."""
    try:
        from google.cloud import secretmanager
    except ImportError:
        raise SecretError(
            "the gcp backend needs google-cloud-secret-manager: run `uv sync --extra gcp`"
        ) from None
    try:
        return secretmanager.SecretManagerServiceClient()
    except Exception as exc:
        raise SecretError(
            f"cannot sign in to Google Cloud ({type(exc).__name__}): "
            "run `gcloud auth application-default login`"
        ) from None


def adc_file() -> Path:
    """Where Application Default Credentials live: the file Google's libraries read first."""
    explicit = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if explicit:
        return Path(explicit)
    config = os.environ.get("CLOUDSDK_CONFIG")
    if config:
        folder = Path(config)
    elif os.name == "nt" and os.environ.get("APPDATA"):
        folder = Path(os.environ["APPDATA"]) / "gcloud"
    else:
        folder = Path.home() / ".config" / "gcloud"
    return folder / "application_default_credentials.json"


def gcp_ready() -> bool:
    """True when the SDK is installed and an Application Default Credentials file loads.

    Without the file, `google.auth.default()` falls back to probing the Compute Engine
    metadata server, which takes seconds to time out off Google Cloud. So check it first.
    """
    if not adc_file().is_file():
        return False
    try:
        import google.auth

        google.auth.default()
    except Exception:
        return False
    return True


def _is_not_found(exc: Exception) -> bool:
    return getattr(exc, "code", None) == NOT_FOUND


def _state(version: Any) -> str:
    return getattr(version.state, "name", str(version.state))


def _last(path: str) -> str:
    return path.rsplit("/", 1)[-1]


class GcpStore:
    tracks_expiry = True

    def __init__(self, spec: SecretsSpec, client: Any = None) -> None:
        if not spec.project:
            raise SecretError("the gcp backend needs project under [secrets] in factory.toml")
        self.spec = spec
        self.parent = f"projects/{spec.project}"
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            self._client = make_client()
        return self._client

    def _path(self, name: str) -> str:
        return f"{self.parent}/secrets/{check_name(name)}"

    def get(self, name: str) -> SecretStr:
        try:
            response = self.client.access_secret_version(
                request={"name": f"{self._path(name)}/versions/latest"}
            )
        except Exception as exc:
            if _is_not_found(exc):
                raise SecretError(f"{name} is not in Secret Manager ({self.parent})") from None
            raise
        value = response.payload.data.decode("utf-8")
        register(value)
        return SecretStr(value)

    def set(self, name: str, value: SecretStr, days: int) -> SecretInfo:
        policy.validate_days(days, self.spec)
        raw = value.get_secret_value()
        if not raw:
            raise SecretError("refusing to store an empty value")
        path = self._path(name)
        expires = policy.expiry(datetime.now(UTC), days)
        try:
            self.client.get_secret(request={"name": path})
            exists = True
        except Exception as exc:
            if not _is_not_found(exc):
                raise
            exists = False
        if not exists:
            self.client.create_secret(
                request={
                    "parent": self.parent,
                    "secret_id": name,
                    "secret": {
                        "replication": {"automatic": {}},
                        "labels": LABELS,
                        "expire_time": expires,
                    },
                }
            )
        version = self.client.add_secret_version(
            request={"parent": path, "payload": {"data": raw.encode("utf-8")}}
        )
        if exists:
            self.client.update_secret(
                request={
                    "secret": {"name": path, "expire_time": expires},
                    "update_mask": {"paths": ["expire_time"]},
                }
            )
        for old in self.client.list_secret_versions(request={"parent": path}):
            if _last(old.name) != _last(version.name) and _state(old) != "DESTROYED":
                self.client.destroy_secret_version(request={"name": old.name})
        return SecretInfo(name, version.create_time, expires, _last(version.name))

    def list(self) -> list[SecretInfo]:
        infos = []
        for secret in self.client.list_secrets(request={"parent": self.parent}):
            versions = self.client.list_secret_versions(
                request={"parent": secret.name, "filter": "state:ENABLED"}
            )
            latest = max(versions, key=lambda v: v.create_time, default=None)
            infos.append(
                SecretInfo(
                    name=_last(secret.name),
                    created=latest.create_time if latest else None,
                    expires=secret.expire_time or None,
                    version=_last(latest.name) if latest else None,
                )
            )
        return sorted(infos, key=lambda i: i.name)
