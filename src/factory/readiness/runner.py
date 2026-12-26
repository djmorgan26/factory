"""Build the app, deploy it to a local cluster, run every probe, and report.

A probe's exit code is the verdict, like any other check. This code adds only what a
single container cannot do: cause faults on time, compare sizes for a scale probe, and
break the app on purpose to check that each probe notices.
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from factory.checks.runner import OUTPUT_LIMIT
from factory.checks.summarize import summarize
from factory.config import ConfigError, ProbeSpec, ProjectConfig, ReadinessSpec
from factory.contracts import CheckReport, CheckResult
from factory.evidence.recorder import new_run_id
from factory.readiness import report as reports
from factory.readiness.cluster import ClusterError, K3sCluster, docker, open_cluster

log = logging.getLogger(__name__)

NAMESPACE = "factory-readiness"
PROBE_LABEL = "factory-probe"
FILES = "probe-files"
OUR_FILES = "factory-files"
OUR_FILES_DIR = Path(__file__).with_name("files")
SABOTEUR = "factory-saboteur"
READINESS_DIR = Path(".factory") / "readiness"
MAX_FILES_BYTES = 900_000  # a ConfigMap holds at most 1 MiB
POD_START_S = 120
SETTLE_S = 2  # a service's address list follows a rollout a moment later
IMAGE_LINE = re.compile(r"""^[\s-]*"?image"?:\s*["']?([^\s"'#,}]+)""", re.MULTILINE)
METRICS = re.compile(r"factory-metrics (\{.*?\})")
# How to break the app for each kind of probe, and how a person would describe it.
SABOTAGE = {
    "property": "errors",
    "load": "slow",
    "scale": "bottleneck",
    "chaos": "drops",
    "security": "unprotected",
    "generic": "errors",
}
SABOTAGE_WORDS = {
    "errors": "a third of requests answered with an error",
    "slow": "every answer 5 seconds late",
    "bottleneck": "requests let through one at a time",
    "drops": "a quarter of connections cut off",
    "unprotected": "protective headers removed and an old server version shown",
}


@dataclass
class Outcome:
    status: str  # pass, fail, timeout or error
    exit_code: int | None
    output: str
    metrics: dict[str, float]
    problem: str | None = None  # set when the output alone does not explain the status


def run_readiness(
    root: Path,
    config: ProjectConfig,
    only: Sequence[str] | None = None,
    keep: bool = False,
    sabotage: bool = False,
) -> tuple[CheckReport, Path]:
    """Run the probes. Returns the report and the folder that holds it.

    With `sabotage`, each probe faces a broken app and passes only by noticing.
    """
    spec = config.readiness
    if spec is None:
        raise ConfigError("factory.toml has no [readiness] section; `factory init` shows one")
    unknown = set(only or ()) - {p.name for p in spec.probes}
    if unknown:
        raise ConfigError(f"unknown probe: {', '.join(sorted(unknown))}")
    if sabotage and not spec.is_service:
        raise ConfigError("--sabotage stands in front of a service, and this project has none")
    probes = [p for p in spec.probes if not only or p.name in only]
    started, clock = datetime.now(UTC), time.monotonic()
    image = spec.image or build_image(root, config.project.name, spec)
    try:
        with open_cluster(spec, keep_as=slug(config.project.name) if keep else None) as cluster:
            extra = [spec.sabotage_image] if sabotage else []
            for name in dict.fromkeys([*(p.image or image for p in probes), *extra]):
                cluster.load_image(name)
            run = Run(cluster, spec, image, sabotage)
            run.deploy(root)
            results = [run.probe(probe) for probe in probes]
    finally:
        if spec.image is None:  # the build cache keeps the next build quick
            docker(["rmi", image], check=False)
    report = CheckReport(
        subject=f"{config.project.name} {'sabotage' if sabotage else 'readiness'}",
        status="pass" if all(r.status == "pass" for r in results) else "fail",
        started_at=started,
        duration_s=round(time.monotonic() - clock, 3),
        results=results,
    )
    folder = root / READINESS_DIR / new_run_id(started)
    reports.save(report, folder)
    return report, folder


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "app"


def build_image(root: Path, project: str, spec: ReadinessSpec) -> str:
    """Build the app's image. Its tag is its content, so a rebuild is always picked up."""
    log.info("building the app image")
    built = docker(
        ["build", "--quiet", "-f", str(root / spec.dockerfile)] + [str(root / spec.context)],
        timeout=900,
    )
    image_id = built.stdout.decode().strip()
    tag = f"factory-app-{slug(project)}:{image_id.removeprefix('sha256:')[:12]}"
    docker(["tag", image_id, tag])
    return tag


class Run:
    """One app on one cluster, and the probes that face it."""

    def __init__(
        self, cluster: K3sCluster, spec: ReadinessSpec, image: str, sabotage: bool = False
    ) -> None:
        self.cluster, self.spec, self.image, self.sabotage = cluster, spec, image, sabotage
        self.replicas = 0

    def kubectl(self, *args: str, **options) -> tuple[int, str]:
        return self.cluster.kubectl(["-n", NAMESPACE, *args], **options)

    def must(self, *args: str, **options) -> str:
        return self.cluster.must(["-n", NAMESPACE, *args], **options)

    def deploy(self, root: Path) -> None:
        spec = self.spec
        self.cluster.must(["delete", "namespace", NAMESPACE, "--ignore-not-found"], timeout=120)
        self.cluster.apply(
            {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": NAMESPACE}},
            inside_only(),
            probe_files(root / spec.files if spec.files else None),
            probe_files(OUR_FILES_DIR, OUR_FILES),
        )
        if not spec.is_service:
            return
        objects = self.manifests(root / spec.manifests) if spec.manifests else service(spec)
        found = [o for o in objects if o["kind"] == "Deployment"]
        app = next((o for o in found if o["metadata"]["name"] == spec.app), None)
        if app is None:
            raise ConfigError(f"no Deployment named {spec.app!r} in {spec.manifests}")
        placeholder = app["spec"]["template"]["spec"]["containers"][0]["image"]
        self.replicas = app["spec"].get("replicas", 1)
        for obj in objects:
            obj["metadata"].pop("namespace", None)
        for container in containers(objects):
            if container["image"] == placeholder:  # workers and jobs often share the app's image
                container["image"] = self.image
            self.cluster.load_image(container["image"])
            container["imagePullPolicy"] = "Never"
        body = {"apiVersion": "v1", "kind": "List", "items": objects}
        self.must("apply", "-f", "-", stdin=json.dumps(body))
        others = [o for o in objects if o["kind"] in ("Deployment", "StatefulSet") and o is not app]
        for name in [f"{o['kind'].lower()}/{o['metadata']['name']}" for o in others]:
            self.wait_for(name)
        self.wait_for(f"deployment/{spec.app}")
        time.sleep(SETTLE_S)

    def manifests(self, folder: Path) -> list[dict]:
        files = manifest_files(folder)
        convert = ["create", "--dry-run=client", "--validate=false", "-o", "json", "-f", "-"]
        found = [self.cluster.must(convert, stdin=f.read_text(encoding="utf-8")) for f in files]
        return [obj for text in found for obj in read_objects(text)]

    def settle(self) -> str | None:
        """Wait until every replica is ready. Returns what is wrong if that never happens."""
        problem = self.rollout(f"deployment/{self.spec.app}")
        if problem is None:
            time.sleep(SETTLE_S)
        return problem

    def wait_for(self, workload: str) -> None:
        problem = self.rollout(workload)
        if problem:
            raise ClusterError(f"{workload} did not start: {problem}")

    def rollout(self, workload: str) -> str | None:
        limit = self.spec.app_start_timeout_s
        wait = ["rollout", "status", workload, f"--timeout={limit}s"]
        code, output = self.kubectl(*wait, timeout=limit + 30)
        if code == 0:
            return None
        pods = self.kubectl("get", "pods")[1]
        logs = self.kubectl("logs", workload, "--tail=10")[1]
        return f"{output.strip()}\n{pods}\n{logs}"

    def scale_to(self, replicas: int) -> str | None:
        self.must("scale", f"deployment/{self.spec.app}", f"--replicas={replicas}")
        return self.settle()

    def probe(self, probe: ProbeSpec) -> CheckResult:
        log.info("probe: %s", probe.name)
        start = time.monotonic()
        fault = (probe.sabotage or SABOTAGE[probe.kind]) if self.sabotage else None
        try:
            if self.spec.is_service:  # every probe starts the same way
                problem = self.scale_to(self.replicas)
                if problem:
                    raise ClusterError(f"the app was not healthy before the probe: {problem}")
            if fault:
                self.break_app(fault)
            outcome = self.scale(probe) if probe.kind == "scale" else self.run(probe, probe.name)
            if outcome.status == "pass" and probe.faults:
                problem = self.settle()
                if problem:
                    outcome.status = "fail"
                    outcome.problem = f"the app did not recover: {problem}"
        except ClusterError as exc:
            outcome = Outcome("error", None, "", {}, str(exc))
        if fault:
            outcome = judge_sabotage(outcome, fault)
        summary = [] if outcome.status == "pass" else summarize("generic", outcome.output)
        if outcome.problem:
            summary = [*outcome.problem.splitlines(), *summary]
        return CheckResult(
            name=probe.name,
            kind=probe.kind,
            command=[probe.image or self.image, *probe.command, *probe.args],
            status=outcome.status,
            exit_code=outcome.exit_code,
            duration_s=round(time.monotonic() - start, 3),
            summary=summary,
            output=outcome.output[-OUTPUT_LIMIT:],
            metrics=outcome.metrics,
            proves=[] if fault else probe.proves,  # noticing a fault proves nothing else
        )

    def break_app(self, fault: str) -> None:
        """Put a misbehaving go-between behind the app's address. The app is untouched."""
        url = urlsplit(self.spec.target_url)
        name, port = url.hostname.split(".")[0], url.port or 80
        behind = f"{name}-behind-saboteur"
        # Already sabotaged by an earlier probe: the app's own address is the copy.
        code, text = self.kubectl("get", "service", behind, "-o", "json")
        real = json.loads(text if code == 0 else self.must("get", "service", name, "-o", "json"))
        ports = [p for p in real["spec"]["ports"] if p["port"] == port]
        if not ports or not real["spec"].get("selector"):
            raise ClusterError(f"service {name} has no port {port} to stand in front of")
        kept = {k: ports[0][k] for k in ("port", "targetPort") if k in ports[0]}
        self.must("delete", "pod", SABOTEUR, "--ignore-not-found", "--grace-period=0", "--force")
        self.cluster.apply(
            _service(behind, real["spec"]["selector"], [kept]),
            _pod(
                SABOTEUR,
                {"app": SABOTEUR},
                {
                    "image": self.spec.sabotage_image,
                    "command": ["python", "/factory/saboteur.py", str(port), behind, fault],
                    "readinessProbe": {"tcpSocket": {"port": port}, "periodSeconds": 1},
                },
            ),
        )
        self.must("wait", "--for=condition=Ready", f"pod/{SABOTEUR}", "--timeout=60s", timeout=90)
        aim = {"spec": {"selector": None}}
        self.must("patch", "service", name, "--type=merge", "-p", json.dumps(aim))
        aim = {"spec": {"selector": {"app": SABOTEUR}, "ports": [{"port": port}]}}
        self.must("patch", "service", name, "--type=merge", "-p", json.dumps(aim))
        time.sleep(SETTLE_S)

    def scale(self, probe: ProbeSpec) -> Outcome:
        """The same probe at each size: does the metric grow as the app does?"""
        measured: dict[int, float] = {}
        output = ""
        for size in probe.replicas:
            problem = self.scale_to(size)
            if problem:
                return Outcome("fail", None, output, {}, f"{size} replicas did not run: {problem}")
            one = self.run(probe, f"{probe.name}-{size}")
            output += f"--- {size} replicas ---\n{one.output}\n"
            if one.status != "pass":
                one.output = output
                one.problem = one.problem or f"the probe failed at {size} replicas"
                return one
            if probe.metric not in one.metrics:
                problem = f"the probe did not report {probe.metric!r}"
                return Outcome("error", 0, output, {}, problem)
            measured[size] = one.metrics[probe.metric]
        metrics, problem = judge_scale(probe.metric, measured, probe.min_efficiency)
        return Outcome("fail" if problem else "pass", 0, output, metrics, problem)

    def run(self, probe: ProbeSpec, name: str) -> Outcome:
        """Run the probe to its end, causing its faults on time."""
        self.must("delete", "pod", name, "--ignore-not-found")
        self.cluster.apply(probe_pod(self.spec, probe, name, self.image))
        faults = sorted(probe.faults, key=lambda f: f.at_s)
        notes: list[str] = []
        began, created = None, time.monotonic()

        def finish(status: str, code: int | None, problem: str | None = None) -> Outcome:
            logs = self.kubectl("logs", name, "--tail=-1")[1]
            self.kubectl("delete", "pod", name, "--wait=false", "--grace-period=0")
            output = "\n".join([*notes, logs.strip()])
            return Outcome(status, code, output, read_metrics(logs), problem)

        while True:
            state = pod_state(self.must("get", "pod", name, "-o", "json"))
            now = time.monotonic()
            if "terminated" in state:
                code = state["terminated"]["exitCode"]
                if faults:
                    problem = f"the probe ended before {len(faults)} fault(s) ran"
                    return finish("error", code, problem)
                return finish("pass" if code == 0 else "fail", code)
            if "running" in state:
                began = began or now
                if now - began > probe.timeout_s:
                    return finish("timeout", None, f"timed out after {probe.timeout_s}s")
                while faults and now - began >= faults[0].at_s:
                    command = [a.replace("{app}", self.spec.app) for a in faults.pop(0).kubectl]
                    code, output = self.kubectl(*command)
                    words = f"kubectl {' '.join(command)}"
                    notes.append(f"[{now - began:.0f}s] {words}: {output.strip()}")
                    if code != 0:
                        return finish("error", None, f"a fault could not be caused: {words}")
            elif now - created > POD_START_S:
                return finish("error", None, f"the probe did not start: {json.dumps(state)}")
            time.sleep(0.5)


def judge_sabotage(outcome: Outcome, fault: str) -> Outcome:
    """A probe that passes a broken app is the one that fails here."""
    words = SABOTAGE_WORDS[fault]
    if outcome.status == "pass":
        outcome.status = "fail"
        outcome.problem = f"did not notice a broken app ({words}): its limits prove nothing"
    elif outcome.status in ("fail", "timeout"):
        outcome.status, outcome.problem = "pass", f"noticed: {words}"
    return outcome


def service(spec: ReadinessSpec) -> list[dict]:
    """A Deployment and Service for an app that brings only an image and a port."""
    ready = {"httpGet": {"path": spec.health, "port": spec.port}} if spec.health else None
    labels = {"app": spec.app}
    container = {
        "name": spec.app,
        "image": "set-when-deployed",
        "ports": [{"containerPort": spec.port}],
        "env": _env(spec.env),
        "readinessProbe": {**(ready or {"tcpSocket": {"port": spec.port}}), "periodSeconds": 1},
        # A small, fixed share of the machine, so growth has to come from replicas.
        "resources": {
            "limits": {"cpu": spec.cpu, "memory": spec.memory},
            "requests": {"cpu": "50m", "memory": "32Mi"},
        },
    }
    deployment = {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": spec.app},
        "spec": {
            "replicas": spec.start_replicas,
            "selector": {"matchLabels": labels},
            "template": {
                "metadata": {"labels": labels},
                "spec": {"automountServiceAccountToken": False, "containers": [container]},
            },
        },
    }
    return [deployment, _service(spec.app, labels, [{"port": spec.port}])]


def _env(values: dict[str, str]) -> list[dict]:
    return [{"name": k, "value": v} for k, v in values.items()]


def _service(name: str, selector: dict, ports: list[dict]) -> dict:
    return {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {"name": name, "namespace": NAMESPACE},
        "spec": {"selector": selector, "ports": ports},
    }


def _pod(name: str, labels: dict, container: dict) -> dict:
    """One container that runs once, with no privileges and no cluster account."""
    folders = {FILES: "/probes", OUR_FILES: "/factory"}
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": name, "namespace": NAMESPACE, "labels": labels},
        "spec": {
            "restartPolicy": "Never",
            "automountServiceAccountToken": False,
            "containers": [
                {
                    "name": "main",
                    "imagePullPolicy": "Never",  # copied in already; nothing is fetched
                    "securityContext": {
                        "allowPrivilegeEscalation": False,
                        "capabilities": {"drop": ["ALL"]},
                    },
                    "volumeMounts": [
                        {"name": k, "mountPath": v, "readOnly": True} for k, v in folders.items()
                    ],
                    **container,
                }
            ],
            "volumes": [{"name": k, "configMap": {"name": k}} for k in folders],
        },
    }


def probe_pod(spec: ReadinessSpec, probe: ProbeSpec, name: str, app_image: str) -> dict:
    target = {"TARGET_URL": spec.target_url} if spec.target_url else {}
    container = {
        "image": probe.image or app_image,
        "args": probe.args,
        "env": _env({**target, **probe.env}),
    }
    if probe.command:
        container["command"] = probe.command
    return _pod(name, {PROBE_LABEL: probe.name}, container)


def read_objects(text: str) -> list[dict]:
    """kubectl prints several objects one after another, or wraps them in a List."""
    decoder, objects, at = json.JSONDecoder(), [], 0
    while text[at:].strip():
        at += len(text[at:]) - len(text[at:].lstrip())
        obj, at = decoder.raw_decode(text, at)
        objects += obj["items"] if obj["kind"] == "List" else [obj]
    return objects


def containers(value: object) -> Iterator[dict]:
    """Every container in any kind of workload, however deep its pod template sits."""
    if isinstance(value, dict):
        for key, inner in value.items():
            if key in ("containers", "initContainers"):
                yield from inner or []
            else:
                yield from containers(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from containers(inner)


def images(root: Path, config: ProjectConfig) -> dict[str, str]:
    """Every image a run needs and what for, so a security team can approve them first."""
    spec = config.readiness
    if spec is None:
        raise ConfigError("factory.toml has no [readiness] section; `factory init` shows one")
    found = {spec.cluster_image: "the cluster"}
    found |= dict.fromkeys(spec.system_images, "the cluster")
    if spec.image:
        found[spec.image] = "the app"
    for path in manifest_files(root / spec.manifests) if spec.manifests else []:
        for name in IMAGE_LINE.findall(path.read_text(encoding="utf-8")):
            found.setdefault(name, f"{path.name} (the app's own is replaced by your build)")
    for probe in spec.probes:
        if probe.image:
            found.setdefault(probe.image, f"probe {probe.name}")
    found.setdefault(spec.sabotage_image, "--sabotage")
    return found


def manifest_files(folder: Path) -> list[Path]:
    files = sorted(p for p in folder.glob("*") if p.suffix in (".yaml", ".yml", ".json"))
    if not files:
        raise ConfigError(f"no Kubernetes manifests in {folder}")
    return files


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


def probe_files(folder: Path | None, name: str = FILES) -> dict:
    data = {}
    if folder:
        paths = [p for p in sorted(folder.iterdir()) if p.is_file() and not p.name.startswith(".")]
        data = {p.name: p.read_text(encoding="utf-8") for p in paths}
        if sum(len(v.encode()) for v in data.values()) > MAX_FILES_BYTES:
            raise ConfigError(f"{folder} is too big for probe files; put them in the image")
    return {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": name, "namespace": NAMESPACE},
        "data": data,
    }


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
