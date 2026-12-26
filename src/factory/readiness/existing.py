"""Run in a cluster the team already has, where a privileged local container is not allowed.

This cluster holds other people's work, so nothing is assumed. The run gets a namespace of
its own, everything outside it is refused up front, and two things are shown by trying them
before any probe starts: pods cannot reach out of the namespace, and CPU limits hold.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

from factory.config import ConfigError, ReadinessSpec
from factory.readiness.cluster import Cluster, ClusterError, docker, fetch, full_name
from factory.secrets import redact

log = logging.getLogger(__name__)

MADE_HERE = {"made-by": "factory-readiness"}
GUARD = "factory-guard"
# These would open the app to other networks, and at a cloud provider cost money.
OPEN_KINDS = {"Ingress", "Gateway", "HTTPRoute", "GRPCRoute", "TCPRoute"}
OPEN_SERVICES = {"LoadBalancer", "NodePort", "ExternalName"}
# A pod that shares its node's network or files is not held by the namespace's rules.
NODE_SHARING = ("hostNetwork", "hostPID", "hostIPC", "hostPath", "privileged")
ELSEWHERE = re.compile(r"-(n|A)|--(namespace|all-namespaces|context|kubeconfig|cluster|server)")


class ExistingCluster(Cluster):
    pull_policy = "IfNotPresent"
    shared = True

    def __init__(self, spec: ReadinessSpec) -> None:
        self.spec, self.settings = spec, spec.existing
        self.namespace = f"factory-readiness-{uuid.uuid4().hex[:8]}"
        self._wide: set[str] | None = None

    def kubectl(
        self, args: Sequence[str], *, stdin: str | None = None, timeout: float = 60
    ) -> tuple[int, str]:
        command = [*self.settings.kubectl, "--context", self.settings.context, *args]
        try:
            proc = subprocess.run(
                command,
                input=stdin.encode() if stdin is not None else None,
                stdin=subprocess.DEVNULL if stdin is None else None,
                capture_output=True,
                timeout=timeout,
            )
        except FileNotFoundError:
            raise ClusterError(f"{command[0]} is not installed; the cluster needs it") from None
        except subprocess.TimeoutExpired:
            raise ClusterError(f"kubectl {args[0]} timed out after {timeout:.0f}s") from None
        output = proc.stdout + (proc.stderr if proc.returncode else b"")
        return proc.returncode, redact(output.decode("utf-8", "replace"))

    def load_image(self, image: str) -> str:
        """Put an image where the cluster can pull it. Returns its name there."""
        if self.settings.registry is None:
            if image.startswith("factory-"):
                raise ConfigError(
                    f"{image} was built here, and the cluster cannot fetch it: set `registry` "
                    "under [readiness.existing] to one that you can push to and it can pull from"
                )
            return image
        there = name_in(self.settings.registry, image)
        fetch(image, self.spec.mirrors)
        docker(["tag", image, there])
        try:
            log.info("pushing %s", there)
            docker(["push", "--quiet", there], timeout=1200)
        finally:
            docker(["rmi", there], check=False)
        return there

    def check_objects(self, objects: Sequence[dict]) -> None:
        """Refuse what would reach beyond the run's own namespace."""
        wide, problems = self.cluster_wide(), []
        for obj in objects:
            kind, name = obj["kind"], f"{obj['kind']} {obj['metadata'].get('name')}"
            spec = obj.get("spec") or {}
            if kind.lower() in wide:
                problems.append(f"{name} belongs to the whole cluster")
            elif kind in OPEN_KINDS or (kind == "Service" and spec.get("type") in OPEN_SERVICES):
                problems.append(f"{name} would connect the app to other networks")
            elif kind == "NetworkPolicy":
                problems.append(f"{name} could open what the run keeps closed")
            for part in _parts(spec):
                if any(part.get(key) for key in NODE_SHARING):
                    problems.append(f"{name} would share or control its node")
                    break
        if problems:
            raise ConfigError("not in a shared cluster: " + "; ".join(problems))

    def check_fault(self, command: Sequence[str]) -> None:
        """A fault may break only what the run itself deployed."""
        own = command[: command.index("--")] if "--" in command else command
        named = {word for arg in own for word in re.split(r"[/,.=]", arg.lower())}
        if any(ELSEWHERE.match(a) for a in own) or named & self.cluster_wide():
            raise ConfigError(
                f"not in a shared cluster: the fault `kubectl {' '.join(command)}` could reach "
                "beyond the run's own namespace"
            )

    def cluster_wide(self) -> set[str]:
        """Every name for a kind of object that no namespace holds, such as nodes."""
        if self._wide is None:
            text = self.must(["api-resources", "--namespaced=false", "--no-headers"])
            self._wide = set()
            for line in text.splitlines():
                name, *middle, _version, _namespaced, kind = line.split()
                shorts = middle[0].split(",") if middle else []
                self._wide |= {name, kind.lower(), *shorts}
        return self._wide

    def guard(self, image: str) -> dict:
        """Holds a pod back until its network is seen to be closed. Rules start a moment after
        a pod does, and an attack tool must not have that moment."""
        return {"name": "guard", "image": image, "command": ["python", "/factory/guard.py"]}


def name_in(registry: str, image: str) -> str:
    """The same image under another registry, with a tag even if it was pinned by digest."""
    path = full_name(image)[1]
    path, _, digest = path.partition("@")
    name, _, tag = path.partition(":")
    if digest:
        tag = digest.replace(":", "-")[:40]
    return f"{registry.rstrip('/')}/{name}:{tag or 'latest'}"


def _parts(value: object) -> Iterator[dict]:
    if isinstance(value, dict):
        yield value
        value = list(value.values())
    if isinstance(value, list):
        for inner in value:
            yield from _parts(inner)


@contextmanager
def use_existing(spec: ReadinessSpec) -> Iterator[ExistingCluster]:
    """A namespace of the run's own, removed at the end whatever happens."""
    cluster = ExistingCluster(spec)
    where = cluster.settings.context
    code, output = cluster.kubectl(["version", "-o", "json"])
    if code != 0 or "serverVersion" not in output:
        raise ClusterError(f"no answer from the cluster {where!r}: {output.strip()[-500:]}")
    log.info("using the cluster %s, in namespace %s", where, cluster.namespace)
    namespace = {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {"name": cluster.namespace, "labels": MADE_HERE},
    }
    cluster.must(["create", "-f", "-"], stdin=json.dumps(namespace))
    try:
        yield cluster
    finally:
        code, output = cluster.kubectl(["delete", "namespace", cluster.namespace], timeout=180)
        if code != 0:
            log.warning("namespace %s is still there: %s", cluster.namespace, output.strip())
