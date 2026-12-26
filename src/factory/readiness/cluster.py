"""A real Kubernetes cluster in one Docker container (k3s): free, local, gone afterwards.

kubectl runs only inside that container, so nothing here can touch another cluster,
whatever this machine's own kubectl points at. Every image comes from the local Docker,
which already has this machine's sign-ins, proxy and certificates. The cluster itself
cannot pull anything.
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
from typing import IO

from factory.config import ReadinessSpec
from factory.sandbox.docker import docker_ready
from factory.secrets import redact

log = logging.getLogger(__name__)

LABEL = "factory.cluster"
CTR = ("ctr", "--namespace", "k8s.io")
UNUSED = ("traefik", "servicelb", "metrics-server", "gateway-api-crd")
REGISTRIES_PATH = "etc/rancher/k3s/registries.yaml"
# Every registry leads nowhere, so an image nobody listed fails instead of being fetched.
NO_PULLS = b"""mirrors:
  "*":
    endpoint: ["http://127.0.0.1:1"]
"""
CONTAINERD_PATH = "var/lib/rancher/k3s/agent/etc/containerd/config-v3.toml.d/factory.toml"
# Lets pods start where Docker itself runs in a container or VM without full privileges.
CONTAINERD = b"""version = 3
[plugins.'io.containerd.cri.v1.runtime']
  restrict_oom_score_adj = true
"""


# Pods reach pods; anything they send further has no route. Kubernetes' own network rules
# start a moment after a pod does, which would leave an attack tool that moment.
PODS, PODS_SIDE = "10.42.0.0/16", "cni0"
STAY_INSIDE = f"""set -e
ip route add unreachable default table 100
ip rule add iif {PODS_SIDE} lookup 100 priority 101
ip rule add iif {PODS_SIDE} to {PODS} lookup main priority 100
"""


class ClusterError(Exception):
    """The cluster could not do its job. Says nothing about the app under test."""


def docker(
    args: Sequence[str],
    *,
    stdin: bytes | IO[bytes] | None = None,
    timeout: float = 120,
    check: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    try:
        given = {"input": stdin} if stdin is None or isinstance(stdin, bytes) else {"stdin": stdin}
        proc = subprocess.run(["docker", *args], capture_output=True, timeout=timeout, **given)
    except subprocess.TimeoutExpired:
        raise ClusterError(f"docker {args[0]} timed out after {timeout:.0f}s") from None
    if check and proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise ClusterError(f"docker {args[0]} failed: {detail[-1500:]}")
    return proc


def full_name(image: str) -> tuple[str, str]:
    """Registry and the rest, with what Docker leaves out filled in."""
    first, _, rest = image.partition("/")
    if rest and ("." in first or ":" in first or first == "localhost"):
        return first, rest
    return "docker.io", image if rest else f"library/{image}"


def fetch(image: str, mirrors: dict[str, str]) -> None:
    """Make sure the local Docker has the image, from the registry's mirror if it has one."""
    if docker(["image", "inspect", image], check=False).returncode == 0:
        return
    registry, path = full_name(image)
    source = f"{mirrors[registry].rstrip('/')}/{path}" if registry in mirrors else image
    log.info("pulling %s (first use only)", source)
    docker(["pull", "--quiet", source], timeout=1200)
    if source != image and "@" not in image:
        docker(["tag", source, image])


@contextmanager
def saved(image: str) -> Iterator[IO[bytes]]:
    """The image as an archive, streamed so it never has to fit in memory or on disk."""
    save = subprocess.Popen(
        ["docker", "save", image], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )
    try:
        yield save.stdout
    finally:
        save.stdout.close()
        save.wait()


@contextmanager
def complete_copy(image: str, recipe: str | None = None) -> Iterator[str]:
    """A freshly built copy, removed afterwards. Unchanged unless a recipe says otherwise.

    Some Docker versions (29.4 for one) save certain images without their content. The
    archive of a copy is complete.
    """
    copy = f"factory-copy:{uuid.uuid4().hex[:12]}"
    docker(["build", "--quiet", "--tag", copy, "-"], stdin=(recipe or f"FROM {image}").encode())
    try:
        yield copy
    finally:
        docker(["rmi", copy], check=False)


def image_size(image: str) -> int | None:
    """Bytes on this machine, or None if it is not here yet."""
    found = docker(["image", "inspect", "-f", "{{.Size}}", image], check=False)
    return int(found.stdout) if found.returncode == 0 else None


class Cluster:
    """What a run needs from a cluster, wherever that is."""

    namespace = "factory-readiness"
    pull_policy = "Never"  # copied in already; nothing is fetched
    shared = False  # True when it holds other people's work too

    def kubectl(
        self, args: Sequence[str], *, stdin: str | None = None, timeout: float = 60
    ) -> tuple[int, str]:
        """Exit code and output. kubectl's own errors are results, not exceptions."""
        raise NotImplementedError

    def load_image(self, image: str) -> str:
        """Make an image available to pods. Returns the name they know it by."""
        raise NotImplementedError

    def must(self, args: Sequence[str], **options) -> str:
        code, output = self.kubectl(args, **options)
        if code != 0:
            raise ClusterError(f"kubectl {' '.join(args[:3])} failed: {output.strip()[-1500:]}")
        return output


