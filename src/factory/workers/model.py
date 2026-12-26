"""What every model-driven worker shares: the endpoint, the prompt and the cost."""

from __future__ import annotations

import os
from collections.abc import Sequence
from urllib.parse import urlsplit

from pydantic import SecretStr

from factory.config import ModelSpec
from factory.contracts import Task, Usage
from factory.sandbox.base import ModelDoor
from factory.workers.base import WorkerError

LOOPBACK = {"localhost", "127.0.0.1", "::1"}

INSTRUCTIONS = """\
You are a software engineer working alone on one task in the project in the current folder.
Nobody can answer questions, so decide and finish.

- Read the code you need before changing it. Match its style.
- Make the smallest change that meets every acceptance criterion.
- Run the project's own checks before you finish, and fix what you broke.
- Never weaken or delete a check to make it pass.
- End with one or two sentences saying what you changed.
"""


def api_key(model: ModelSpec) -> SecretStr | None:
    if model.api_key_env is None:
        return None
    value = os.environ.get(model.api_key_env)
    if not value:
        raise WorkerError(f"set {model.api_key_env}: the key for the model at {model.base_url}")
    return SecretStr(value)


def model_door(model: ModelSpec, max_calls: int) -> ModelDoor:
    """The endpoint as the sandbox's proxy reaches it."""
    url = model.container_base_url or model.base_url
    parts = urlsplit(url)
    if parts.hostname in LOOPBACK:  # this machine, seen from a container
        port = f":{parts.port}" if parts.port else ""
        url = parts._replace(netloc=f"host.docker.internal{port}").geturl()
    return ModelDoor(url, api_key(model), max_calls, model.container_network)


def task_prompt(task: Task, feedback: Sequence[str], protected: Sequence[str] = ()) -> str:
    """The same words for every harness, so a comparison measures the harness."""
    lines = [f"# {task.title}", "", task.description.strip(), "", "## Acceptance criteria", ""]
    lines += [f"- {c.id}: {c.text}" for c in task.criteria]
    if protected:
        lines += ["", f"Do not change these files: {', '.join(protected)}"]
    if feedback:
        lines += ["", "## Your last attempt is in place, and this is still wrong", ""]
        lines += [f"- {item}" for item in feedback]
    return "\n".join(lines)


def usage(model: ModelSpec, input_tokens: int, output_tokens: int) -> Usage:
    """Tokens, and what they cost when the config gives prices."""
    cost = None
    if model.usd_per_million_input is not None and model.usd_per_million_output is not None:
        cost = input_tokens * model.usd_per_million_input
        cost = round((cost + output_tokens * model.usd_per_million_output) / 1e6, 6)
    return Usage(input_tokens=input_tokens, output_tokens=output_tokens, cost_usd=cost)
