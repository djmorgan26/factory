"""The local stack: Postgres, the LiteLLM model gateway and Grafana's OpenTelemetry backend.

`factory stack up|down|status|smoke` drives `docker compose` with infra/local/compose.yaml.
Model tiers live in infra/local/stack.toml and are rendered into LiteLLM's config on `up`.
Ports, passwords and keys are read back from `docker compose config`, so compose.yaml (plus
the environment and the repo's .env) is the only place they are set.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

REPO = Path(__file__).resolve().parents[2]
STACK_DIR = REPO / "infra" / "local"
COMPOSE_FILE = STACK_DIR / "compose.yaml"
STACK_FILE = STACK_DIR / "stack.toml"
LITELLM_CONFIG = STACK_DIR / "generated" / "litellm.json"
ENV_FILE = REPO / ".env"

# The services and container ports in compose.yaml that the CLI talks to.
GATEWAY, GATEWAY_PORT = "litellm", 4000
TELEMETRY, OTLP_HTTP_PORT, TEMPO_PORT, GRAFANA_PORT = "lgtm", 4318, 3200, 3000
MASTER_KEY_VAR = "LITELLM_MASTER_KEY"
CONFIG_HASH_VAR = "FACTORY_LITELLM_CONFIG_HASH"
SERVICE_NAME = "factory"
EXIT_OK, EXIT_FAIL, EXIT_USAGE = 0, 1, 2


class StackError(Exception):
    """The stack config is invalid or docker compose failed. The message says what to do."""


class _Spec(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Deployment(_Spec):
    tier: str
    model: str = Field(description="LiteLLM model string: provider/model")
    api_key_env: str | None = Field(
        default=None, description="Variable holding the key; left out when it is unset"
    )
    api_base: str | None = None


class SmokeSpec(_Spec):
    tier: str = "fast"
    prompt: str = "Reply with the single word: ok"
    max_tokens: int = Field(default=16, gt=0)
    timeout_s: float = Field(default=120, gt=0)
    trace_wait_s: float = Field(default=30, gt=0)


class StackConfig(_Spec):
    project: str
    ollama_url: str
    wait_timeout_s: int = Field(default=300, gt=0)
    smoke: SmokeSpec = Field(default_factory=SmokeSpec)
    deployments: list[Deployment] = Field(min_length=1)
    litellm: dict[str, Any] = Field(
        default_factory=dict, description="Copied into the LiteLLM config next to model_list"
    )

    @property
    def tiers(self) -> list[str]:
        return list(dict.fromkeys(d.tier for d in self.deployments))

    @model_validator(mode="after")
    def _smoke_tier_exists(self) -> StackConfig:
        if self.smoke.tier not in self.tiers:
            raise ValueError(f"smoke.tier {self.smoke.tier!r} is not one of {self.tiers}")
        return self


def load_stack_config(path: Path = STACK_FILE) -> StackConfig:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise StackError(f"no stack config at {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise StackError(f"{path}: {exc}") from None
    try:
        return StackConfig.model_validate(data)
    except ValidationError as exc:
        lines = [f"{path} is invalid:"]
        for err in exc.errors():
            where = ".".join(str(p) for p in err["loc"]) or "(top level)"
            lines.append(f"  {where}: {err['msg']}")
        raise StackError("\n".join(lines)) from None


# --- LiteLLM config ------------------------------------------------------------------------


def is_available(deployment: Deployment, env: Mapping[str, str]) -> bool:
    return deployment.api_key_env is None or bool(env.get(deployment.api_key_env))


def render_litellm(config: StackConfig, env: Mapping[str, str]) -> dict[str, Any]:
    """LiteLLM's config: one entry per usable deployment, named by its tier.

    Keys are never written out, only `os.environ/NAME` references that LiteLLM resolves.
    """
    model_list = []
    for d in config.deployments:
        if not is_available(d, env):
            continue
        params = {"model": d.model}
        if d.api_key_env:
            params["api_key"] = f"os.environ/{d.api_key_env}"
        if d.api_base:
            params["api_base"] = d.api_base
        model_list.append({"model_name": d.tier, "litellm_params": params})
    return {**config.litellm, "model_list": model_list}


def tier_models(config: StackConfig, rendered: Mapping[str, Any]) -> dict[str, list[str]]:
    """Each configured tier with the models the gateway serves for it (empty: unavailable)."""
    tiers: dict[str, list[str]] = {t: [] for t in config.tiers}
    for entry in rendered.get("model_list", []):
        tiers.setdefault(entry["model_name"], []).append(entry["litellm_params"]["model"])
    return tiers


# --- docker compose ------------------------------------------------------------------------


def compose_command(config: StackConfig, *args: str, env_file: Path = ENV_FILE) -> list[str]:
    cmd = ["docker", "compose", "--project-name", config.project, "--file", str(COMPOSE_FILE)]
    if env_file.is_file():
        cmd += ["--env-file", str(env_file)]
    return [*cmd, *args]


def _run(
    cmd: list[str], *, capture: bool = True, env: Mapping[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            cmd,
            capture_output=capture,
            text=True,
            env={**os.environ, **env} if env else None,
        )
    except FileNotFoundError:
        raise StackError("docker is not installed; run `factory doctor`") from None


def resolved_compose(config: StackConfig) -> dict[str, Any]:
    """compose.yaml with every variable filled in from the environment and .env."""
    proc = _run(compose_command(config, "config", "--format", "json"))
    if proc.returncode != 0:
        raise StackError(f"docker compose config failed: {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def service_env(resolved: Mapping[str, Any], service: str) -> dict[str, str]:
    env = resolved["services"][service].get("environment") or {}
    return {k: v or "" for k, v in env.items()}


def endpoint(resolved: Mapping[str, Any], service: str, target: int) -> str:
    """The host URL for a container port, as published in compose.yaml."""
    for port in resolved["services"][service].get("ports", []):
        if int(port["target"]) == target and port.get("published"):
            return f"http://{port.get('host_ip') or '127.0.0.1'}:{port['published']}"
    raise StackError(f"{service} does not publish port {target} in {COMPOSE_FILE.name}")


def write_litellm_config(config: StackConfig, env: Mapping[str, str]) -> str:
    """Write the rendered config and return its hash."""
    text = json.dumps(render_litellm(config, env), indent=2) + "\n"
    LITELLM_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    LITELLM_CONFIG.write_text(text, encoding="utf-8")
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def up(config: StackConfig) -> int:
    digest = write_litellm_config(config, service_env(resolved_compose(config), GATEWAY))
    args = ["up", "--detach", "--wait", "--wait-timeout", str(config.wait_timeout_s)]
    proc = _run(compose_command(config, *args), capture=False, env={CONFIG_HASH_VAR: digest})
    return proc.returncode


def down(config: StackConfig, volumes: bool = False) -> int:
    args = ["down", "--remove-orphans", *(["--volumes"] if volumes else [])]
    return _run(compose_command(config, *args), capture=False).returncode


@dataclass(frozen=True)
class ServiceStatus:
    service: str
    state: str
    health: str
    ports: str

    @property
    def ok(self) -> bool:
        return self.state == "running" and self.health in ("healthy", "")


def parse_ps(text: str) -> list[dict[str, Any]]:
    """`docker compose ps --format json` prints one object per line, or a list in old versions."""
    text = text.strip()
    if not text:
        return []
    if text.startswith("["):
        return json.loads(text)
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def status(config: StackConfig) -> list[ServiceStatus]:
    resolved = resolved_compose(config)
    proc = _run(compose_command(config, "ps", "--all", "--format", "json"))
    if proc.returncode != 0:
        raise StackError(f"docker compose ps failed: {proc.stderr.strip()}")
    rows = {row["Service"]: row for row in parse_ps(proc.stdout)}
    result = []
    for name in resolved["services"]:
        row = rows.get(name)
        if row is None:
            result.append(ServiceStatus(name, "not created", "", ""))
            continue
        ports = sorted(
            {
                f"{p['URL']}:{p['PublishedPort']}"
                for p in row.get("Publishers") or []
                if p.get("PublishedPort")
            }
        )
        result.append(
            ServiceStatus(name, row.get("State", ""), row.get("Health", ""), ", ".join(ports))
        )
    return result


# --- smoke: one completion and one trace ---------------------------------------------------


@dataclass(frozen=True)
class Step:
    name: str
    status: Literal["pass", "skip", "fail"]
    detail: str


def _request(
    url: str,
    body: object | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: float = 10,
) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, headers={"Accept": "application/json", **(headers or {})}
    )
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    return json.loads(raw) if raw.strip() else {}


def _describe(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        body = exc.read().decode("utf-8", "replace").strip().replace("\n", " ")
        return f"HTTP {exc.code}: {body[:300]}"
    if isinstance(exc, urllib.error.URLError):
        return str(exc.reason)
    return str(exc)


def _attr(key: str, value: str | int) -> dict[str, Any]:
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    return {"key": key, "value": {"stringValue": value}}


def span(
    trace_id: str,
    span_id: str,
    name: str,
    start_ns: int,
    end_ns: int,
    *,
    parent_id: str = "",
    kind: int = 1,
    attributes: Mapping[str, str | int] | None = None,
    error: str = "",
) -> dict[str, Any]:
    """One span in OTLP JSON. Kind 1 is internal, 3 is client; status 1 is ok, 2 is error."""
    return {
        "traceId": trace_id,
        "spanId": span_id,
        "parentSpanId": parent_id,
        "name": name,
        "kind": kind,
        "startTimeUnixNano": str(start_ns),
        "endTimeUnixNano": str(end_ns),
        "attributes": [_attr(k, v) for k, v in (attributes or {}).items()],
        "status": {"code": 2, "message": error} if error else {"code": 1},
    }


def otlp_payload(spans: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "resourceSpans": [
            {
                "resource": {"attributes": [_attr("service.name", SERVICE_NAME)]},
                "scopeSpans": [{"scope": {"name": "factory.stack"}, "spans": spans}],
            }
        ]
    }


def trace_services(trace: Mapping[str, Any]) -> Counter[str]:
    """Span counts by service in a Tempo trace response (v1 `batches` or OTLP `resourceSpans`)."""
    batches = trace.get("batches") or trace.get("resourceSpans")
    if batches is None:
        batches = (trace.get("trace") or {}).get("resourceSpans", [])
    counts: Counter[str] = Counter()
    for batch in batches:
        attrs = (batch.get("resource") or {}).get("attributes", [])
        names = [a["value"].get("stringValue") for a in attrs if a.get("key") == "service.name"]
        scopes = batch.get("scopeSpans") or batch.get("instrumentationLibrarySpans") or []
        counts[names[0] if names else "unknown"] += sum(len(s.get("spans", [])) for s in scopes)
    return counts


def _ollama_reachable(url: str) -> bool:
    try:
        _request(f"{url.rstrip('/')}/api/version", timeout=3)
    except (OSError, ValueError):
        return False
    return True


def _complete(
    config: StackConfig, gateway: str, key: str, traceparent: str
) -> tuple[Step, dict[str, str | int]]:
    tier = config.smoke.tier
    body = {
        "model": tier,
        "messages": [{"role": "user", "content": config.smoke.prompt}],
        "max_tokens": config.smoke.max_tokens,
    }
    headers = {"Authorization": f"Bearer {key}", "traceparent": traceparent}
    attrs: dict[str, str | int] = {
        "gen_ai.operation.name": "chat",
        "gen_ai.request.model": tier,
        "gen_ai.request.max_tokens": config.smoke.max_tokens,
    }
    started = time.monotonic()
    try:
        reply = _request(f"{gateway}/v1/chat/completions", body, headers, config.smoke.timeout_s)
    except (OSError, ValueError) as exc:
        return Step("completion", "fail", f"{tier} tier: {_describe(exc)}"), attrs
    took = time.monotonic() - started
    text = ((reply.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    usage = reply.get("usage") or {}
    attrs["gen_ai.response.model"] = str(reply.get("model", ""))
    attrs["gen_ai.usage.input_tokens"] = int(usage.get("prompt_tokens", 0))
    attrs["gen_ai.usage.output_tokens"] = int(usage.get("completion_tokens", 0))
    detail = f"{tier} tier answered in {took:.1f}s: {text.strip()!r}"
    return Step("completion", "pass", detail), attrs


def smoke(config: StackConfig) -> list[Step]:
    """Send one completion through the gateway inside a trace, then find that trace in Tempo."""
    resolved = resolved_compose(config)
    gateway_env = service_env(resolved, GATEWAY)
    gateway = endpoint(resolved, GATEWAY, GATEWAY_PORT)
    otlp = endpoint(resolved, TELEMETRY, OTLP_HTTP_PORT)
    tempo = endpoint(resolved, TELEMETRY, TEMPO_PORT)
    gateway_service = gateway_env.get("OTEL_SERVICE_NAME", GATEWAY)

    trace_id, root_id, chat_id = secrets.token_hex(16), secrets.token_hex(8), secrets.token_hex(8)
    steps: list[Step] = []
    spans: list[dict[str, Any]] = []
    root_start = time.time_ns()

    tier = config.smoke.tier
    needs_ollama = any(d.model.startswith("ollama") for d in config.deployments if d.tier == tier)
    if needs_ollama and not _ollama_reachable(config.ollama_url):
        steps.append(Step("ollama", "skip", f"not reachable at {config.ollama_url}; start Ollama"))
        steps.append(Step("completion", "skip", f"the {tier} tier needs Ollama"))
    else:
        if needs_ollama:
            steps.append(Step("ollama", "pass", f"reachable at {config.ollama_url}"))
        chat_start = time.time_ns()
        step, attrs = _complete(
            config, gateway, gateway_env.get(MASTER_KEY_VAR, ""), f"00-{trace_id}-{chat_id}-01"
        )
        steps.append(step)
        spans.append(
            span(
                trace_id,
                chat_id,
                f"chat {tier}",
                chat_start,
                time.time_ns(),
                parent_id=root_id,
                kind=3,
                attributes=attrs,
                error=step.detail if step.status == "fail" else "",
            )
        )
    spans.append(
        span(
            trace_id,
            root_id,
            "factory stack smoke",
            root_start,
            time.time_ns(),
            attributes={"factory.stack.project": config.project},
        )
    )

    try:
        _request(f"{otlp}/v1/traces", otlp_payload(spans))
    except (OSError, ValueError) as exc:
        steps.append(Step("trace", "fail", f"OTLP export to {otlp} failed: {_describe(exc)}"))
        return steps

    # Our span is enough to pass; when a completion ran, wait a little for the gateway's too.
    want_gateway = any(s.name == "completion" and s.status == "pass" for s in steps)
    deadline = time.monotonic() + config.smoke.trace_wait_s
    found: Counter[str] = Counter()
    last_error = "not found yet"
    while True:
        try:
            found = trace_services(_request(f"{tempo}/api/traces/{trace_id}"))
        except (OSError, ValueError) as exc:
            last_error = _describe(exc)
        if found[SERVICE_NAME] and (found[gateway_service] or not want_gateway):
            break
        if time.monotonic() >= deadline:
            break
        time.sleep(1)

    if not found[SERVICE_NAME]:
        detail = (
            f"trace {trace_id} not in Tempo after {config.smoke.trace_wait_s:.0f}s: {last_error}"
        )
        steps.append(Step("trace", "fail", detail))
        return steps
    spans_by = ", ".join(f"{n} from {s}" for s, n in sorted(found.items()))
    grafana = endpoint(resolved, TELEMETRY, GRAFANA_PORT)
    steps.append(
        Step("trace", "pass", f"{trace_id} found in Tempo ({spans_by}); browse it in {grafana}")
    )
    return steps


# --- command line --------------------------------------------------------------------------


def _table(rows: list[tuple[str, ...]]) -> str:
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]) - 1)]
    return "\n".join(
        "  " + "  ".join(c.ljust(w) for c, w in zip(r, widths, strict=False)) + "  " + r[-1]
        for r in rows
    )


def _guard(fn: Callable[[argparse.Namespace], int]) -> Callable[[argparse.Namespace], int]:
    def run(args: argparse.Namespace) -> int:
        try:
            return fn(args)
        except StackError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_USAGE

    return run


@_guard
def cmd_up(args: argparse.Namespace) -> int:
    code = up(load_stack_config())
    if code == EXIT_OK:
        print("stack is up; `factory stack status` shows tiers, `factory stack smoke` tests it")
    return EXIT_OK if code == 0 else EXIT_FAIL


@_guard
def cmd_down(args: argparse.Namespace) -> int:
    return EXIT_OK if down(load_stack_config(), volumes=args.volumes) == 0 else EXIT_FAIL


@_guard
def cmd_status(args: argparse.Namespace) -> int:
    config = load_stack_config()
    services = status(config)
    rendered = json.loads(LITELLM_CONFIG.read_text("utf-8")) if LITELLM_CONFIG.is_file() else {}
    tiers = tier_models(config, rendered)
    if args.json:
        print(json.dumps({"services": [asdict(s) for s in services], "tiers": tiers}, indent=2))
    else:
        print(_table([(s.service, s.state, s.health or "-", s.ports) for s in services]))
        if not rendered:
            print("tiers: none yet; run `factory stack up`")
        else:
            print("tiers (as of the last `factory stack up`):")
        for tier, models in tiers.items() if rendered else ():
            keys = sorted({d.api_key_env for d in config.deployments if d.tier == tier} - {None})
            print(f"  {tier:13} {', '.join(models) or 'unavailable; set ' + ' or '.join(keys)}")
    return EXIT_OK if services and all(s.ok for s in services) else EXIT_FAIL


@_guard
def cmd_smoke(args: argparse.Namespace) -> int:
    steps = smoke(load_stack_config())
    if args.json:
        print(json.dumps([asdict(s) for s in steps], indent=2))
    else:
        print(_table([(s.status.upper(), s.name, s.detail) for s in steps]))
    return EXIT_FAIL if any(s.status == "fail" for s in steps) else EXIT_OK


def add_parser(sub: Any) -> None:
    """Register `factory stack` on the CLI's subparsers."""
    stack = sub.add_parser("stack", help="run the local stack: Postgres, LiteLLM and Grafana")
    actions = stack.add_subparsers(dest="stack_command", required=True, metavar="ACTION")
    actions.add_parser(
        "up", help="render the LiteLLM config, start the stack and wait until it is healthy"
    ).set_defaults(func=cmd_up)
    down_cmd = actions.add_parser("down", help="stop the stack; data volumes are kept")
    down_cmd.add_argument("--volumes", action="store_true", help="also delete the data volumes")
    down_cmd.set_defaults(func=cmd_down)
    status_cmd = actions.add_parser("status", help="show each service's health and the tiers")
    status_cmd.add_argument("--json", action="store_true")
    status_cmd.set_defaults(func=cmd_status)
    smoke_cmd = actions.add_parser(
        "smoke", help="send one completion through the gateway and find its trace in Tempo"
    )
    smoke_cmd.add_argument("--json", action="store_true")
    smoke_cmd.set_defaults(func=cmd_smoke)
