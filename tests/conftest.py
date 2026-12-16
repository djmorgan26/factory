import shutil
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
PRACTICE_APP = REPO / "examples" / "practice-app"


def pytest_collection_modifyitems(config, items):
    if shutil.which("uv"):
        return
    skip = pytest.mark.skip(reason="uv is not installed")
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)
