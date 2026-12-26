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
import shutil
import tempfile
import time
from base64 import b64decode, b64encode
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from factory.checks.runner import OUTPUT_LIMIT
from factory.checks.summarize import summarize
from factory.config import (
    ClimbSpec,
    ConfigError,
    FaultSpec,
    ProbeSpec,
    ProjectConfig,
    ReadinessSpec,
    SandboxSpec,
)
from factory.contracts import CheckReport, CheckResult
from factory.evidence.recorder import new_run_id
from factory.readiness import evidence, image_scan
from factory.readiness import report as reports
from factory.readiness.cluster import Cluster, ClusterError, docker, fetch, open_cluster
from factory.readiness.compare import compare, load_baseline
from factory.readiness.existing import GUARD, use_existing
from factory.readiness.growth import Reading, judge_growth
from factory.sandbox.docker import ca_bundle
from factory.secrets import open_store, redaction

log = logging.getLogger(__name__)

PROBE_LABEL = "factory-probe"
FILES = "probe-files"
OUR_FILES = "factory-files"
OUR_FILES_DIR = Path(__file__).with_name("files")
SABOTEUR = "factory-saboteur"
READINESS_DIR = Path(".factory") / "readiness"
MAX_FILES_BYTES = 900_000  # a ConfigMap holds at most 1 MiB
POD_START_S = 120
GUARD_S = 60  # how long the safety check may take once it runs
READ_EVERY_S = 5  # Kubernetes itself measures every 10 to 15 seconds
MOST_FINDINGS = 25
SETTLE_S = 2  # a service's address list follows a rollout a moment later
IMAGE_LINE = re.compile(r"""^[\s-]*"?image"?:\s*["']?([^\s"'#,}]+)""", re.MULTILINE)
NEVER_STARTS = re.compile(r"ErrImageNeverPull|InvalidImageName")
FILE_MARK = "factory-file "
FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}")
BROWSER_DIR = Path(__file__).with_name("browser")
METRICS = re.compile(r"factory-metrics (\{.*?\})")
# How to break the app for each kind of probe, and how a person would describe it.
SABOTAGE = {
    "property": "errors",
    "load": "slow",
    "scale": "bottleneck",
    "chaos": "drops",
    "security": "unprotected",
    "image": "planted-key",
    "generic": "errors",
}
APP_SECRETS, SIGN_IN = "app-secrets", "factory-sign-in"
DEPENDENCY_SABOTEUR = "factory-dependency"
SABOTAGE_WORDS = {
    "errors": "a third of requests answered with an error",
    "slow": "every answer 5 seconds late",
    "bottleneck": "requests let through one at a time",
    "drops": "a quarter of connections cut off",
    "unprotected": "protective headers removed and an old server version shown",
    "planted-key": "a private key left inside the image",
    "inaccessible": "a button and a picture without words added to every page",
    "hollow": "pages load, but everything they send or ask for fails",
    "shared": "one caller's answer given to everyone else",
}


@dataclass
class Outcome:
    status: str  # pass, fail, timeout or error
    exit_code: int | None
    output: str
    metrics: dict[str, float]
    problem: str | None = None  # set when the output alone does not explain the status
    notes: list[str] = field(default_factory=list)  # worth reading even when it passes
    files: dict[str, bytes] = field(default_factory=dict)  # saved beside the report, by name


