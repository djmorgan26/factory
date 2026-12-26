"""Docker sandbox: one container per sandbox, behind its own egress proxy.

Layout for each sandbox:

    [sandbox container] --internal network (no route out)-- [egress proxy] -- internet

The sandbox gets a copy of the project (never a mount), no host environment, a
read-only root filesystem, no Linux capabilities, and CPU, memory and process caps.
The proxy lets HTTP(S) out only to the hosts in `SandboxSpec.allow_hosts`. When a worker
needs a model, the proxy also opens a "model door": the sandbox calls it with no key, and
the proxy adds the key and forwards the call.

Behind a corporate proxy that re-signs TLS, set FACTORY_CA_BUNDLE to the certificate file;
image builds and sandboxes then trust it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import threading
import time
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

from factory.config import SandboxSpec
from factory.sandbox.base import ExecResult, SandboxError, SandboxNeeds, workspace_tar

log = logging.getLogger(__name__)

LABEL = "factory.sandbox"
IMAGE_LABEL = "factory.sandbox.image"
CONTEXT = Path(__file__).resolve().parent
IMAGE_INPUTS = ("Dockerfile", "egress_proxy.py")
PROXY_PORT = 3128
MODEL_PORT = 3129
CA_ENV = "FACTORY_CA_BUNDLE"
CA_PATH = "/tmp/factory-ca.pem"
CA_VARS = ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS", "GIT_SSL_CAINFO")
TIMEOUT_EXIT = 124
KILL_GRACE_S = 5


def _docker(
    args: Sequence[str],
    *,
    stdin: bytes | None = None,
    timeout: float = 120,
    check: bool = True,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    try:
        proc = subprocess.run(
            ["docker", *args],
            input=stdin,
            capture_output=True,
            timeout=timeout,
            env={**os.environ, **env} if env else None,
        )
    except subprocess.TimeoutExpired:
        raise SandboxError(f"docker {args[0]} timed out after {timeout}s") from None
    if check and proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise SandboxError(f"docker {' '.join(args[:2])} failed: {detail}")
    return proc


def docker_ready() -> bool:
    """True when a Docker engine that runs Linux containers is reachable."""
    if shutil.which("docker") is None:
        return False
    try:
        proc = _docker(["info", "--format", "{{.OSType}}"], timeout=20, check=False)
    except SandboxError:
        return False
    return proc.returncode == 0 and proc.stdout.strip() == b"linux"


def image_tag(spec: SandboxSpec) -> str:
    digest = hashlib.sha256(spec.base_image.encode())
    for name in IMAGE_INPUTS:
        digest.update((CONTEXT / name).read_bytes())
    return f"{spec.image}:{digest.hexdigest()[:12]}"


def ca_bundle() -> Path | None:
    """The extra certificate authorities this machine's network needs, if any."""
    value = os.environ.get(CA_ENV)
    if not value:
        return None
    path = Path(value).expanduser()
    if not path.is_file():
        raise SandboxError(f"{CA_ENV} points to {path}, which is not a file")
    return path


def _build(tag: str, dockerfile: Path, build_args: dict[str, str]) -> None:
    if _docker(["image", "inspect", tag], check=False).returncode == 0:
        return
    log.info("building sandbox image %s (first use only)", tag)
    args = [arg for k, v in build_args.items() for arg in ("--build-arg", f"{k}={v}")]
    ca = ca_bundle()
    if ca:
        args += ["--secret", f"id=ca,src={ca}"]
    _docker(
        ["build", "--quiet", "--tag", tag, "--label", f"{IMAGE_LABEL}=1", *args]
        + ["--file", str(dockerfile), str(dockerfile.parent)],
        timeout=900,
    )


_BUILD_LOCK = threading.Lock()  # parallel sandboxes build an image once


def ensure_image(spec: SandboxSpec, needs: SandboxNeeds | None = None) -> str:
    """Build the sandbox image, and the worker's layer on top of it, unless they exist."""
    tag = image_tag(spec)
    with _BUILD_LOCK:
        _build(tag, CONTEXT / "Dockerfile", {"BASE_IMAGE": spec.base_image})
        if needs is None or needs.dockerfile is None:
            return tag
        args = {**needs.build_args, "SANDBOX_IMAGE": tag}
        digest = hashlib.sha256(needs.dockerfile.read_bytes())
        digest.update(json.dumps(args, sort_keys=True).encode())
        layered = f"{spec.image}-{needs.dockerfile.parent.name}:{digest.hexdigest()[:12]}"
        _build(layered, needs.dockerfile, args)
        return layered


class DockerSandbox:
    def __init__(
        self,
        name: str,
        proxy: str,
        spec: SandboxSpec,
        model_url: str | None = None,
        baseline: str = "HEAD",
    ) -> None:
        self.name = name
        self.model_url = model_url
        self.baseline = baseline
        self.proxy = proxy
        self.spec = spec

    def exec(
        self, command: Sequence[str], timeout_s: float | None = None, stdin: bytes | None = None
    ) -> ExecResult:
        limit = timeout_s or self.spec.timeout_s
        argv = [
            "docker",
            "exec",
            *(["-i"] if stdin is not None else []),
            self.name,
            "timeout",
            "-k",
            str(KILL_GRACE_S),
            str(limit),
            *command,
        ]
        start = time.monotonic()
        try:
            proc = subprocess.run(
                argv,
                input=stdin,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=limit + KILL_GRACE_S + 30,
            )
            code, raw = proc.returncode, proc.stdout
        except subprocess.TimeoutExpired as exc:
            code, raw = TIMEOUT_EXIT, exc.stdout or b""
        duration = time.monotonic() - start
        timed_out = code == TIMEOUT_EXIT or (code == 137 and duration >= limit)
        return ExecResult(
            command=list(command),
            exit_code=code,
            output=raw.decode("utf-8", "replace"),
            duration_s=round(duration, 3),
            timed_out=timed_out,
        )

    def diff(self) -> str:
        # Against the first commit, so work the agent committed itself still counts.
        diff = f"git add -A && git diff --cached --binary --no-renames {self.baseline}"
        proc = _docker(["exec", self.name, "sh", "-c", diff])
        return proc.stdout.decode("utf-8", "replace")

    def egress_log(self) -> list[dict]:
        proc = _docker(["logs", self.proxy])
        entries = []
        for line in proc.stdout.decode("utf-8", "replace").splitlines():
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "allowed" in entry:
                entries.append(entry)
        return entries


