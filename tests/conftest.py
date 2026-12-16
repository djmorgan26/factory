import shutil
from pathlib import Path

import pytest

from factory.sandbox.docker import docker_ready
from factory.secrets.gcp import gcp_ready

REPO = Path(__file__).resolve().parents[1]
PRACTICE_APP = REPO / "examples" / "practice-app"


def pytest_collection_modifyitems(config, items):
    needs = {
        "integration": (lambda: shutil.which("uv") is not None, "uv is not installed"),
        "docker": (docker_ready, "Docker with Linux containers is not available"),
        "gcp": (gcp_ready, "Google Application Default Credentials are not available"),
    }
    for marker, (available, reason) in needs.items():
        marked = [item for item in items if marker in item.keywords]
        if marked and not available():
            for item in marked:
                item.add_marker(pytest.mark.skip(reason=reason))