def run_readiness(
    root: Path,
    config: ProjectConfig,
    only: Sequence[str] | None = None,
    keep: bool = False,
    sabotage: bool = False,
    against: str | None = None,
) -> tuple[CheckReport, Path]:
    """Run the probes. Returns the report and the folder that holds it.

    With `sabotage`, each probe faces a broken app and passes only by noticing. With
    `against` (an earlier report, or "last"), numbers that got too much worse fail.
    """
    spec = config.readiness
    if spec is None:
        raise ConfigError("factory.toml has no [readiness] section; `factory init` shows one")
    unknown = set(only or ()) - {p.name for p in spec.probes}
    if unknown:
        raise ConfigError(f"unknown probe: {', '.join(sorted(unknown))}")
    if sabotage and against:
        raise ConfigError("a sabotaged app has nothing to compare: use --sabotage or --against")
    before = load_baseline(against, root / READINESS_DIR) if against else {}
    probes = [p for p in spec.probes if not only or p.name in only]
    if sabotage and not spec.is_service:
        probes = [p for p in probes if p.kind == "image"]
        if not probes:
            raise ConfigError("--sabotage stands in front of a service, and this project has none")
    secrets = read_secrets(root, config)  # a missing one should fail before anything is built
    started, clock = datetime.now(UTC), time.monotonic()
    folder = root / READINESS_DIR / new_run_id(started)
    image = spec.image or build_image(root, config.project.name, spec)
    outcomes: dict[str, tuple[CheckResult, dict[str, bytes]]] = {}
    try:
        for probe in [p for p in probes if p.kind == "image"]:
            outcomes[probe.name] = scan_image(spec, probe, image, sabotage)
        in_cluster = [p for p in probes if p.kind != "image"]
        if in_cluster:
            built = with_browsers(root, spec, in_cluster)
            in_cluster = [built.get(p.name, p) for p in in_cluster]
            outcomes |= run_in_cluster(root, config, in_cluster, image, keep, sabotage, secrets)
        app = evidence.image_descriptor(image)
        used = [p.image for p in probes if p.image]
        used += [spec.cluster_image] if in_cluster and not spec.existing else []
        tools = [evidence.image_descriptor(name) for name in dict.fromkeys(used)]
    finally:
        if spec.image is None:  # the build cache keeps the next build quick
            docker(["rmi", image], check=False)
    results = []
    for probe in probes:
        result, files = outcomes[probe.name]
        result.files = reports.save_files(folder, probe.name, files)
        results.append(compare(result, probe, before.get(probe.name)))
    report = CheckReport(
        subject=f"{config.project.name} {'sabotage' if sabotage else 'readiness'}",
        status="pass" if all(r.status == "pass" for r in results) else "fail",
        started_at=started,
        duration_s=round(time.monotonic() - clock, 3),
        results=results,
        requirements=[] if sabotage else evidence.requirement_results(config, results),
    )
    reports.save(report, folder)
    if not sabotage:  # a broken app proves nothing about the real one
        evidence.write(root, config, report, folder, app, tools)
    return report, folder


def run_in_cluster(
    root: Path,
    config: ProjectConfig,
    probes: Sequence[ProbeSpec],
    image: str,
    keep: bool,
    sabotage: bool,
    secrets: Sequence[dict],
) -> dict[str, tuple[CheckResult, dict[str, bytes]]]:
    spec = config.readiness
    if spec.existing:
        if keep:
            raise ConfigError("--keep is for the local cluster; a shared one is always cleaned up")
        opened = use_existing(spec)
    else:
        opened = open_cluster(spec, keep_as=slug(config.project.name) if keep else None)
    with opened as cluster:
        extra = [spec.sabotage_image] if sabotage or any(p.dependency for p in probes) else []
        if cluster.shared:
            extra.append(spec.sabotage_image)
            for probe in probes:
                for fault in (f for f in probe.faults if f.kubectl):
                    cluster.check_fault(kubectl_of(fault, probe, spec))
        names = dict.fromkeys([*(p.image or image for p in probes), *extra])
        there = {name: cluster.load_image(name) for name in names}
        run = Run(cluster, spec, image, sabotage, secrets, there)
        run.deploy(root)
        return {p.name: run.probe(p) for p in probes}


