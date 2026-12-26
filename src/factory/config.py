"""Project configuration, read from `factory.toml` at a repo's root."""

from __future__ import annotations

import difflib
import tomllib
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from factory.contracts import Criterion

if TYPE_CHECKING:
    from pydantic_core import ErrorDetails

CONFIG_FILE = "factory.toml"
MAX_SECRET_DAYS = 365  # Owner's rule (decision 0015): no secret value lives longer than this.


class ConfigError(Exception):
    """The project config is missing or invalid. The message says what to fix."""


class _Spec(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProjectSpec(_Spec):
    name: str


class CheckSpec(_Spec):
    name: str
    run: list[str] = Field(min_length=1, description="Command as an argument list, no shell")
    kind: Literal["pytest", "ruff", "generic"] = "generic"
    timeout_s: int = Field(default=600, gt=0)


class TasksSpec(_Spec):
    dir: str = "tasks"
    hidden_tests_into: str = "tests/hidden"
    hidden_test_checks: list[str] = Field(
        default_factory=lambda: ["test"],
        description="Checks that run the hidden tests; only these may fail on an unsolved task",
    )
    exclude: list[str] = Field(
        default_factory=lambda: [
            ".venv",
            "__pycache__",
            ".pytest_cache",
            ".ruff_cache",
            ".git",
            ".factory",
        ]
    )


class SandboxSpec(_Spec):
    """Where untrusted commands run: an isolated copy of the project, with limits."""

    provider: Literal["docker"] = "docker"
    image: str = Field(
        default="factory-sandbox", description="Image name; the tag is a hash of its inputs"
    )
    base_image: str = "ghcr.io/astral-sh/uv:0.13.16-python3.13-trixie-slim"
    cpus: float = Field(default=2.0, gt=0)
    memory: str = Field(default="2g", pattern=r"^\d+[kmg]$")
    pids: int = Field(default=512, gt=0)
    tmp_size: str = Field(default="512m", pattern=r"^\d+[kmg]$")
    timeout_s: int = Field(default=600, gt=0, description="Default limit for one command")
    allow_hosts: list[str] = Field(
        default_factory=list,
        description="Reachable hosts: 'host' (ports 80 and 443), '*.example.com' for "
        "subdomains, or either with ':port'",
    )
    allow_private: bool = Field(
        default=False, description="Let allowed hosts resolve to private or local addresses"
    )
    exclude: list[str] = Field(
        default_factory=lambda: [
            ".git",
            ".venv",
            "__pycache__",
            ".pytest_cache",
            ".ruff_cache",
            ".env",
            ".env.*",
            "node_modules",
            "apm_modules",
            ".factory",
        ],
        description="Never copied in. Names match at any depth; '/name' matches at the root",
    )


class ModelSpec(_Spec):
    """An OpenAI-compatible endpoint and the model to ask it for. Defaults to the local
    stack's LiteLLM, where `name` is a tier, so models change there and never here."""

    base_url: str = "http://127.0.0.1:4000/v1"
    name: str = "worker"
    api_key_env: str | None = Field(
        default="LITELLM_MASTER_KEY",
        description="Environment variable that holds the key; None if the endpoint needs none",
    )
    container_base_url: str | None = Field(
        default=None,
        description="The same endpoint as a container sees it, if not simply this machine",
    )
    container_network: str | None = Field(
        default=None, description="Docker network that container_base_url lives on"
    )
    context_window: int = Field(default=128_000, gt=0, description="Tokens the model can read")
    max_output_tokens: int = Field(default=8_192, gt=0)
    timeout_s: int = Field(default=300, gt=0, description="Limit for one model call")
    usd_per_million_input: float | None = Field(default=None, ge=0)
    usd_per_million_output: float | None = Field(default=None, ge=0)


class WorkersSpec(_Spec):
    """Who does the work on a task, and how many tasks run at once."""

    adapter: str | None = Field(
        default=None, description="An agent harness by name: deepagents, pi, or a registered one"
    )
    model: ModelSpec = Field(default_factory=ModelSpec)
    max_model_calls: int = Field(
        default=60, gt=0, description="Model calls in one attempt; enforced outside the agent"
    )
    options: dict[str, dict] = Field(
        default_factory=dict, description="Settings only one adapter understands, by its name"
    )
    max_parallel: int = Field(default=3, gt=0, description="Tasks that run at the same time")
    timeout_s: int = Field(default=1800, gt=0, description="Default limit for one task")


class LoopSpec(_Spec):
    """When the loop stops. Every limit is checked by code, never by the agent."""

    max_rounds: int = Field(default=3, gt=0, description="Attempts, each fed the last failures")
    stuck_after: int = Field(
        default=2, gt=1, description="Stop when the same failures come back this many times"
    )
    max_tokens: int | None = Field(default=None, gt=0, description="Input plus output tokens")
    max_cost_usd: float | None = Field(default=None, gt=0)
    protected: list[str] = Field(
        default_factory=lambda: ["factory.toml", ".github/*", ".git/*"],
        description="Files a worker may not change, so it cannot weaken its own checks. "
        "Patterns match the whole path; '*' also crosses folders",
    )


class SabotageSpec(_Spec):
    """`factory check --sabotage`: break changed lines and see whether the tests notice."""

    check: str = Field(default="test", description="The check that runs the tests")
    base: str = Field(default="origin/main", description="Lines changed since here are broken")
    min_noticed: float = Field(
        default=0.8,
        ge=0,
        le=1,
        description="Share the tests must notice. Not 1.0: some breaks change nothing visible",
    )
    required: bool = Field(
        default=False, description="The loop sends unnoticed breaks back to the worker"
    )
    timeout_s: int = Field(default=600, gt=0, description="Then it reports what it did not try")
    per_line: int = Field(default=5, gt=0, description="Most breaks on one line; Python only")
    exclude: list[str] = Field(
        default_factory=lambda: [
            *("tests/*", "*/tests/*", "test_*.py", "*_test.py", "conftest.py"),
            *("*.test.*", "*.spec.*", "*/__tests__/*", "*.d.ts", "*.config.*"),
        ],
        description="Files that are not broken; matches the whole path or the name",
    )
    python_tool: list[str] = Field(
        default_factory=lambda: ["uvx", "--quiet", "--from", "cosmic-ray==8.9.0"],
        description="What comes before the cosmic-ray command",
    )
    javascript_tool: list[str] = Field(
        default_factory=lambda: ["npx", "--yes", "@stryker-mutator/core@10.2.0"]
    )


class ReviewSpec(_Spec):
    """A second model that sees only the task, the diff and the check results."""

    model: ModelSpec | None = Field(default=None, description="None turns review off")
    max_diff_chars: int = Field(default=60_000, gt=0)


Sabotage = Literal[
    "errors",
    "slow",
    "drops",
    "bottleneck",
    "unprotected",
    "shared",
    "inaccessible",
    "hollow",
    "planted-key",
]


class FaultSpec(_Spec):
    """Something that goes wrong while a probe runs, at a fixed time so runs repeat."""

    at_s: float = Field(ge=0, description="Seconds after the probe starts")
    kubectl: list[str] | None = Field(
        default=None, min_length=1, description="kubectl arguments that cause it"
    )
    dependency: Literal["slow", "errors", "down", "fine"] | None = Field(
        default=None, description="What happens to the probe's `dependency` from now on"
    )

    @model_validator(mode="after")
    def _one_cause(self) -> FaultSpec:
        if (self.kubectl is None) == (self.dependency is None):
            raise ValueError("a fault is caused by kubectl or by dependency, one of them")
        return self


class UserSpec(_Spec):
    """A test user: the header that signs them in, with its value in the secret store."""

    secret: str = Field(description="Name of the secret that holds the token or key")
    header: str = Field(default="Authorization", pattern=r"^[A-Za-z0-9-]+$")
    prefix: str = Field(default="Bearer ", description='What comes before the value, or ""')


class SignInSpec(_Spec):
    """How a probe's tool is told to sign in; added only when the probe has a user."""

    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)


