"""Readiness on a real cluster, for a project that is not a service.

The practice app's own probes, and its sabotage run, are separate CI jobs. Needs Docker.
"""

import json
import time

import pytest

from factory.config import load_config
from factory.readiness import K3sCluster, images, prune_clusters, run_readiness
from factory.readiness.cluster import docker, full_name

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
command = ["python", "escape.py"]
"""


ESCAPE = """
import socket, time
end = time.time() + 5
while time.time() < end:  # from the pod's first moment, when network rules may lag
    try:
        socket.create_connection(("1.1.1.1", 443), 1)
    except OSError as problem:
        print(problem)
        time.sleep(0.01)
    else:
        raise SystemExit("reached the internet")
"""


@pytest.mark.parametrize(("sign", "expected"), [("+", "pass"), ("*", "pass"), ("-", "fail")])
def test_a_library_is_tested_in_its_own_image(sign, expected, tmp_path):
    (tmp_path / "factory.toml").write_text(CONFIG)
    (tmp_path / "sums.py").write_text(f"def add(a, b):\n    return a {sign} b\n")
    (tmp_path / "Dockerfile").write_text("FROM python:3.13-slim\nCOPY *.py ./\n")
    (tmp_path / "escape.py").write_text(ESCAPE)
    report, folder = run_readiness(tmp_path, load_config(tmp_path), keep=True)
    adds, reaches = report.results
    assert adds.status == expected, adds.summary
    assert reaches.status == "pass", reaches.summary
    assert (folder / "report.html").is_file()


MIRRORED = (
    """
[project]
name = "library"

[readiness]
manifests = "deploy"
url = "http://app:8000"
image = "python:3.13-slim"
mirrors = { "never.example.com" = "127.0.0.1:5055/copied" }

[[readiness.probes]]
name = "both-answer"
image = "python:3.13-slim"
command = ["python", "-c", """
    + repr("import urllib.request as r; [r.urlopen(f'http://{h}:8000') for h in ('app', 'store')]")
    + "]"
)

WORKLOAD = """
apiVersion: apps/v1
kind: {kind}
metadata: {{name: {name}}}
spec:
  {extra}
  selector: {{matchLabels: {{app: {name}}}}}
  template:
    metadata: {{labels: {{app: {name}}}}}
    spec:
      containers:
        - name: main
          image: {image}
          imagePullPolicy: Always
          workingDir: /data
          command: [python, -m, http.server]
          readinessProbe: {{tcpSocket: {{port: 8000}}}}
          volumeMounts: [{{name: data, mountPath: /data}}]
      volumes: [{volume}]
---
apiVersion: v1
kind: Service
metadata: {{name: {name}}}
spec: {{selector: {{app: {name}}}, ports: [{{port: 8000}}]}}
---
"""
CLAIM = """
apiVersion: v1
kind: PersistentVolumeClaim
metadata: {name: kept}
spec: {accessModes: [ReadWriteOnce], resources: {requests: {storage: 10Mi}}}
"""


@pytest.fixture
def registry():
    """A company registry that holds an image no public registry has."""
    name, copy = "factory-test-registry", "127.0.0.1:5055/copied/team/store:1"
    docker(["rm", "--force", name], check=False)
    docker(["run", "-d", "--name", name, "-p", "127.0.0.1:5055:5000", "registry:3"], timeout=300)
    try:
        docker(["pull", "--quiet", "python:3.13-slim"], timeout=600)
        docker(["tag", "python:3.13-slim", copy])
        for attempt in range(20):
            if docker(["push", "--quiet", copy], check=attempt == 19).returncode == 0:
                break
            time.sleep(0.5)
        docker(["rmi", copy])
        yield "never.example.com/team/store:1"
    finally:
        docker(["rmi", copy, "never.example.com/team/store:1"], check=False)
        docker(["rm", "--force", "--volumes", name], check=False)


def test_every_image_can_come_from_a_company_registry(registry, tmp_path):
    (tmp_path / "factory.toml").write_text(MIRRORED)
    (tmp_path / "deploy").mkdir()
    app = WORKLOAD.format(
        kind="Deployment", name="app", extra="", image="app", volume="{name: data, emptyDir: {}}"
    )
    store = WORKLOAD.format(
        kind="StatefulSet",
        name="store",
        extra="serviceName: store",
        image=registry,
        volume="{name: data, persistentVolumeClaim: {claimName: kept}}",
    )
    (tmp_path / "deploy" / "all.yaml").write_text(app + store + CLAIM)
    config = load_config(tmp_path)
    report, _ = run_readiness(tmp_path, config, keep=True)
    assert report.status == "pass", report.results[0].summary

    cluster = K3sCluster("factory-k3s-library")
    listed = {"/".join(full_name(name)) for name in images(tmp_path, config)}
    inside = json.loads(docker(["exec", cluster.name, "crictl", "images", "-o", "json"]).stdout)
    here = {tag for image in inside["images"] for tag in image["repoTags"]}
    ours = {name for name in here if "factory-app-" not in name}
    assert ours <= listed, "`factory readiness images` must not miss any"
    events = cluster.must(["get", "events", "-A"])
    assert "Pulling image" not in events, "the cluster fetches nothing by itself"


@pytest.fixture(scope="module", autouse=True)
def one_cluster():
    yield
    prune_clusters()