def scan_image(
    spec: ReadinessSpec, probe: ProbeSpec, image: str, sabotage: bool
) -> tuple[CheckResult, dict[str, bytes]]:
    log.info("probe: %s", probe.name)
    start = time.monotonic()
    try:
        for name in (probe.image, image):
            fetch(name, spec.mirrors)
        verdict, parts = image_scan.scan(probe, image, planted=sabotage)
        outcome = Outcome(
            "fail" if verdict.problems else "pass",
            None,
            "\n".join([*verdict.problems, *verdict.notes]),
            verdict.metrics,
            notes=verdict.notes,
            files={image_scan.PARTS_FILE: parts},
        )
        if verdict.problems:
            shown = verdict.problems[:MOST_FINDINGS]
            more = len(verdict.problems) - len(shown)
            outcome.problem = "\n".join([*shown, *([f"and {more} more"] if more else [])])
    except ClusterError as exc:
        outcome = Outcome("error", None, "", {}, str(exc))
    fault = (probe.sabotage or SABOTAGE["image"]) if sabotage else None
    return result_of(probe, image, outcome, start, fault)


def result_of(
    probe: ProbeSpec, image: str, outcome: Outcome, start: float, fault: str | None
) -> tuple[CheckResult, dict[str, bytes]]:
    if fault:
        outcome = judge_sabotage(outcome, fault)
    explained = outcome.status == "pass" or probe.kind == "image"
    summary = [] if explained else summarize("generic", outcome.output)
    if outcome.problem:
        summary = [*outcome.problem.splitlines(), *summary]
    result = CheckResult(
        name=probe.name,
        kind=probe.kind,
        command=[probe.image or image, *probe.command, *probe.args],
        status=outcome.status,
        exit_code=outcome.exit_code,
        duration_s=round(time.monotonic() - start, 3),
        summary=[*summary, *outcome.notes],
        output=outcome.output[-OUTPUT_LIMIT:],
        metrics=outcome.metrics,
        proves=[] if fault else probe.proves,  # noticing a fault proves nothing else
    )
    return result, outcome.files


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


def with_browsers(
    root: Path, spec: ReadinessSpec, probes: Sequence[ProbeSpec]
) -> dict[str, ProbeSpec]:
    """Browser probes by name, on one shared image: these are large, and each one that differs
    has to be copied into the cluster. It holds the test tools and every project test folder."""
    ready: dict[str, ProbeSpec] = {}
    skipped = shutil.ignore_patterns(*SandboxSpec().exclude, "test-results")
    kinds: dict[tuple, list[ProbeSpec]] = {}
    for probe in probes:
        if probe.build:
            kinds.setdefault((probe.image, *sorted(probe.build_args.items())), []).append(probe)
    for (base, *versions), group in kinds.items():
        fetch(base, spec.mirrors)
        log.info("building the image for %s", ", ".join(p.name for p in group))
        with tempfile.TemporaryDirectory() as folder:
            shutil.copytree(BROWSER_DIR, folder, dirs_exist_ok=True)
            (Path(folder) / "tests").mkdir()
            for probe in (p for p in group if p.tests):
                if not (root / probe.tests).is_dir():
                    raise ConfigError(f"probe {probe.name}: there is no folder {probe.tests}")
                shutil.copytree(
                    root / probe.tests, Path(folder) / "tests" / probe.name, ignore=skipped
                )
            image = docker_build(folder, "browser", dict([("BASE_IMAGE", base), *versions]))
        for probe in group:
            env = {**probe.env, "TESTS": f"/probe/tests/{probe.name}"}
            ready[probe.name] = probe.model_copy(update={"image": image, "env": env})
    return ready


def docker_build(folder: str, name: str, given: Mapping[str, str]) -> str:
    """Build an image and return its name. Its tag is its content."""
    args = [arg for k, v in given.items() for arg in ("--build-arg", f"{k}={v}")]
    if ca := ca_bundle():
        args += ["--secret", f"id=ca,src={ca}"]
    built = docker(["build", "--quiet", *args, folder], timeout=900)
    image_id = built.stdout.decode().strip()
    tag = f"factory-{name}:{image_id.removeprefix('sha256:')[:12]}"
    docker(["tag", image_id, tag])
    return tag