class WorseSpec(_Spec):
    """How much worse than an earlier run a number may get: `{ rises = 0.5, ignore = 20 }`."""

    rises: float | None = Field(default=None, ge=0, description="For numbers best kept low")
    falls: float | None = Field(default=None, ge=0, le=1, description="For numbers best kept high")
    ignore: float = Field(default=0, ge=0, description="Changes up to this size are noise")

    @model_validator(mode="after")
    def _one_direction(self) -> WorseSpec:
        if (self.rises is None) == (self.falls is None):
            raise ValueError("a number gets worse when it rises or when it falls: give one")
        return self


class ClimbSpec(_Spec):
    """Run the probe at higher and higher rates to find the last one that meets its limits."""

    setting: str = Field(default="RATE", description="The env setting that holds the rate")
    start: int = Field(default=20, gt=0)
    most: int = Field(default=2000, gt=0, description="Stop here even if the app still copes")
    within: float = Field(default=0.1, gt=0, le=1, description="How exact the answer must be")
    at_least: int | None = Field(default=None, gt=0, description="Fail below this rate")
    plan_for: int | None = Field(
        default=None, gt=0, description="Work out how many replicas this rate would need"
    )
    spare: float = Field(
        default=0.3, ge=0, lt=1, description="Share of each replica kept free in that sum"
    )

    @model_validator(mode="after")
    def _goes_up(self) -> ClimbSpec:
        if not self.start < self.most or (self.at_least or 0) > self.most:
            raise ValueError("a climb needs start below most, and at_least no higher than most")
        return self


