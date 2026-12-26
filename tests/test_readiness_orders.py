"""Sign-in and broken dependencies on a real cluster, with an app whose faults we planted.

Each planted fault must be caught, and by the probe that is meant to catch it.
"""

import secrets
import shutil
from pathlib import Path

import pytest

from factory.config import load_config
from factory.readiness import prune_clusters, run_readiness

pytestmark = pytest.mark.cluster

ORDERS = Path(__file__).with_name("orders_app")
TOKENS = {name: secrets.token_hex(16) for name in ("ALICE_TOKEN", "BOB_TOKEN")}


@pytest.fixture(scope="module", autouse=True)
def one_cluster():
    yield
    prune_clusters()


@pytest.fixture
def probe(tmp_path):
    def run(bug, *only, sabotage=False):
        root = tmp_path / "orders"
        shutil.copytree(ORDERS, root, ignore=shutil.ignore_patterns(".factory", ".env"))
        (root / ".env").write_text("".join(f"{k}={v}\n" for k, v in TOKENS.items()))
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
