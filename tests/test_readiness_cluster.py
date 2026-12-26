"""Do the probes catch a bad app? Breaks the shop on purpose and expects each to notice.

A test suite that passes a broken app is worse than none, so this is the test that gives
the readiness results their meaning. Needs Docker and pulls large images.
"""

import shutil

import pytest
from conftest import PRACTICE_APP

from factory.config import load_config
from factory.readiness import prune_clusters, run_readiness

pytestmark = pytest.mark.cluster

API, SHOP, CONFIG = "shop/api.py", "deploy/shop.yaml", "factory.toml"
QUICK = [(CONFIG, 'RATE = "40", DURATION = "20s"', 'RATE = "40", DURATION = "6s"')]
READY = """          readinessProbe:
            httpGet: {path: /healthz, port: 8000}
            periodSeconds: 1
"""
BROKEN = {
    "crashes on a quantity it should reject": (
        "odd-input",
        [(API, "if not whole or not 1 <= value", "if False and not 1 <= value")],
    ),
    "takes too long to answer": (
        "steady-load",
        [
            *QUICK,
            (API, "    cart = Cart(CATALOG)\n", "    cart = Cart(CATALOG)\n    time.sleep(0.6)\n"),
        ],
    ),
    "gets traffic before it is ready": (
        "survives-lost-replicas",
        [
            (SHOP, READY, ""),
            (API, "    server = Server(", "    time.sleep(5)\n    server = Server("),
        ],
    ),
    "leaves out a security header": (
        "attack-scan",
        [(API, '        self.send_header("X-Content-Type-Options", "nosniff")\n', "")],
    ),
}


@pytest.fixture(scope="module", autouse=True)
def one_cluster():
    yield
    prune_clusters()


@pytest.mark.parametrize("fault", BROKEN)
def test_a_broken_app_fails_its_probe(fault, tmp_path):
    probe, edits = BROKEN[fault]
    root = tmp_path / "app"
    shutil.copytree(PRACTICE_APP, root, ignore=shutil.ignore_patterns(".venv", ".factory"))
    for name, old, new in [
        *edits,
        (CONFIG, 'name = "practice-app"', 'name = "broken-shop"'),  # its own cluster
    ]:
        text = (root / name).read_text(encoding="utf-8")
        assert text.count(old) == 1, f"{name} changed; update this test: {old!r}"
        (root / name).write_text(text.replace(old, new), encoding="utf-8")
    report = run_readiness(root, load_config(root), only=[probe], keep=True)
    result = report.results[0]
    assert result.status == "fail", (result.status, result.summary)
    assert result.summary, "a failure must say what is wrong"
    print(fault, "->", result.summary[:6])