class AcceptSpec(_Spec):
    """A finding in the image somebody decided to live with, for now and for a reason."""

    id: str = Field(min_length=1, description="As reported: a CVE, a license or a secret rule")
    where: str = Field(default="*", description="Package or file it applies to; * matches all")
    reason: str = Field(min_length=5)
    until: date = Field(description="From the day after, the finding counts again")


class ProbeSpec(_Spec):
    """One readiness test: a container that runs in the cluster and exits 0 if it holds.

    `use` starts from a ready-made probe (`factory readiness list`). Otherwise any tool
    works: the container gets TARGET_URL and the project's own probe files at /probes. A
    line `factory-metrics {"name": 1.5}` in its output is recorded.
    """

    use: str | None = Field(default=None, description="A ready-made probe to start from")
    name: str = Field(pattern=r"^[a-z0-9]([a-z0-9-]{0,40}[a-z0-9])?$")
    kind: Literal["property", "load", "scale", "chaos", "security", "image", "generic"] = "generic"
    image: str | None = Field(default=None, description="None: the project's own image")
    build: Literal["browser"] | None = Field(
        default=None, description="Add what this sort of probe needs on top of its image first"
    )
    build_args: dict[str, str] = Field(default_factory=dict, description="Versions, for build")
    tests: str | None = Field(
        default=None, description="Folder of your own Playwright tests, for a browser probe"
    )
    speaks: Literal["http", "tcp"] = Field(
        default="http", description="tcp: `--sabotage` breaks connections, not HTTP answers"
    )
    command: list[str] = Field(default_factory=list, description="Replaces the entrypoint")
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    timeout_s: int = Field(default=300, gt=0)
    proves: list[Criterion] = Field(
        default_factory=list, description="The requirements this proves, each with ID and text"
    )
    faults: list[FaultSpec] = Field(default_factory=list)
    replicas: list[int] = Field(
        default_factory=list, description="Scale probes: run once at each size, in order"
    )
    metric: str | None = Field(default=None, description="Scale probes: metric that must grow")
    min_efficiency: float = Field(
        default=0.7, gt=0, le=1, description="Scale probes: share of perfect growth to reach"
    )
    climb: ClimbSpec | None = Field(
        default=None, description="Load probes: find the highest rate that still holds"
    )
    must_not_grow: dict[str, WorseSpec] = Field(
        default_factory=dict,
        description="What each replica may not use more and more of while the probe runs: "
        "memory_mb, cpu_cores",
    )
    accept: list[AcceptSpec] = Field(
        default_factory=list, description="Image probes: findings accepted for now"
    )
    sabotage: Sabotage | None = Field(
        default=None, description="How `--sabotage` breaks the app; by default fits the kind"
    )
    user: str | None = Field(
        default=None,
        description="Who to sign in as, from [readiness.users]. The container gets AUTH_HEADER "
        "and AUTH_VALUE",
    )
    other_user: str | None = Field(
        default=None, description="A second user, as OTHER_AUTH_HEADER and OTHER_AUTH_VALUE"
    )
    sign_in: SignInSpec = Field(default_factory=SignInSpec)
    dependency: str | None = Field(
        default=None,
        pattern=r"^[a-z0-9.-]+:\d+$",
        description="A service the app calls, as name:port, for this probe's faults to break",
    )
    worse_if: dict[str, WorseSpec] = Field(
        default_factory=dict,
        description="With `--against`, by metric: how much worse than before is a failure",
    )
    needs: list[Literal["user", "other_user", "dependency", "tests"]] = Field(
        default_factory=list, description="Settings this probe means nothing without"
    )

    @model_validator(mode="before")
    @classmethod
    def _start_from_catalog(cls, data: object) -> object:
        if not isinstance(data, dict) or not data.get("use"):
            return data
        catalog = probe_catalog()
        if data["use"] not in catalog:
            raise ValueError(f"no ready-made probe {data['use']!r}; known: {', '.join(catalog)}")
        base = {k: v for k, v in catalog[data["use"]].items() if k != "question"}
        both = {
            k: {**base.get(k, {}), **data[k]} if isinstance(data.get(k), dict) else base.get(k)
            for k in ("env", "climb", "build_args")  # change one setting and keep the others
        }
        kept = {k: v for k, v in both.items() if v is not None}
        return {"name": data["use"], **base, **data, **kept}

    @model_validator(mode="after")
    def _fits_its_kind(self) -> ProbeSpec:
        if self.kind == "scale" and (len(self.replicas) < 2 or not self.metric):
            raise ValueError("a scale probe needs at least two replicas and a metric")
        if self.kind != "scale" and self.replicas:
            raise ValueError("only a scale probe takes replicas")
        if any(r < 1 for r in self.replicas) or sorted(set(self.replicas)) != self.replicas:
            raise ValueError("replicas must be positive and increasing")
        if self.kind == "chaos" and not self.faults:
            raise ValueError("a chaos probe needs at least one fault")
        if self.climb and self.kind != "load":
            raise ValueError("only a load probe can climb")
        if self.tests and self.build != "browser":
            raise ValueError("tests are for a browser probe, such as browser-journeys")
        if self.speaks == "tcp" and self.sabotage in (
            "unprotected",
            "shared",
            "inaccessible",
            "hollow",
        ):
            raise ValueError(
                f"{self.sabotage} is about HTTP; on a plain connection `sabotage` can be "
                "errors, slow, drops or bottleneck"
            )
        if self.accept and self.kind != "image":
            raise ValueError("only an image probe has findings to accept")
        if self.kind == "image" and not self.image:
            raise ValueError("an image probe needs the scanner's image")
        if self.sabotage and (self.sabotage == "planted-key") != (self.kind == "image"):
            raise ValueError("planted-key is how an image probe, and only that, is sabotaged")
        if unknown := set(self.must_not_grow) - {"memory_mb", "cpu_cores"}:
            raise ValueError(f"must_not_grow knows memory_mb and cpu_cores, not {unknown}")
        if any(limit.rises is None for limit in self.must_not_grow.values()):
            raise ValueError("must_not_grow needs `rises` for each number")
        needs = {*self.needs, *(["dependency"] if any(f.dependency for f in self.faults) else [])}
        missing = sorted(n for n in needs if not getattr(self, n))
        if missing:
            raise ValueError(f"probe {self.name} needs {' and '.join(missing)}")
        return self


