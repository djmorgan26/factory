"""Testing in a cluster that others use: what is refused, and that a real run stays inside.

The cluster tests treat a local cluster as if a team already had it.
"""

import contextlib
import json
import shutil
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from factory.config import ConfigError, ReadinessSpec, load_config
from factory.readiness import cluster as clusters
from factory.readiness import run_readiness
from factory.readiness.cluster import ClusterError, docker, open_cluster
from factory.readiness.existing import ExistingCluster, name_in, use_existing
from factory.readiness.runner import Run

DESK = Path(__file__).with_name("desk_app")
WIDE = """namespaces ns v1 false Namespace
nodes no v1 false Node
clusterroles rbac.authorization.k8s.io/v1 false ClusterRole
"""


def spec(**existing):
    given = {"port": 80, "probes": [{"use": "steady-load"}]}
    return ReadinessSpec(**given, existing={"context": "team-tests", **existing})


@pytest.fixture
def team():
    cluster = ExistingCluster(spec())
    cluster.must = lambda args, **_: WIDE
    return cluster


def workload(**pod):
    return {"kind": "Deployment", "metadata": {"name": "x"}, "spec": {"template": {"spec": pod}}}


@pytest.mark.parametrize(
    ("obj", "words"),
    [
        ({"kind": "ClusterRole", "metadata": {"name": "x"}}, "whole cluster"),
        ({"kind": "Namespace", "metadata": {"name": "x"}}, "whole cluster"),
        ({"kind": "Ingress", "metadata": {"name": "x"}}, "other networks"),
        ({"kind": "NetworkPolicy", "metadata": {"name": "x"}}, "keeps closed"),
        (
            {"kind": "Service", "metadata": {"name": "x"}, "spec": {"type": "LoadBalancer"}},
            "other networks",
        ),
        (workload(hostNetwork=True), "control its node"),
        (workload(volumes=[{"hostPath": {"path": "/"}}]), "control its node"),
        (workload(containers=[{"securityContext": {"privileged": True}}]), "control its node"),
    ],
)
def test_what_reaches_beyond_the_namespace_is_refused(team, obj, words):
    with pytest.raises(ConfigError, match=words):
        team.check_objects([obj])


def test_an_ordinary_app_is_accepted(team):
    service = {"kind": "Service", "metadata": {"name": "x"}, "spec": {"ports": [{"port": 1}]}}
    team.check_objects([workload(containers=[{"image": "x"}]), service])


@pytest.mark.parametrize(
    ("command", "fine"),
    [
        ("rollout restart deployment/shop", True),
        ("delete pods -l app=shop --grace-period=0 --force", True),
        ("exec deployment/shop -- kill -n 9 node", True),
        ("delete node/worker-1", False),
        ("cordon no worker-1", False),
        ("delete pods --all -A", False),
        ("delete pods --all -nkube-system", False),
        ("delete pods --all --namespace=other", False),
        ("--context=prod delete pods --all", False),
        ("delete pods,ns other", False),
    ],
)
def test_a_fault_may_break_only_the_runs_own_things(team, command, fine):
    if fine:
        return team.check_fault(command.split())
    with pytest.raises(ConfigError, match="beyond the run's own namespace"):
        team.check_fault(command.split())


def test_the_cluster_must_be_named():
    with pytest.raises(ValueError, match="context"):
        ReadinessSpec(port=80, probes=[{"use": "steady-load"}], existing={})


def test_every_command_names_the_cluster():
    """kubectl's own current context, which may be production, is never used."""
    cluster = ExistingCluster(spec(kubectl=[sys.executable, "-c", "import sys; print(sys.argv)"]))
    assert "'--context', 'team-tests', 'get', 'pods'" in cluster.kubectl(["get", "pods"])[1]


def test_images_get_a_name_the_cluster_can_pull():
    there = "registry.example.com/team"
    digest = "sha256:" + "ab" * 32
    assert name_in(there, "python:3.13-slim") == f"{there}/library/python:3.13-slim"
    assert name_in(there, "ghcr.io/a/b") == f"{there}/a/b:latest"
    assert name_in(there + "/", "localhost:5000/a:1") == f"{there}/a:1"
    assert name_in(there, f"a/b:2@{digest}") == f"{there}/a/b:sha256-{'ab' * 16}a"
    with pytest.raises(ConfigError, match="set `registry`"):
        ExistingCluster(spec()).load_image("factory-app-shop:abc")
    assert ExistingCluster(spec()).load_image("shop:1") == "shop:1"