class Run:
    """One app on one cluster, and the probes that face it."""

    def __init__(
        self,
        cluster: Cluster,
        spec: ReadinessSpec,
        image: str,
        sabotage: bool = False,
        secrets: Sequence[dict] = (),
        names: Mapping[str, str] | None = None,
    ) -> None:
        self.cluster, self.spec, self.image, self.sabotage = cluster, spec, image, sabotage
        self.secrets = secrets
        self.names = dict(names or {})  # what the cluster calls each image
        self.replicas = 0

    def kubectl(self, *args: str, **options) -> tuple[int, str]:
        return self.cluster.kubectl(["-n", self.cluster.namespace, *args], **options)

    def must(self, *args: str, **options) -> str:
        return self.cluster.must(["-n", self.cluster.namespace, *args], **options)

    def deploy(self, root: Path) -> None:
        spec = self.spec
        if not self.cluster.shared:
            name = self.cluster.namespace
            self.cluster.must(["delete", "namespace", name, "--ignore-not-found"], timeout=120)
            self.cluster.must(["create", "namespace", name])
        self.apply(
            inside_only(),
            probe_files(root / spec.files if spec.files else None),
            probe_files(OUR_FILES_DIR, OUR_FILES),
        )
        if self.cluster.shared:  # shown before the app, its secrets or any probe gets there
            self.prove_safe()
        if self.secrets:
            self.apply(*self.secrets)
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
        if self.cluster.shared:
            self.cluster.check_objects(objects)
        for container in containers(objects):
            if container["image"] == placeholder:  # workers and jobs often share the app's image
                container["image"] = self.image
            name = container["image"]
            if name not in self.names:
                self.names[name] = self.cluster.load_image(name)
            container["image"] = self.names[name]
            container["imagePullPolicy"] = self.cluster.pull_policy
        self.apply(*objects)
        others = [o for o in objects if o["kind"] in ("Deployment", "StatefulSet") and o is not app]
        for name in [f"{o['kind'].lower()}/{o['metadata']['name']}" for o in others]:
            self.wait_for(name)
        self.wait_for(f"deployment/{spec.app}")
        time.sleep(SETTLE_S)

    def apply(self, *objects: dict) -> None:
        body = {"apiVersion": "v1", "kind": "List", "items": list(objects)}
        self.must("apply", "-f", "-", stdin=json.dumps(body))

    def start_pod(self, pod: dict) -> None:
        """Start one of our own pods, with what this cluster needs filled in."""
        spec = pod["spec"]
        if self.cluster.shared and pod["metadata"]["name"] != GUARD:
            volumes = spec["containers"][0]["volumeMounts"]
            guard = self.cluster.guard(self.spec.sabotage_image)
            spec["initContainers"] = [{**guard, "volumeMounts": volumes}]
        for container in containers(spec):
            container["image"] = self.names.get(container["image"], container["image"])
            container["imagePullPolicy"] = self.cluster.pull_policy
        self.apply(pod)

    def prove_safe(self) -> None:
        """Refuse a cluster that would let a test out of its namespace or ignore CPU limits."""
        limits = {"cpu": "200m", "memory": "64Mi"}
        guard = self.cluster.guard(self.spec.sabotage_image)
        command = [*guard["command"], "--cpu"]
        given = {"image": guard["image"], "command": command, "resources": {"limits": limits}}
        self.start_pod(_pod(GUARD, {"app": GUARD}, given))
        deadline = time.monotonic() + POD_START_S + GUARD_S
        while time.monotonic() < deadline:
            state = pod_state(self.must("get", "pod", GUARD, "-o", "json"))
            if "terminated" in state:
                said = self.must("logs", GUARD).strip()
                if state["terminated"]["exitCode"] != 0:
                    raise ClusterError(f"nothing was tested in this cluster: {said}")
                log.info("the cluster holds tests in and enforces CPU limits: %s", said)
                return self.must("delete", "pod", GUARD, "--wait=false") and None
            time.sleep(1)
        raise ClusterError(f"the safety check did not finish: {json.dumps(state)}")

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
        deadline = time.monotonic() + self.spec.app_start_timeout_s
        output = ""
        while (left := deadline - time.monotonic()) > 0:
            wait = min(10, math.ceil(left))
            code, output = self.kubectl("rollout", "status", workload, f"--timeout={wait}s")
            if code == 0:
                return None
            hopeless = NEVER_STARTS.search(self.kubectl("get", "pods")[1])
            if hopeless:
                output = f"{hopeless[0]}: an image is missing or misnamed"
                break
        pods = self.kubectl("get", "pods")[1]
        logs = self.kubectl("logs", workload, "--tail=10")[1]
        return f"{output.strip()}\n{pods}\n{logs}"

    def scale_to(self, replicas: int) -> str | None:
        self.must("scale", f"deployment/{self.spec.app}", f"--replicas={replicas}")
        return self.settle()

    def probe(self, probe: ProbeSpec) -> tuple[CheckResult, dict[str, bytes]]:
        log.info("probe: %s", probe.name)
        start = time.monotonic()
        fault = (probe.sabotage or SABOTAGE[probe.kind]) if self.sabotage else None
        try:
            if self.spec.is_service:  # every probe starts the same way
                problem = self.scale_to(self.replicas)
                if problem:
                    raise ClusterError(f"the app was not healthy before the probe: {problem}")
            if fault:
                url = urlsplit(probe.env.get("TARGET_URL") or self.spec.target_url)
                self.stand_in_front(
                    SABOTEUR, url.hostname, url.port or 80, fault, probe.speaks == "tcp"
                )
            if probe.dependency:
                service, _, port = probe.dependency.partition(":")
                self.stand_in_front(DEPENDENCY_SABOTEUR, service, int(port), "fine", raw=True)
                self.restart_app()  # connections it already holds would bypass the go-between
            try:
                if probe.kind == "scale":
                    outcome = self.scale(probe)
                elif probe.climb:
                    outcome = self.climb(probe, probe.climb)
                else:
                    outcome = self.run(probe, probe.name)
            finally:
                if probe.dependency:
                    self.step_aside(service)
                    self.restart_app()
            if outcome.status == "pass" and probe.faults:
                problem = self.settle()
                if problem:
                    outcome.status = "fail"
                    outcome.problem = f"the app did not recover: {problem}"
        except ClusterError as exc:
            outcome = Outcome("error", None, "", {}, str(exc))
        return result_of(probe, self.image, outcome, start, fault)

    def stand_in_front(
        self, pod: str, service: str, port: int, fault: str, raw: bool = False
    ) -> None:
        """Put a misbehaving go-between behind a service's address. The service is untouched."""
        name = service.split(".")[0]
        behind = f"{name}-behind"
        # Already stood in front of by an earlier probe: the real address is the copy.
        code, text = self.kubectl("get", "service", behind, "-o", "json")
        real = json.loads(text if code == 0 else self.must("get", "service", name, "-o", "json"))
        ports = [p["port"] for p in real["spec"]["ports"]]
        if port not in ports or not real["spec"].get("selector"):
            raise ClusterError(f"service {name} has no port {port} to stand in front of")
        others = ports if raw else [p for p in ports if p != port]
        command = ["python", "/factory/saboteur.py", behind, fault, "--raw", *map(str, others)]
        self.must("delete", "pod", pod, "--ignore-not-found", "--grace-period=0", "--force")
        self.apply(_service(behind, real["spec"]["selector"], _ports(real)))
        self.start_pod(
            _pod(
                pod,
                {"app": pod},
                {
                    "image": self.spec.sabotage_image,
                    "command": [*command, *([] if raw else ["--http", str(port)])],
                    "readinessProbe": {"tcpSocket": {"port": port}, "periodSeconds": 1},
                },
            ),
        )
        self.must("wait", "--for=condition=Ready", f"pod/{pod}", "--timeout=60s", timeout=90)
        self.aim(name, {"app": pod}, [{**p, "targetPort": p["port"]} for p in _ports(real)])

    def step_aside(self, service: str) -> None:
        """Give a service its own address back. The go-between lives on for open connections."""
        name = service.split(".")[0]
        real = json.loads(self.must("get", "service", f"{name}-behind", "-o", "json"))
        self.aim(name, real["spec"]["selector"], _ports(real))
        self.must("delete", "service", f"{name}-behind")

    def aim(self, service: str, selector: dict, ports: list[dict]) -> None:
        for spec in ({"selector": None}, {"selector": selector, "ports": ports}):
            patch = json.dumps({"spec": spec})
            self.must("patch", "service", service, "--type=merge", "-p", patch)
        time.sleep(SETTLE_S)

    def restart_app(self) -> None:
        self.must("rollout", "restart", f"deployment/{self.spec.app}")
        problem = self.settle()
        if problem:
            raise ClusterError(f"the app did not restart: {problem}")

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

    def climb(self, probe: ProbeSpec, climb: ClimbSpec) -> Outcome:
        """Double the rate until the probe fails, then close in on the last that held."""
        output: list[str] = []
        best: Outcome | None = None
        broken: Outcome | None = None

        def holds(rate: int) -> bool:
            nonlocal best, broken
            at_rate = probe.model_copy(update={"env": {**probe.env, climb.setting: str(rate)}})
            for _ in range(2):  # one bad moment is not a breaking point
                one = self.run(at_rate, f"{probe.name}-{len(output) + 1}")
                output.append(f"--- {climb.setting} {rate}: {one.status} ---\n{one.output}")
                if one.status == "error":
                    raise ClusterError(one.problem or one.output[-500:])
                if one.status == "pass":
                    best = one
                    return True
                broken = one
                self.restart_app()  # so work left over does not count against the next rate
            return False

        held, failed = 0, None
        rate = climb.start
        while failed is None and held < climb.most:
            if holds(rate):
                held, rate = rate, min(rate * 2, climb.most)
            else:
                failed = rate
        while held and failed and failed > held * (1 + climb.within) and failed - held > 1:
            middle = (held + failed) // 2
            if holds(middle):
                held = middle
            else:
                failed = middle
        metrics = {**(best.metrics if best else {}), "rate_that_held": float(held)}
        notes, problem = [], None
        if failed:
            notes.append(f"broke at {failed} a second: " + "; ".join(broken.output.split("\n")[:2]))
        else:
            notes.append(f"still fine at {held} a second, the most it was asked to try")
        if not held:
            problem = f"did not hold even at {climb.start} a second"
        elif held < (climb.at_least or 0):
            problem = f"held {held} a second at most, and {climb.at_least} is needed"
        if held and climb.plan_for:
            needed = replicas_for(climb.plan_for, held, self.replicas, climb.spare)
            metrics["replicas_to_plan"] = float(needed)
            notes.append(
                f"{climb.plan_for} a second would need about {needed} replicas like these. This "
                f"assumes that each adds as much as the last (more-replicas tests that), that "
                f"{climb.spare:.0%} of each stays free, that nothing they share runs out first, "
                "and production machines like this one"
            )
        text = "\n".join(output)
        return Outcome("fail" if problem else "pass", None, text, metrics, problem, notes)

    def usage(self) -> dict[str, dict[str, float]]:
        """What each of the app's replicas uses right now."""
        app = json.loads(self.must("get", f"deployment/{self.spec.app}", "-o", "json"))
        labels = app["spec"]["selector"]["matchLabels"]
        selector = ",".join(f"{k}={v}" for k, v in labels.items())
        pods = json.loads(self.must("get", "pods", "-l", selector, "-o", "json"))["items"]
        nodes = {p["spec"]["nodeName"] for p in pods if p["spec"].get("nodeName")}
        names = {p["metadata"]["name"] for p in pods}
        use = {}
        space = self.cluster.namespace
        for node in nodes:
            path = f"/api/v1/nodes/{node}/proxy/stats/summary"
            for pod in json.loads(self.must("get", "--raw", path))["pods"]:
                if pod["podRef"]["name"] in names and pod["podRef"]["namespace"] == space:
                    parts = pod.get("containers") or []
                    memory = sum(c.get("memory", {}).get("rssBytes", 0) for c in parts)
                    cpu = sum(c.get("cpu", {}).get("usageNanoCores", 0) for c in parts)
                    if memory:
                        numbers = {"memory_mb": memory / 2**20, "cpu_cores": cpu / 1e9}
                        use[pod["podRef"]["name"]] = numbers
        return use

    def restarts(self) -> int:
        pods = json.loads(self.must("get", "pods", "-o", "json"))["items"]
        counts = [s.get("restartCount", 0) for p in pods for s in _statuses(p)]
        return sum(counts)

    def run(self, probe: ProbeSpec, name: str) -> Outcome:
        """Run the probe to its end, causing its faults on time."""
        self.must("delete", "pod", name, "--ignore-not-found")
        self.start_pod(probe_pod(self.spec, probe, name, self.image))
        faults = sorted(probe.faults, key=lambda f: f.at_s)
        notes: list[str] = []
        began, created = None, time.monotonic()
        readings: list[Reading] = []
        restarts = self.restarts() if probe.must_not_grow else 0

        def finish(status: str, code: int | None, problem: str | None = None) -> Outcome:
            logs = self.kubectl("logs", name, "--tail=-1")[1]
            self.kubectl("delete", "pod", name, "--wait=false", "--grace-period=0")
            files, logs = read_files(logs)
            output = "\n".join([*notes, logs.strip()])
            outcome = Outcome(status, code, output, read_metrics(logs), problem, files=files)
            if probe.must_not_grow and status in ("pass", "fail"):
                found, problems = judge_growth(readings, probe.must_not_grow)
                if again := self.restarts() - restarts:
                    problems.append(f"replicas restarted {again} time(s) during the run")
                outcome.metrics |= found
                if problems:
                    outcome.status, outcome.problem = "fail", "\n".join(problems)
            return outcome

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
                last = readings[-1][0] if readings else -READ_EVERY_S
                if probe.must_not_grow and now - began - last >= READ_EVERY_S:
                    readings.append((now - began, self.usage()))
                while faults and now - began >= faults[0].at_s:
                    fault = faults.pop(0)
                    if fault.dependency:
                        set_fault = f"echo {fault.dependency} > /tmp/fault"
                        command = ["exec", DEPENDENCY_SABOTEUR, "--", "sh", "-c", set_fault]
                        words = f"{probe.dependency} is now {fault.dependency}"
                    else:
                        command = kubectl_of(fault, probe, self.spec)
                        words = f"kubectl {' '.join(command)}"
                    code, output = self.kubectl(*command)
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
        "env": _env(spec.env) + [_from_secret(n, APP_SECRETS, n) for n in spec.secrets],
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


