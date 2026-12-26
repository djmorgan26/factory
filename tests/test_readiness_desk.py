"""Browser, gRPC, WebSocket and queue probes on a real cluster, with faults we planted.

Each planted fault must be caught, and by the probe that is meant to catch it.
"""

import os
import shutil
from pathlib import Path

import pytest

from factory.config import load_config
from factory.readiness import run_readiness
from factory.readiness.cluster import docker

pytestmark = pytest.mark.cluster

DESK = Path(__file__).with_name("desk_app")
NAME = f"desk-{os.getpid()}"  # its own cluster, so several test runs can share a machine
PNG = b"\x89PNG\r\n"


@pytest.fixture(scope="module", autouse=True)
def one_cluster():
    yield
    docker(["rm", "--force", "--volumes", f"factory-k3s-{NAME}"], check=False)


@pytest.fixture
def probe(tmp_path):
    def run(bug, *only, sabotage=False):
        root = tmp_path / "desk"
        shutil.copytree(DESK, root, ignore=shutil.ignore_patterns(".factory"))
        config = root / "factory.toml"
        config.write_text(config.read_text().replace('name = "desk"', f'name = "{NAME}"', 1))
        deploy = root / "deploy" / "all.yaml"
        deploy.write_text(deploy.read_text().replace('value: ""', f'value: "{bug}"'))
        report, folder = run_readiness(root, load_config(root), only, True, sabotage)
        return {r.name: r for r in report.results}, folder

    return run


def test_a_healthy_app_passes_every_probe(probe):
    results, _ = probe("")
    assert all(r.status == "pass" for r in results.values()), [
        (r.name, r.summary) for r in results.values() if r.status != "pass"
    ]
    assert results["browser-journeys"].metrics["journeys_passed"] == 1
    work = results["no-lost-work"].metrics
    assert work["jobs"] > 500 and work["lost"] == work["handled_twice"] == 0
    for name in ("grpc-load", "websocket-load"):
        assert results[name].metrics["requests_per_s"] > 15


def test_a_failed_journey_shows_what_the_person_saw(probe):
    results, folder = probe("wrong-words", "browser-journeys")
    result = results["browser-journeys"]
    assert result.status == "fail"
    assert "someone can ask a question" in " ".join(result.summary)
    assert (folder / result.files[0]).read_bytes().startswith(PNG)
    page = (folder / "report.html").read_text(encoding="utf-8")
    assert f'<img src="{result.files[0]}"' in page
    assert "factory-file" not in result.output


def test_a_field_without_a_label_is_caught(probe):
    results, folder = probe("no-label", "accessible-pages")
    result = results["accessible-pages"]
    assert result.status == "fail" and "rule label" in result.output
    assert (folder / result.files[0]).read_bytes().startswith(PNG)


@pytest.mark.parametrize(
    ("bug", "words"),
    [("loses-work", "accepted jobs were lost"), ("repeats-work", "handled more than once")],
)
def test_lost_and_repeated_work_is_caught(bug, words, probe):
    result = probe(bug, "no-lost-work")[0]["no-lost-work"]
    assert result.status == "fail" and words in " ".join(result.summary), result.summary


def test_every_probe_notices_a_broken_app(probe):
    names = ["browser-journeys", "accessible-pages", "no-lost-work", "grpc-load", "websocket-load"]
    results, _ = probe("", *names, sabotage=True)
    assert {n: r.status for n, r in results.items()} == dict.fromkeys(names, "pass"), [
        (r.name, r.summary) for r in results.values()
    ]