# With real clusters.


@pytest.fixture
def desk(tmp_path):
    root = tmp_path / "desk"
    shutil.copytree(DESK, root)

    def configured(name, **settings):
        kubectl = ["docker", "exec", "-i", name, "kubectl"]
        given = {"context": "default", "kubectl": kubectl, **settings}
        lines = "\n".join(f"{k} = {json.dumps(v)}" for k, v in given.items())
        text = (root / "factory.toml").read_text(encoding="utf-8")
        image = "" if "registry" in given else 'image = "desk:prebuilt"\n'
        text = text.replace("[readiness]\n", f"[readiness.existing]\n{lines}\n[readiness]\n{image}")
        (root / "factory.toml").write_text(text, encoding="utf-8")
        return root, load_config(root)

    return configured


@pytest.mark.cluster
def test_a_run_in_a_shared_cluster_works_and_leaves_nothing_behind(desk, tmp_path):
    local = ReadinessSpec(port=80, probes=[{"use": "steady-load"}])
    docker(["build", "--quiet", "--tag", "desk:prebuilt", str(DESK)])
    with open_cluster(local) as cluster:
        root, config = desk(cluster.name)
        names = ["no-lost-work", "websocket-load"]
        used = [p.image for p in config.readiness.probes if p.name in names]
        text = (root / "deploy" / "all.yaml").read_text(encoding="utf-8")
        others = {w for w in text.split() if "@sha256:" in w}
        for name in {*used, *others, "desk:prebuilt", config.readiness.sabotage_image}:
            cluster.load_image(name)
        before = cluster.must(["get", "namespaces", "-o", "name"])
        report, _ = run_readiness(root, config, names)
        assert report.status == "pass", [(r.name, r.summary) for r in report.results]
        assert cluster.must(["get", "namespaces", "-o", "name"]) == before


@pytest.mark.cluster
def test_a_cluster_that_ignores_the_rules_is_refused_before_any_probe(desk, monkeypatch):
    """The same cluster, with network rules and then CPU limits switched off."""
    files = clusters._files
    local = ReadinessSpec(port=80, probes=[{"use": "steady-load"}])
    monkeypatch.setattr(clusters.K3sCluster, "_check_cpu_limits", lambda *_: None)
    monkeypatch.setattr(clusters, "STAY_INSIDE", "true")
    for settings, words in (
        ("disable-network-policy: true", "a pod reached an address outside"),
        ("kubelet-arg: [cpu-cfs-quota=false]", "CPU limits are not enforced"),
    ):
        extra = {"etc/rancher/k3s/config.yaml": settings.encode()}
        monkeypatch.setattr(clusters, "_files", lambda c, extra=extra: files({**c, **extra}))
        with open_cluster(local) as cluster:
            cluster.load_image("python:3.13-slim")
            shared = local.model_copy(
                update={
                    "existing": spec(
                        context="default", kubectl=["docker", "exec", "-i", cluster.name, "kubectl"]
                    ).existing
                }
            )
            with use_existing(shared) as there, pytest.raises(ClusterError, match=words):
                Run(there, shared, "never-started:1").deploy(Path())
            assert "factory-readiness" not in cluster.must(["get", "namespaces", "-o", "name"])


@pytest.mark.cluster
def test_images_are_pushed_to_the_teams_registry():
    name = "factory-test-registry"
    docker(["rm", "--force", name], check=False)
    docker(["run", "--detach", "--name", name, "-p", "127.0.0.1:5055:5000", "registry:3"])
    try:
        for _ in range(60):  # it takes a moment to listen
            with contextlib.suppress(OSError):
                urllib.request.urlopen("http://localhost:5055/v2/", timeout=2).close()
                break
            time.sleep(0.5)
        cluster = ExistingCluster(spec(registry="localhost:5055/team"))
        there = cluster.load_image("python:3.13-slim")
        docker(["manifest", "inspect", "--insecure", there])
        assert docker(["image", "inspect", there], check=False).returncode != 0, "left behind"
    finally:
        docker(["rm", "--force", name], check=False)
