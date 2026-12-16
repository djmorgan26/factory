"""Real Secret Manager, in the project named in this repo's factory.toml."""

import uuid

import pytest
from conftest import REPO
from pydantic import SecretStr

from factory.config import load_config
from factory.secrets.gcp import GcpStore

pytestmark = pytest.mark.gcp


def test_set_twice_keeps_one_active_version_and_reads_back():
    store = GcpStore(load_config(REPO).secrets)
    name = f"FACTORY_TEST_{uuid.uuid4().hex[:12]}"
    path = f"{store.parent}/secrets/{name}"
    try:
        store.set(name, SecretStr("first"), 1)
        info = store.set(name, SecretStr("second"), 1)

        versions = store.client.list_secret_versions(request={"parent": path})
        active = [v for v in versions if v.state.name != "DESTROYED"]
        assert [v.name.rsplit("/", 1)[-1] for v in active] == [info.version]
        assert store.get(name).get_secret_value() == "second"

        listed = {i.name: i for i in store.list()}[name]
        assert listed.version == info.version
        assert listed.expires is not None
        # One day of validity, allowing a minute of clock skew with Google.
        assert (listed.expires - listed.created).total_seconds() <= 24 * 3600 + 60
        secret = store.client.get_secret(request={"name": path})
        assert dict(secret.labels) == {"managed-by": "factory"}
    finally:
        try:
            store.client.delete_secret(request={"name": path})
        except Exception as exc:
            if getattr(exc, "code", None) != 404:
                raise
