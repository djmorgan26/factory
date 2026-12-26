"""Build the app, deploy it to a local cluster, run every probe, and report.

A probe's exit code is the verdict, like any other check. This code adds only what a
single container cannot do: cause faults on time, and compare sizes for a scale probe.
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from factory.checks.runner import OUTPUT_LIMIT
from factory.checks.summarize import summarize
from factory.config import ConfigError, ProbeSpec, ProjectConfig, ReadinessSpec
from factory.contracts import CheckReport, CheckResult
from factory.evidence.recorder import new_run_id
from factory.readiness.cluster import ClusterError, K3sCluster, docker, open_cluster

log = logging.getLogger(__name__)

NAMESPACE = "factory-readiness"
PROBE_LABEL = "factory-probe"
FILES = "probe-files"
READINESS_DIR = Path(".factory") / "readiness"
MAX_FILES_BYTES = 900_000  # a ConfigMap holds at most 1 MiB
ROLLOUT_S = 120
METRICS = re.compile(r"factory-metrics (\{.*?\})")


@dataclass
class Outcome:
    status: str  # pass, fail, timeout or error
    exit_code: int | None
    output: str
    metrics: dict[str, float]
    problem: str | None = None  # set when the output alone does not explain the status


def run_readiness(
    root: Path, config: ProjectConfig, only: Sequence[str] | None = None, keep: bool = False
) -> CheckReport:
    spec = config.readiness
    if spec is None:
        raise ConfigError("factory.toml has no [readiness] section")
    unknown = set(only or ()) - {p.name for p in spec.probes}
    if unknown:
        raise ConfigError(f"unknown probe: {', '.join(sorted(unknown))}")
    probes = [p for p in spec.probes if not only or p.name in only]
    started, clock = datetime.now(UTC), time.monotonic()
    image = build_image(root, config.project.name, spec)
    with open_cluster(spec, keep_as=slug(config.project.name) if keep else None) as cluster:
        for name in dict.fromkeys([image, *(p.image for p in probes)]):
            cluster.load_image(name)
        replicas = deploy(cluster, root, spec, image)
        results = [run_probe(cluster, spec, probe, replicas) for probe in probes]
    report = CheckReport(
        subject=f"{config.project.name} readiness",
        status="pass" if all(r.status == "pass" for r in results) else "fail",
        started_at=started,
        duration_s=round(time.monotonic() - clock, 3),
        results=results,
    )
    folder = root / READINESS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{new_run_id(started)}.json").write_text(
        report.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    return report


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "app"


def build_image(root: Path, project: str, spec: ReadinessSpec) -> str:
    """Build the app's image. Its tag is its content, so a rebuild is always picked up."""
    log.info("building the app image")
    built = docker(
        ["build", "--quiet", "-f", str(root / spec.image.dockerfile)]
        + [str(root / spec.image.context)],
        timeout=900,
    )
    image_id = built.stdout.decode().strip()
    tag = f"factory-app-{slug(project)}:{image_id.removeprefix('sha256:')[:12]}"
    docker(["tag", image_id, tag])
    return tag