def probe_catalog() -> dict[str, dict]:
    path = Path(__file__).with_name("readiness") / "catalog.toml"
    return tomllib.loads(path.read_text(encoding="utf-8"))


class ExistingSpec(_Spec):
    """A cluster the team already has, for places that forbid privileged containers."""

    context: str = Field(min_length=1, description="Its name in kubeconfig; there is no default")
    registry: str | None = Field(
        default=None,
        description="Where images are pushed so the cluster can pull them. Without it, every "
        "image must already have a name the cluster can pull",
    )
    kubectl: list[str] = Field(default=["kubectl"], min_length=1)


class ReadinessSpec(_Spec):
    """Load, scale, chaos, property and security tests on a throwaway local cluster.

    What to test, simplest first:
    - a service: give its `port`, and the factory deploys it with sensible defaults;
    - a service with its own Kubernetes files: give `manifests` and the `url` inside;
    - anything else that runs in a container (a library, a batch job, a command): give
      neither, and probes run commands in the project's image.
    """

    image: str | None = Field(
        default=None, description="A ready image to test; None builds the project's Dockerfile"
    )
    dockerfile: str = "Dockerfile"
    context: str = "."
    port: int | None = Field(default=None, gt=0, le=65535, description="The app's HTTP port")
    health: str | None = Field(
        default=None, description="Path that answers 200 when ready; None checks the port"
    )
    env: dict[str, str] = Field(
        default_factory=dict, description="Non-secret settings for the app; with port only"
    )
    secrets: list[str] = Field(
        default_factory=list,
        description="Secrets the app needs, by name in the secret store. With port they are "
        "environment variables; manifests find them in a Secret named app-secrets",
    )
    users: dict[str, UserSpec] = Field(
        default_factory=dict, description="Test users that probes can sign in as"
    )
    start_replicas: int = Field(default=2, gt=0, description="With port only")
    cpu: str = Field(default="500m", description="CPU limit for each replica; with port only")
    memory: str = Field(default="512Mi", description="With port only")
    manifests: str | None = Field(default=None, description="Folder of Kubernetes manifests")
    app: str = Field(default="app", description="Name of the app's Deployment")
    url: str | None = Field(default=None, description="The app's URL inside the cluster")
    app_start_timeout_s: int = Field(default=180, gt=0)
    files: str | None = Field(default=None, description="Folder mounted into probes at /probes")
    existing: ExistingSpec | None = Field(
        default=None, description="None starts a throwaway cluster on this machine"
    )
    provider: Literal["k3s"] = "k3s"
    cluster_image: str = "rancher/k3s:v1.37.4-k3s1"
    system_images: list[str] = Field(
        default_factory=lambda: [
            "rancher/mirrored-pause:3.10.2",
            "rancher/mirrored-coredns-coredns:1.15.0",
            "rancher/local-path-provisioner:v0.0.38",
            "rancher/mirrored-library-busybox:1.38.0",
        ],
        description="What cluster_image needs to start; change the two together",
    )
    mirrors: dict[str, str] = Field(
        default_factory=dict,
        description="Where to pull from instead, by registry: "
        '{ "docker.io" = "registry.example.com/dockerhub" }. Docker\'s own sign-in is used',
    )
    cluster_cpus: float | None = Field(default=None, gt=0)
    cluster_memory: str = Field(default="4g", pattern=r"^\d+[kmg]$")
    start_timeout_s: int = Field(default=180, gt=0, description="Limit for the cluster to start")
    sabotage_image: str = Field(
        default="python:3.13-slim", description="Python image for `--sabotage`"
    )
    probes: list[ProbeSpec] = Field(min_length=1)

    @model_validator(mode="after")
    def _makes_sense(self) -> ReadinessSpec:
        names = [p.name for p in self.probes]
        if len(set(names)) != len(names):
            raise ValueError("probe names must be unique")
        if self.manifests and not self.url:
            raise ValueError("with manifests, url says where the app answers inside the cluster")
        if self.manifests and self.port:
            raise ValueError("give port or manifests, not both")
        if self.url and not self.manifests:
            raise ValueError("url goes with manifests; with port it is worked out")
        for probe in self.probes:
            for user in filter(None, (probe.user, probe.other_user)):
                if user not in self.users:
                    raise ValueError(f"probe {probe.name}: no [readiness.users.{user}]")
            if probe.dependency and not self.manifests:
                raise ValueError(f"probe {probe.name}: a dependency needs manifests that deploy it")
        if not self.is_service:
            for probe in self.probes:
                about_a_service = probe.use or probe.kind in ("scale", "chaos")
                if (
                    probe.climb
                    or probe.must_not_grow
                    or (about_a_service and probe.kind != "image")
                ):
                    raise ValueError(f"probe {probe.name} needs a service: give port or manifests")
        return self

    @property
    def is_service(self) -> bool:
        return bool(self.port or self.manifests)

    @property
    def target_url(self) -> str | None:
        return self.url or (f"http://{self.app}:{self.port}" if self.port else None)


