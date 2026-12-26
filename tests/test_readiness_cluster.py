"""Readiness on a real cluster, for a project that is not a service.

The practice app's own probes, and its sabotage run, are separate CI jobs. Needs Docker.
"""

import pytest

from factory.config import load_config
from factory.readiness import prune_clusters, run_readiness

pytestmark = pytest.mark.cluster

CONFIG = """
[project]
name = "library"

[readiness]
[[readiness.probes]]
name = "adds-up"
command = ["python", "-c", "import sums; assert sums.add(2, 2) == 4, sums.add(2, 2)"]

[[readiness.probes]]
name = "cannot-reach-out"
command = ["python", "-c", "import socket; socket.create_connection(('1.1.1.1', 443), 5)"]
"""


@pytest.mark.parametrize(("sign", "expected"), [("+", "pass"), ("*", "pass"), ("-", "fail")])
def test_a_library_is_tested_in_its_own_image(sign, expected, tmp_path):
    (tmp_path / "factory.toml").write_text(CONFIG)
    (tmp_path / "sums.py").write_text(f"def add(a, b):\n    return a {sign} b\n")
    (tmp_path / "Dockerfile").write_text("FROM python:3.13-slim\nCOPY sums.py ./\n")
    report, folder = run_readiness(tmp_path, load_config(tmp_path), keep=True)
    adds, reaches = report.results
    assert adds.status == expected, adds.summary
    assert reaches.status == "fail" and "Error" in reaches.output, "probes stay in the cluster"
    assert (folder / "report.html").is_file()


@pytest.fixture(scope="module", autouse=True)
def one_cluster():
    yield
    prune_clusters()