class K3sCluster(Cluster):
    def __init__(self, name: str, mirrors: dict[str, str] | None = None) -> None:
        self.name, self.mirrors = name, mirrors or {}

    def kubectl(
        self, args: Sequence[str], *, stdin: str | None = None, timeout: float = 60
    ) -> tuple[int, str]:
        proc = docker(
            ["exec", *(["-i"] if stdin is not None else []), self.name, "kubectl", *args],
            stdin=stdin.encode() if stdin is not None else None,
            timeout=timeout,
            check=False,
        )
        output = proc.stdout + (proc.stderr if proc.returncode else b"")
        return proc.returncode, redact(output.decode("utf-8", "replace"))

    def load_image(self, image: str) -> str:
        """Copy an image from the local Docker, pulling it first if Docker lacks it."""
        fetch(image, self.mirrors)
        self._copy(image)
        return image

    def _copy(self, image: str) -> None:
        known = docker(["exec", self.name, "crictl", "inspecti", image], check=False)
        if known.returncode == 0:
            return
        log.info("copying %s into the cluster", image)
        # An image pinned by digest is saved without its name, so it goes in under another one.
        pinned = f"factory-copy:{uuid.uuid4().hex[:12]}" if "@" in image else None
        if pinned:
            docker(["tag", image, pinned])
        try:
            if self._import(pinned or image) is None:
                return self._rename(pinned, image) if pinned else None
        finally:
            if pinned:
                docker(["rmi", pinned], check=False)
        with complete_copy(image) as copy:
            problem = self._import(copy)
        if problem:
            raise ClusterError(f"could not copy {image} into the cluster: {problem}")
        self._rename(copy, image)

    def _rename(self, old: str, new: str) -> None:
        names = ["/".join(full_name(name)) for name in (old, new)]
        docker(["exec", self.name, *CTR, "images", "tag", "--force", *names])
        docker(["exec", self.name, *CTR, "images", "rm", names[0]])

    def _import(self, image: str) -> str | None:
        """Returns what went wrong, or None."""
        with saved(image) as archive:
            command = ["exec", "-i", self.name, *CTR, "images", "import", "-"]
            done = docker(command, stdin=archive, timeout=900, check=False)
        if done.returncode == 0:
            return None
        return done.stderr.decode("utf-8", "replace").strip()[-1500:]

    def load_system_images(self, spec: ReadinessSpec) -> None:
        """Straight after the start, so they are there when the cluster first asks for them."""
        deadline = time.monotonic() + spec.start_timeout_s
        while docker(["exec", self.name, "ctr", "version"], check=False).returncode != 0:
            if time.monotonic() > deadline:
                return  # wait_ready says what is wrong, with the logs
            time.sleep(0.3)
        for image in spec.system_images:
            self.load_image(image)

    def wait_ready(self, timeout_s: float) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            code, output = self.kubectl(["get", "nodes", "--no-headers"])
            if code == 0 and " Ready " in output:
                # The default account comes a moment later, and pods need it.
                if self.kubectl(["get", "serviceaccount", "default"])[0] == 0:
                    self._check_cpu_limits(output.split()[0])
                    return self._wait_for_names(deadline)
            state = docker(["inspect", "-f", "{{.State.Running}}", self.name], check=False)
            if state.stdout.strip() != b"true":
                break
            time.sleep(1)
        logs = docker(["logs", "--tail", "15", self.name], check=False)
        tail = (logs.stdout + logs.stderr).decode("utf-8", "replace")
        raise ClusterError(f"the cluster was not ready after {timeout_s:.0f}s:\n{tail}")

    def _wait_for_names(self, deadline: float) -> None:
        """Without the cluster's own DNS, no pod finds another by name."""
        dns = ["-n", "kube-system", "rollout", "status", "deployment/coredns", "--timeout=5s"]
        while time.monotonic() < deadline:
            code, output = self.kubectl(dns)
            if code == 0:
                return
            time.sleep(1)
        about = ["-n", "kube-system", "describe", "pods", "-l", "k8s-app=kube-dns"]
        logs = ["-n", "kube-system", "logs", "deployment/coredns", "--tail=20"]
        found = [output, self.kubectl(about)[1][-2500:], self.kubectl(logs)[1]]
        raise ClusterError("the cluster's DNS did not start:\n" + "\n".join(found))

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
    for image in [spec.cluster_image, *spec.system_images]:
        fetch(image, spec.mirrors)
    files = {CONTAINERD_PATH: CONTAINERD, REGISTRIES_PATH: NO_PULLS}
    docker(
        [
            *("create", "--name", name, "--label", f"{LABEL}=1", "--privileged"),
            *("--tmpfs", "/run", "--tmpfs", "/var/run", "--memory", spec.cluster_memory),
            *("--cgroupns", "private"),  # without it, k3s may drop every pod's CPU limit
            *(["--cpus", str(spec.cluster_cpus)] if spec.cluster_cpus else []),
            *(spec.cluster_image, "server", "--disable-default-registry-endpoint"),
            f"--cluster-cidr={PODS}",
            *(f"--disable={part}" for part in UNUSED),
            *(["--kubelet-arg=fail-cgroupv1=false"] if version == b"1" else []),
        ],
        timeout=600,
    )
    docker(["cp", "-", f"{name}:/"], stdin=_files(files))
    docker(["start", name])
    docker(["exec", name, "sh", "-c", STAY_INSIDE])


@contextmanager
def open_cluster(spec: ReadinessSpec, keep_as: str | None = None) -> Iterator[K3sCluster]:
    """A ready cluster, removed when the block ends unless it is kept under a name."""
    if not docker_ready():
        raise ClusterError("Docker is not running, or does not run Linux containers")
    name = f"factory-k3s-{keep_as or uuid.uuid4().hex[:10]}"
    running = docker(["inspect", "-f", "{{.State.Running}}", name], check=False)
    cluster = K3sCluster(name, spec.mirrors)
    try:
        if running.stdout.strip() != b"true":
            docker(["rm", "--force", "--volumes", name], check=False)
            log.info("starting a local Kubernetes cluster")
            _start(name, spec)
            cluster.load_system_images(spec)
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