class SecretsSpec(_Spec):
    """Where secrets live, and how long a value may stay valid."""

    backend: Literal["env", "gcp"] = "env"
    project: str | None = Field(default=None, description="Google Cloud project, for gcp")
    default_days: int = Field(default=90, gt=0, description="Validity when none is given")
    max_days: int = Field(
        default=MAX_SECRET_DAYS,
        gt=0,
        le=MAX_SECRET_DAYS,
        description="Longest validity after a value is set; a hard rule, never above 365",
    )
    warn_days: int = Field(default=30, ge=0, description="Warn this many days before expiry")
    env_file: str = Field(default=".env", description="Values for the env backend; never commit")
    example_file: str = Field(
        default=".env.example", description="Every secret name the project needs, no values"
    )

    @model_validator(mode="after")
    def _consistent(self) -> SecretsSpec:
        if self.default_days > self.max_days:
            raise ValueError("default_days must not be more than max_days")
        if self.backend == "gcp" and not self.project:
            raise ValueError("the gcp backend needs a project")
        return self


class EvidenceSpec(_Spec):
    signing_tool: list[str] = Field(
        default_factory=lambda: ["uvx", "--quiet", "sigstore@4.6.0"],
        description="The Sigstore command that signs and verifies evidence",
    )


class ProjectConfig(_Spec):
    project: ProjectSpec
    requirements: list[Criterion] = Field(
        default_factory=list,
        description="What the project must do. Probes prove them by ID, and a report shows "
        "which are proven, failed or not tested",
    )
    checks: list[CheckSpec] = Field(default_factory=list)
    tasks: TasksSpec | None = None
    sandbox: SandboxSpec = Field(default_factory=SandboxSpec)
    workers: WorkersSpec = Field(default_factory=WorkersSpec)
    loop: LoopSpec = Field(default_factory=LoopSpec)
    review: ReviewSpec = Field(default_factory=ReviewSpec)
    sabotage: SabotageSpec = Field(default_factory=SabotageSpec)
    readiness: ReadinessSpec | None = None
    secrets: SecretsSpec = Field(default_factory=SecretsSpec)
    evidence: EvidenceSpec = Field(default_factory=EvidenceSpec)

    @model_validator(mode="before")
    @classmethod
    def _requirements_by_id(cls, data: object) -> object:
        """Lets a probe say `proves = ["LOAD-1"]` when the project lists that requirement."""
        if not isinstance(data, dict) or not isinstance(data.get("readiness"), dict):
            return data
        rows = [r for r in data.get("requirements") or [] if isinstance(r, dict)]
        listed = {r.get("id"): r for r in rows}
        if len(listed) != len(rows):
            raise ValueError("requirement IDs must be unique")
        probes = []
        for probe in data["readiness"].get("probes") or []:
            if isinstance(probe, dict) and isinstance(probe.get("proves"), list):
                missing = [p for p in probe["proves"] if isinstance(p, str) and p not in listed]
                if missing:
                    raise ValueError(f"{', '.join(missing)} is not in [[requirements]]")
                proves = [listed[p] if isinstance(p, str) else p for p in probe["proves"]]
                probe = {**probe, "proves": proves}
            probes.append(probe)
        return {**data, "readiness": {**data["readiness"], "probes": probes}}

    @model_validator(mode="after")
    def _unique_check_names(self) -> ProjectConfig:
        names = [c.name for c in self.checks]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ValueError(f"check names must be unique, repeated: {', '.join(dupes)}")
        return self

    @model_validator(mode="after")
    def _cost_limit_can_work(self) -> ProjectConfig:
        models = [self.workers.model, *([self.review.model] if self.review.model else [])]
        prices = [p for m in models for p in (m.usd_per_million_input, m.usd_per_million_output)]
        if self.loop.max_cost_usd and None in prices:
            raise ValueError("loop.max_cost_usd needs usd_per_million_* prices on every model")
        return self


def _explain(err: ErrorDetails) -> str:
    if err["type"] != "extra_forbidden":
        return err["msg"]
    known = {name for kind in _Spec.__subclasses__() for name in kind.model_fields}
    close = difflib.get_close_matches(str(err["loc"][-1]), known, n=1)
    return "no such setting" + (f"; did you mean `{close[0]}`?" if close else "")


def load_config(root: Path) -> ProjectConfig:
    path = root / CONFIG_FILE
    if not path.is_file():
        raise ConfigError(f"no {CONFIG_FILE} in {root}; `factory init` writes one")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from None
    try:
        return ProjectConfig.model_validate(data)
    except ValidationError as exc:
        lines = [f"{path} is invalid:"]
        for err in exc.errors():
            where = ".".join(str(p) for p in err["loc"]) or "(top level)"
            lines.append(f"  {where}: {_explain(err)}")
        raise ConfigError("\n".join(lines)) from None
