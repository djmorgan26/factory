"""A real Kubernetes cluster in one Docker container (k3s): free, local, gone afterwards.

kubectl runs only inside that container, so nothing here can touch another cluster,
whatever this machine's own kubectl points at. Images come from the local Docker, so
the cluster never needs a registry login.
"""

from __future__ import annotations

import io
import json
import logging
import subprocess
import tarfile
import time
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

from factory.config import ReadinessSpec
from factory.sandbox.docker import ca_bundle, docker_ready

log = logging.getLogger(__name__)

LABEL = "factory.cluster"
CA_PATH = "etc/factory-ca.pem"
CONTAINERD_PATH = "var/lib/rancher/k3s/agent/etc/containerd/config-v3.toml.d/factory.toml"
# Lets pods start where Docker itself runs in a container or VM without full privileges.
CONTAINERD = b"""version = 3
[plugins.'io.containerd.cri.v1.runtime']
  restrict_oom_score_adj = true
"""


class ClusterError(Exception):
    """The cluster could not do its job. Says nothing about the app under test."""


def docker(
    args: Sequence[str], *, stdin: bytes | None = None, timeout: float = 120, check: bool = True
) -> subprocess.CompletedProcess[bytes]:
    try:
        proc = subprocess.run(["docker", *args], input=stdin, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ClusterError(f"docker {args[0]} timed out after {timeout:.0f}s") from None
    if check and proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise ClusterError(f"docker {args[0]} failed: {detail[-1500:]}")
    return proc


class K3sCluster:
    def __init__(self, name: str) -> None:
        self.name = name

    def kubectl(
        self, args: Sequence[str], *, stdin: str | None = None, timeout: float = 60
    ) -> tuple[int, str]:
        """Exit code and output. kubectl's own errors are results, not exceptions."""
        proc = docker(
            ["exec", *(["-i"] if stdin is not None else []), self.name, "kubectl", *args],
            stdin=stdin.encode() if stdin is not None else None,
            timeout=timeout,
            check=False,
        )
        output = proc.stdout + (proc.stderr if proc.returncode else b"")
        return proc.returncode, output.decode("utf-8", "replace")

    def must(self, args: Sequence[str], **options) -> str:
        code, output = self.kubectl(args, **options)
        if code != 0:
            raise ClusterError(f"kubectl {' '.join(args[:3])} failed: {output.strip()[-1500:]}")
        return output

    def apply(self, *objects: dict) -> None:
        body = {"apiVersion": "v1", "kind": "List", "items": list(objects)}
        self.must(["apply", "-f", "-"], stdin=json.dumps(body))

    def load_image(self, image: str) -> None:
        """Copy an image from the local Docker, pulling it first if Docker lacks it."""
        if docker(["image", "inspect", image], check=False).returncode != 0:
            log.info("pulling %s (first use only)", image)
            docker(["pull", "--quiet", image], timeout=1200)
        known = docker(["exec", self.name, "crictl", "inspecti", image], check=False)
        if known.returncode == 0:
            return
        log.info("copying %s into the cluster", image)
        save = subprocess.Popen(["docker", "save", image], stdout=subprocess.PIPE)
        load = ["docker", "exec", "-i", self.name, "ctr", "--namespace", "k8s.io"]
        done = subprocess.run(
            [*load, "images", "import", "-"], stdin=save.stdout, capture_output=True, timeout=900
        )
        save.stdout.close()
        if save.wait() != 0 or done.returncode != 0:
            detail = done.stderr.decode("utf-8", "replace").strip()
            raise ClusterError(f"could not copy {image} into the cluster: {detail[-1500:]}")

    def wait_ready(self, timeout_s: float) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            code, output = self.kubectl(["get", "nodes", "--no-headers"])
            if code == 0 and " Ready " in output:
                # The default account comes a moment later, and pods need it.
                if self.kubectl(["get", "serviceaccount", "default"])[0] == 0:
                    return self._check_cpu_limits(output.split()[0])
            state = docker(["inspect", "-f", "{{.State.Running}}", self.name], check=False)
            if state.stdout.strip() != b"true":
                break
            time.sleep(1)
        logs = docker(["logs", "--tail", "15", self.name], check=False)
        tail = (logs.stdout + logs.stderr).decode("utf-8", "replace")
        raise ClusterError(f"the cluster was not ready after {timeout_s:.0f}s:\n{tail}")

    def _check_cpu_limits(self, node: str) -> None:
        """A cluster that ignores CPU limits would make every scale result meaningless."""
        settings = json.loads(self.must(["get", "--raw", f"/api/v1/nodes/{node}/proxy/configz"]))
        if not settings["kubeletconfig"].get("cpuCFSQuota"):
            raise ClusterError("this cluster does not enforce CPU limits, so no result would hold")


def _files(contents: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for path, data in contents.items():
            info = tarfile.TarInfo(path)
            info.size, info.mode = len(data), 0o644
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _start(name: str, spec: ReadinessSpec) -> None:
    version = docker(["info", "--format", "{{.CgroupVersion}}"]).stdout.strip()
    ca = ca_bundle()
    files = {CONTAINERD_PATH: CONTAINERD}
    if ca:
        files[CA_PATH] = ca.read_bytes()
    docker(
        [
            *("create", "--name", name, "--label", f"{LABEL}=1", "--privileged"),
            *("--tmpfs", "/run", "--tmpfs", "/var/run", "--memory", spec.cluster_memory),
            *("--cgroupns", "private"),  # without it, k3s may drop every pod's CPU limit
            *(["--cpus", str(spec.cluster_cpus)] if spec.cluster_cpus else []),
            *(["--env", f"SSL_CERT_FILE=/{CA_PATH}"] if ca else []),
            *(spec.cluster_image, "server", "--disable=traefik", "--disable=servicelb"),
            *(["--kubelet-arg=fail-cgroupv1=false"] if version == b"1" else []),
        ],
        timeout=600,
    )
    docker(["cp", "-", f"{name}:/"], stdin=_files(files))
    docker(["start", name])


@contextmanager
def open_cluster(spec: ReadinessSpec, keep_as: str | None = None) -> Iterator[K3sCluster]:
    """A ready cluster, removed when the block ends unless it is kept under a name."""
    if not docker_ready():
        raise ClusterError("Docker is not running, or does not run Linux containers")
    name = f"factory-k3s-{keep_as or uuid.uuid4().hex[:10]}"
    running = docker(["inspect", "-f", "{{.State.Running}}", name], check=False)
    cluster = K3sCluster(name)
    try:
        if running.stdout.strip() != b"true":
            docker(["rm", "--force", "--volumes", name], check=False)
            log.info("starting a local Kubernetes cluster")
            _start(name, spec)
        cluster.wait_ready(spec.start_timeout_s)
        yield cluster
    finally:
        if keep_as is None:
            docker(["rm", "--force", "--volumes", name], check=False)


def prune_clusters() -> int:
    """Remove every cluster this tool made, kept ones too. Returns how many."""
    found = docker(["ps", "-aq", "--filter", f"label={LABEL}"]).stdout.decode().split()
    if found:
        docker(["rm", "--force", "--volumes", *found])
    return len(found)
