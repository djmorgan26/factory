import os
import shutil
from pathlib import Path

import pytest
from hypothesis import settings

from factory.sandbox.docker import docker_ready
from factory.secrets.gcp import gcp_ready

# A busy machine is not a bug: property tests judge answers, not how long one example took.
settings.register_profile("factory", deadline=None)
settings.load_profile("factory")


REPO = Path(__file__).resolve().parents[1]
PRACTICE_APP = REPO / "examples" / "practice-app"


def pytest_collection_modifyitems(config, items):
    needs = {
        "integration": (lambda: shutil.which("uv") is not None, "uv is not installed"),
        "docker": (docker_ready, "Docker with Linux containers is not available"),
        "gcp": (gcp_ready, "Google Application Default Credentials are not available"),
        "cluster": (
            lambda: os.environ.get("FACTORY_CLUSTER_TESTS") == "1" and docker_ready(),
            "slow: starts clusters or fetches tools; set FACTORY_CLUSTER_TESTS=1 to run",
        ),
        "stack": (
            lambda: os.environ.get("FACTORY_STACK_TESTS") == "1",
            "pulls large images; set FACTORY_STACK_TESTS=1 to run",
        ),
    }
    for marker, (available, reason) in needs.items():
        marked = [item for item in items if marker in item.keywords]
        if marked and not available():
            for item in marked:
                item.add_marker(pytest.mark.skip(reason=reason))
