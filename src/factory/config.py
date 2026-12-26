"""Project configuration, read from `factory.toml` at a repo's root."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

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


class ReviewSpec(_Spec):
    """A second model that sees only the task, the diff and the check results."""

    model: ModelSpec | None = Field(default=None, description="None turns review off")
    max_diff_chars: int = Field(default=60_000, gt=0)


class ImageSpec(_Spec):
    """The app's container image, built from the project."""

    dockerfile: str = "Dockerfile"
    context: str = "."


class FaultSpec(_Spec):
    """Something that goes wrong while a probe runs, at a fixed time so runs repeat."""

    at_s: float = Field(ge=0, description="Seconds after the probe starts")
    kubectl: list[str] = Field(min_length=1, description="kubectl arguments that cause it")


class ProbeSpec(_Spec):
    """One readiness test: a container that runs in the cluster and exits 0 if it holds.

    Any tool works. The container gets TARGET_URL and the project's probe files at
    /probes. A line `factory-metrics {"name": 1.5}` in its output is recorded.
    """

    name: str = Field(pattern=r"^[a-z0-9]([a-z0-9-]{0,40}[a-z0-9])?$")
    kind: Literal["property", "load", "scale", "chaos", "security", "generic"]
    image: str
    command: list[str] = Field(default_factory=list, description="Replaces the entrypoint")
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    timeout_s: int = Field(default=300, gt=0)
    criteria: list[str] = Field(
        default_factory=list, description="IDs of the acceptance criteria it proves"
    )
    faults: list[FaultSpec] = Field(default_factory=list)
    replicas: list[int] = Field(
        default_factory=list, description="Scale probes: run once at each size, in order"
    )
    metric: str | None = Field(default=None, description="Scale probes: metric that must grow")
    min_efficiency: float = Field(
        default=0.7, gt=0, le=1, description="Scale probes: share of perfect growth to reach"
    )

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
        return self


class ReadinessSpec(_Spec):
    """Load, scale, chaos, property and security tests on a throwaway local cluster."""

    provider: Literal["k3s"] = "k3s"
    cluster_image: str = "rancher/k3s:v1.37.4-k3s1"
    cluster_cpus: float | None = Field(default=None, gt=0)
    cluster_memory: str = Field(default="4g", pattern=r"^\d+[kmg]$")
    start_timeout_s: int = Field(default=180, gt=0)
    image: ImageSpec = Field(default_factory=ImageSpec)
    app: str = Field(description="Name of the app's Deployment; its image becomes the built one")
    url: str = Field(description="The app's URL inside the cluster, for example http://shop:8000")
    manifests: str = Field(default="deploy", description="Folder of Kubernetes manifests")
    files: str | None = Field(default=None, description="Folder mounted into probes at /probes")
    probes: list[ProbeSpec] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_probe_names(self) -> ReadinessSpec:
        names = [p.name for p in self.probes]
        if len(set(names)) != len(names):
            raise ValueError("probe names must be unique")
        return self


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


class ProjectConfig(_Spec):
    project: ProjectSpec
    checks: list[CheckSpec] = Field(min_length=1)
    tasks: TasksSpec | None = None
    sandbox: SandboxSpec = Field(default_factory=SandboxSpec)
    workers: WorkersSpec = Field(default_factory=WorkersSpec)
    loop: LoopSpec = Field(default_factory=LoopSpec)
    review: ReviewSpec = Field(default_factory=ReviewSpec)
    readiness: ReadinessSpec | None = None
    secrets: SecretsSpec = Field(default_factory=SecretsSpec)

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


def load_config(root: Path) -> ProjectConfig:
    path = root / CONFIG_FILE
    if not path.is_file():
        raise ConfigError(f"no {CONFIG_FILE} in {root}")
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
            lines.append(f"  {where}: {err['msg']}")
        raise ConfigError("\n".join(lines)) from None
