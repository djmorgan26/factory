"""Sign-in and broken dependencies on a real cluster, with an app whose faults we planted.

Each planted fault must be caught, and by the probe that is meant to catch it.
"""

import os
import secrets
import shutil
from pathlib import Path

import pytest

from factory.config import load_config
from factory.readiness import run_readiness
from factory.readiness.cluster import docker

pytestmark = pytest.mark.cluster

ORDERS = Path(__file__).with_name("orders_app")
NAME = f"orders-{os.getpid()}"  # its own cluster, so several test runs can share a machine
TOKENS = {name: secrets.token_hex(16) for name in ("ALICE_TOKEN", "BOB_TOKEN")}


@pytest.fixture(scope="module", autouse=True)
def one_cluster():
    yield
    docker(["rm", "--force", "--volumes", f"factory-k3s-{NAME}"], check=False)


@pytest.fixture
def probe(tmp_path):
    def run(bug, *only, sabotage=False):
        root = tmp_path / "orders"
        shutil.copytree(ORDERS, root, ignore=shutil.ignore_patterns(".factory", ".env"))
        (root / ".env").write_text("".join(f"{k}={v}\n" for k, v in TOKENS.items()))
        config = root / "factory.toml"
        config.write_text(config.read_text().replace('name = "orders"', f'name = "{NAME}"', 1))
        deploy = root / "deploy" / "all.yaml"
        deploy.write_text(deploy.read_text().replace('value: ""', f'value: "{bug}"'))
        report, folder = run_readiness(root, load_config(root), only, True, sabotage)
        for saved in folder.iterdir():
            text = saved.read_text(encoding="utf-8")
            assert not [t for t in TOKENS.values() if t in text], f"{saved.name} holds a secret"
        return {r.name: r for r in report.results}

    return run


def test_probes_sign_in_with_a_token_or_a_key(probe):
    names = ["private-data", "odd-input", "steady-load-with-key", "api-attack-scan"]
    results = probe("", *names)
    assert {n: r.status for n, r in results.items()} == dict.fromkeys(names, "pass"), [
        r.summary for r in results.values()
    ]


def test_one_user_reading_anothers_data_is_caught(probe):
    result = probe("open-orders", "private-data")["private-data"]
    assert result.status == "fail"
    assert "WRONG /orders/of/alice: another signed-in user got 200" in result.output


def test_the_privacy_probe_notices_a_shared_cache(probe):
    result = probe("", "private-data", sabotage=True)["private-data"]
    assert result.status == "pass" and "someone not signed in got 200" in result.output


@pytest.mark.parametrize("name", ["slow-dependency", "broken-dependency", "missing-dependency"])
def test_an_app_that_copes_with_its_dependency_passes(name, probe):
    result = probe("", name)[name]
    assert result.status == "pass", result.summary
    assert "store:9000 is now fine" in result.output


@pytest.mark.parametrize(
    ("bug", "name", "moment"),
    [
        ("hangs", "slow-dependency", "response time in ms during the fault"),
        ("stays-down", "missing-dependency", "share of requests that failed once it was over"),
    ],
)
def test_an_app_that_does_not_cope_is_caught(bug, name, moment, probe):
    result = probe(bug, name)[name]
    assert result.status == "fail"
    assert [line for line in result.summary if moment in line], result.summary


def test_the_breaking_point_of_a_known_ceiling_is_found(probe):
    result = probe("ceiling", "breaking-point")["breaking-point"]
    assert result.status == "pass", result.summary
    assert result.metrics["rate_that_held"] == pytest.approx(100, rel=0.15)  # 2 replicas, 50 each
    assert any("broke at" in line for line in result.summary)


def test_a_climb_that_never_breaks_the_app_says_so(probe):
    result = probe("", "breaking-point")["breaking-point"]
    assert result.metrics["rate_that_held"] == 160
    assert "still fine at 160 a second, the most it was asked to try" in result.summary


@pytest.mark.parametrize(("bug", "expected"), [("leaks", "fail"), ("", "pass")])
def test_a_long_run_catches_a_leak_and_only_a_leak(bug, expected, probe):
    result = probe(bug, "long-run")["long-run"]
    assert result.status == expected, result.summary
    assert any("keeps using more memory mb" in line for line in result.summary) == bool(bug)