def deploy(cluster: K3sCluster, root: Path, spec: ReadinessSpec, image: str) -> int:
    """Apply the app's manifests with the built image, and return its replica count."""
    folder = root / spec.manifests
    files = sorted(p for p in folder.glob("*") if p.suffix in (".yaml", ".yml", ".json"))
    if not files:
        raise ConfigError(f"no Kubernetes manifests in {folder}")
    objects = []
    for file in files:
        text = cluster.must(
            ["create", "--dry-run=client", "--validate=false", "-o", "json", "-f", "-"],
            stdin=file.read_text(encoding="utf-8"),
        )
        objects += read_objects(text)
    app = next(
        (o for o in objects if o["kind"] == "Deployment" and o["metadata"]["name"] == spec.app),
        None,
    )
    if app is None:
        raise ConfigError(f"no Deployment named {spec.app!r} in {folder}")
    app["spec"]["template"]["spec"]["containers"][0]["image"] = image
    for obj in objects:
        obj["metadata"].pop("namespace", None)

    cluster.must(["delete", "namespace", NAMESPACE, "--ignore-not-found"], timeout=120)
    cluster.apply(
        {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": NAMESPACE}},
        inside_only(),
        probe_files(root / spec.files if spec.files else None),
    )
    body = {"apiVersion": "v1", "kind": "List", "items": objects}
    cluster.must(["-n", NAMESPACE, "apply", "-f", "-"], stdin=json.dumps(body))
    problem = settle(cluster, spec.app)
    if problem:
        raise ClusterError(f"the app did not start: {problem}")
    return app["spec"].get("replicas", 1)


def read_objects(text: str) -> list[dict]:
    """kubectl prints several objects one after another, or wraps them in a List."""
    decoder, objects, at = json.JSONDecoder(), [], 0
    while text[at:].strip():
        at += len(text[at:]) - len(text[at:].lstrip())
        obj, at = decoder.raw_decode(text, at)
        objects += obj["items"] if obj["kind"] == "List" else [obj]
    return objects


def inside_only() -> dict:
    """Load and attack tools can reach pods in this cluster and nothing else, ever."""
    return {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {"name": "inside-only", "namespace": NAMESPACE},
        "spec": {
            "podSelector": {},
            "policyTypes": ["Egress"],
            "egress": [{"to": [{"namespaceSelector": {}}]}],
        },
    }


def probe_files(folder: Path | None) -> dict:
    data = {}
    if folder:
        paths = [p for p in sorted(folder.iterdir()) if p.is_file()]
        data = {p.name: p.read_text(encoding="utf-8") for p in paths}
        if sum(len(v.encode()) for v in data.values()) > MAX_FILES_BYTES:
            raise ConfigError(f"{folder} is too big for probe files; put them in the image")
    return {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": FILES, "namespace": NAMESPACE},
        "data": data,
    }


def settle(cluster: K3sCluster, app: str) -> str | None:
    """Wait until every replica is ready. Returns what is wrong if that never happens."""
    wait = ["rollout", "status", f"deployment/{app}", f"--timeout={ROLLOUT_S}s"]
    code, output = cluster.kubectl(["-n", NAMESPACE, *wait], timeout=ROLLOUT_S + 30)
    if code == 0:
        time.sleep(2)  # the service's address list follows a moment later
        return None
    pods = cluster.kubectl(["-n", NAMESPACE, "get", "pods", "-o", "wide"])[1]
    logs = cluster.kubectl(["-n", NAMESPACE, "logs", f"deployment/{app}", "--tail=10"])[1]
    return f"{output.strip()}\n{pods}\n{logs}"


def scale_to(cluster: K3sCluster, app: str, replicas: int) -> str | None:
    target = [f"deployment/{app}", f"--replicas={replicas}"]
    cluster.must(["-n", NAMESPACE, "scale", *target])
    return settle(cluster, app)


def run_probe(
    cluster: K3sCluster, spec: ReadinessSpec, probe: ProbeSpec, replicas: int
) -> CheckResult:
    log.info("probe: %s", probe.name)
    start = time.monotonic()
    try:
        problem = scale_to(cluster, spec.app, replicas)  # every probe starts the same way
        if problem:
            raise ClusterError(f"the app was not healthy before the probe: {problem}")
        if probe.kind == "scale":
            outcome = run_scale(cluster, spec, probe)
        else:
            outcome = run_pod(cluster, spec, probe, probe.name)
            if outcome.status == "pass" and probe.faults:
                problem = settle(cluster, spec.app)
                if problem:
                    outcome.status = "fail"
                    outcome.problem = f"the app did not recover: {problem}"
    except ClusterError as exc:
        outcome = Outcome("error", None, "", {}, str(exc))
    summary = [] if outcome.status == "pass" else summarize("generic", outcome.output)
    if outcome.problem:
        summary = [*outcome.problem.splitlines(), *summary]
    return CheckResult(
        name=probe.name,
        kind=probe.kind,
        command=[probe.image, *probe.command, *probe.args],
        status=outcome.status,
        exit_code=outcome.exit_code,
        duration_s=round(time.monotonic() - start, 3),
        summary=summary,
        output=outcome.output[-OUTPUT_LIMIT:],
        metrics=outcome.metrics,
        criteria=probe.criteria,
    )


def run_scale(cluster: K3sCluster, spec: ReadinessSpec, probe: ProbeSpec) -> Outcome:
    """The same probe at each size: does the metric grow as the app does?"""
    measured: dict[int, float] = {}
    output = ""
    for size in probe.replicas:
        problem = scale_to(cluster, spec.app, size)
        if problem:
            return Outcome("fail", None, output, {}, f"could not run {size} replicas: {problem}")
        one = run_pod(cluster, spec, probe, f"{probe.name}-{size}")
        output += f"--- {size} replicas ---\n{one.output}\n"
        if one.status != "pass":
            one.output = output
            one.problem = one.problem or f"the probe failed at {size} replicas"
            return one
        if probe.metric not in one.metrics:
            return Outcome("error", 0, output, {}, f"the probe did not report {probe.metric!r}")
        measured[size] = one.metrics[probe.metric]
    metrics, problem = judge_scale(probe.metric, measured, probe.min_efficiency)
    return Outcome("fail" if problem else "pass", 0, output, metrics, problem)


def judge_scale(
    metric: str, measured: dict[int, float], min_efficiency: float
) -> tuple[dict[str, float], str | None]:
    """Compare growth with perfect growth from the smallest size (1.0 is perfect)."""
    base = min(measured)
    metrics = {f"{metric}_at_{size}": value for size, value in measured.items()}
    problem = None
    for size, value in sorted(measured.items()):
        if size == base:
            continue
        perfect = measured[base] * size / base
        efficiency = value / perfect if perfect > 0 else 0.0
        metrics[f"efficiency_at_{size}"] = round(efficiency, 3)
        if efficiency < min_efficiency and problem is None:
            problem = (
                f"{metric} at {size} replicas is {value:g}: {efficiency:.0%} of perfect growth "
                f"from {base} (needs {min_efficiency:.0%})"
            )
    return metrics, problem


def pod(spec: ReadinessSpec, probe: ProbeSpec, name: str) -> dict:
    env = {"TARGET_URL": spec.url, **probe.env}
    container = {
        "name": "probe",
        "image": probe.image,
        "imagePullPolicy": "Never",  # copied in already; the cluster fetches nothing
        "args": probe.args,
        "env": [{"name": k, "value": v} for k, v in env.items()],
        "securityContext": {
            "allowPrivilegeEscalation": False,
            "capabilities": {"drop": ["ALL"]},
        },
        "volumeMounts": [{"name": "files", "mountPath": "/probes", "readOnly": True}],
    }
    if probe.command:
        container["command"] = probe.command
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": name, "namespace": NAMESPACE, "labels": {PROBE_LABEL: probe.name}},
        "spec": {
            "restartPolicy": "Never",
            "automountServiceAccountToken": False,
            "containers": [container],
            "volumes": [{"name": "files", "configMap": {"name": FILES}}],
        },
    }