def read_secrets(root: Path, config: ProjectConfig) -> list[dict]:
    """The app's secrets and the test users' sign-in values, as Kubernetes Secrets.

    Pods refer to them by name, so no value is in a pod definition, a report or a log.
    """
    spec = config.readiness
    if not spec.secrets and not spec.users:
        return []
    store = open_store(root, config.secrets)
    value = {n: store.get(n).get_secret_value() for n in spec.secrets}
    sign_in = {n: u.prefix + store.get(u.secret).get_secret_value() for n, u in spec.users.items()}
    for text in (*value.values(), *sign_in.values()):  # the form kubectl would show it in
        redaction.register(b64encode(text.encode()).decode())
    return [
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": name},
            "stringData": data,
        }
        for name, data in ((APP_SECRETS, value), (SIGN_IN, sign_in))
    ]


def _from_secret(name: str, secret: str, key: str) -> dict:
    return {"name": name, "valueFrom": {"secretKeyRef": {"name": secret, "key": key}}}


def _ports(service: dict) -> list[dict]:
    keep = ("name", "port", "targetPort", "protocol")
    return [{k: p[k] for k in keep if k in p} for p in service["spec"]["ports"]]


def _env(values: dict[str, str]) -> list[dict]:
    return [{"name": k, "value": v} for k, v in values.items()]