def _hardening(spec: SandboxSpec) -> list[str]:
    return [
        "--init",
        "--read-only",
        "--tmpfs",
        f"/tmp:rw,exec,nosuid,size={spec.tmp_size}",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
    ]


@contextmanager
def open_docker_sandbox(
    source: Path,
    spec: SandboxSpec,
    exclude: Sequence[str] = (),
    needs: SandboxNeeds | None = None,
) -> Iterator[DockerSandbox]:
    if not source.is_dir():
        raise SandboxError(f"not a folder: {source}")
    if not docker_ready():
        raise SandboxError("Docker is not running, or does not run Linux containers")
    needs = needs or SandboxNeeds()
    door = needs.model
    ca = ca_bundle()
    tag = ensure_image(spec, needs)
    sid = uuid.uuid4().hex[:10]
    label = f"{LABEL}={sid}"
    network, proxy, name = f"factory-net-{sid}", f"factory-egress-{sid}", f"factory-sbx-{sid}"
    proxy_url = f"http://{proxy}:{PROXY_PORT}"
    try:
        _docker(["network", "create", "--internal", "--label", label, network])

        allow = [arg for host in spec.allow_hosts for arg in ("--allow", host)]
        if spec.allow_private:
            allow.append("--allow-private")
        secret_env, door_args, model_url = {}, [], None
        if door:
            model_url = f"http://{proxy}:{MODEL_PORT}/v1"
            door_args = ["--model-upstream", door.upstream, "--model-port", str(MODEL_PORT)]
            if door.max_calls:
                door_args += ["--model-max-calls", str(door.max_calls)]
            if door.api_key:  # by name, so the value never shows up in a process list
                secret_env = {"MODEL_API_KEY": door.api_key.get_secret_value()}
        ca_env = [arg for key in CA_VARS for arg in ("--env", f"{key}={CA_PATH}")] if ca else []
        _docker(
            [
                "run",
                "--detach",
                "--name",
                proxy,
                "--label",
                label,
                *_hardening(spec),
                "--memory",
                "128m",
                "--pids-limit",
                "64",
                "--add-host",
                "host.docker.internal:host-gateway",
                *(arg for name_ in secret_env for arg in ("--env", name_)),
                *ca_env,
                ensure_image(spec),
                "python3",
                "/opt/factory/egress_proxy.py",
                "--port",
                str(PROXY_PORT),
                *allow,
                *door_args,
            ],
            env=secret_env,
        )
        _docker(["network", "connect", network, proxy])
        if door and door.network:
            _docker(["network", "connect", door.network, proxy])

        proxy_env = []
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
            proxy_env += ["--env", f"{key}={proxy_url}"]
        for key in ("NO_PROXY", "no_proxy"):
            proxy_env += ["--env", f"{key}=localhost,127.0.0.1,{proxy}"]
        _docker(
            [
                "run",
                "--detach",
                "--name",
                name,
                "--label",
                label,
                "--network",
                network,
                *_hardening(spec),
                "--cpus",
                str(spec.cpus),
                "--memory",
                spec.memory,
                "--memory-swap",
                spec.memory,
                "--pids-limit",
                str(spec.pids),
                "--volume",
                "/work",
                *proxy_env,
                *ca_env,
                tag,
                "sleep",
                "infinity",
            ]
        )

        for container in (proxy, name) if ca else ():
            _docker(
                ["exec", "-i", container, "sh", "-c", f"cat > {CA_PATH}"], stdin=ca.read_bytes()
            )
        _docker(
            ["exec", "-i", name, "tar", "-x", "-C", "/work"],
            stdin=workspace_tar(source, [*spec.exclude, *exclude]),
            timeout=300,
        )
        _docker(
            [
                "exec",
                name,
                "sh",
                "-c",
                "git init -q -b main && git add -A && git -c user.name=factory "
                "-c user.email=factory@localhost commit -q --allow-empty -m baseline",
            ]
        )
        head = _docker(["exec", name, "git", "rev-parse", "HEAD"])
        baseline = head.stdout.decode().strip()
        yield DockerSandbox(name, proxy, spec, model_url, baseline)
    finally:
        remove(f"{LABEL}={sid}")


def remove(label_filter: str = LABEL) -> int:
    """Remove sandbox containers, their volumes and networks. Returns how many."""
    removed = 0
    ids = _docker(["ps", "-aq", "--filter", f"label={label_filter}"], check=False)
    containers = ids.stdout.decode().split()
    if containers:
        _docker(["rm", "--force", "--volumes", *containers], check=False)
        removed += len(containers)
    nets = _docker(["network", "ls", "-q", "--filter", f"label={label_filter}"], check=False)
    networks = nets.stdout.decode().split()
    if networks:
        _docker(["network", "rm", *networks], check=False)
        removed += len(networks)
    return removed