def run_pod(cluster: K3sCluster, spec: ReadinessSpec, probe: ProbeSpec, name: str) -> Outcome:
    """Run the probe to its end, causing its faults on time."""
    here = ["-n", NAMESPACE]
    cluster.must([*here, "delete", "pod", name, "--ignore-not-found"])
    cluster.apply(pod(spec, probe, name))
    faults = sorted(probe.faults, key=lambda f: f.at_s)
    notes: list[str] = []
    began, created = None, time.monotonic()

    def finish(status: str, code: int | None, problem: str | None = None) -> Outcome:
        logs = cluster.kubectl([*here, "logs", name, "--tail=-1"])[1]
        cluster.kubectl([*here, "delete", "pod", name, "--wait=false", "--grace-period=0"])
        output = "\n".join([*notes, logs.strip()])
        return Outcome(status, code, output, read_metrics(logs), problem)

    while True:
        state = pod_state(cluster.must([*here, "get", "pod", name, "-o", "json"]))
        now = time.monotonic()
        if "terminated" in state:
            code = state["terminated"]["exitCode"]
            if faults:
                return finish("error", code, f"the probe ended before {len(faults)} fault(s) ran")
            return finish("pass" if code == 0 else "fail", code)
        if "running" in state:
            began = began or now
            if now - began > probe.timeout_s:
                return finish("timeout", None, f"timed out after {probe.timeout_s}s")
            while faults and now - began >= faults[0].at_s:
                fault = faults.pop(0)
                code, output = cluster.kubectl([*here, *fault.kubectl])
                command = f"kubectl {' '.join(fault.kubectl)}"
                notes.append(f"[{now - began:.0f}s] {command}: {output.strip()}")
                if code != 0:
                    return finish("error", None, f"a fault could not be caused: {command}")
        elif now - created > ROLLOUT_S:
            return finish("error", None, f"the probe did not start: {json.dumps(state)}")
        time.sleep(0.5)


def pod_state(text: str) -> dict:
    statuses = json.loads(text).get("status", {}).get("containerStatuses") or [{}]
    return statuses[0].get("state") or {}


def read_metrics(output: str) -> dict[str, float]:
    """Every `factory-metrics {...}` line; anything that is not a plain number is skipped."""
    metrics: dict[str, float] = {}
    for text in METRICS.findall(output):
        try:
            found = json.loads(text)
        except json.JSONDecodeError:
            continue
        for key, value in found.items():
            if isinstance(value, int | float) and not isinstance(value, bool):
                if math.isfinite(value):
                    metrics[key] = float(value)
    return metrics