def _service(name: str, selector: dict, ports: list[dict]) -> dict:
    return {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {"name": name},
        "spec": {"selector": selector, "ports": ports},
    }


def _pod(name: str, labels: dict, container: dict) -> dict:
    """One container that runs once, with no privileges and no cluster account."""
    folders = {FILES: "/probes", OUR_FILES: "/factory"}
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": name, "labels": labels},
        "spec": {
            "restartPolicy": "Never",
            "automountServiceAccountToken": False,
            "containers": [
                {
                    "name": "main",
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
    env, args = _env(target), probe.args
    for user, start in ((probe.user, ""), (probe.other_user, "OTHER_")):
        if user:
            env += _env({f"{start}AUTH_HEADER": spec.users[user].header})
            env.append(_from_secret(f"{start}AUTH_VALUE", SIGN_IN, user))
    env += _env(probe.env)
    if probe.user:  # last, so these can refer to the values above
        env, args = env + _env(probe.sign_in.env), [*args, *probe.sign_in.args]
    container = {"image": probe.image or app_image, "args": args, "env": env}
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
    found = {}
    if spec.existing:
        found[spec.sabotage_image] = "the safety check, and --sabotage"
    else:
        found = dict.fromkeys([spec.cluster_image, *spec.system_images], "the cluster")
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
    """Load and attack tools can reach pods in their own namespace and nothing else, ever.
    Looking up names is the exception, on the ports that clusters use for it."""
    names = [{"port": p, "protocol": kind} for p in (53, 5353) for kind in ("UDP", "TCP")]
    return {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {"name": "inside-only"},
        "spec": {
            "podSelector": {},
            "policyTypes": ["Egress"],
            "egress": [
                {"to": [{"podSelector": {}}]},  # this namespace
                {"to": [{"namespaceSelector": {}}], "ports": names},
            ],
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
        "metadata": {"name": name},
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


def replicas_for(target: int, held: int, replicas: int, spare: float) -> int:
    """How many replicas carry a target rate, keeping a share of each one free."""
    return math.ceil(target / (held / replicas * (1 - spare)))


def pod_state(text: str) -> dict:
    return next((s.get("state") or {} for s in _statuses(json.loads(text))), {})


def _statuses(pod: dict) -> list[dict]:
    return pod.get("status", {}).get("containerStatuses") or []


def fill(text: str, known: Mapping[str, str]) -> str:
    """Puts in {app} and {ANY_SETTING}; twice, because a setting may itself say {app}."""
    for _ in range(2):
        text = re.sub(r"\{(\w+)\}", lambda m: known.get(m[1], m[0]), text)
    return text


def kubectl_of(fault: FaultSpec, probe: ProbeSpec, spec: ReadinessSpec) -> list[str]:
    known = {**probe.env, "app": spec.app}
    return [fill(arg, known) for arg in fault.kubectl]


def read_files(output: str) -> tuple[dict[str, bytes], str]:
    """Files a probe handed over in its log, and the log without them."""
    files, lines = {}, []
    for line in output.splitlines():
        if not line.startswith(FILE_MARK):
            lines.append(line)
            continue
        try:
            given = json.loads(line.removeprefix(FILE_MARK))
            name, data = given["name"], b64decode(given["base64"], validate=True)
            if not FILE_NAME.fullmatch(name):  # it becomes a path on this machine
                raise ValueError(name)
            files[name] = data
        except (ValueError, KeyError, TypeError):
            lines.append("a file in the log could not be read")
    return files, "\n".join(lines)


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
