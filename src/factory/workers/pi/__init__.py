"""Pi: a coding agent that runs whole inside the sandbox and calls its model through the
model door, so it needs no key. Any other command-line agent can follow the same shape:
a Dockerfile layer, a config file that points at `sandbox.model_url`, and its output.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from factory.config import WorkersSpec
from factory.contracts import Task
from factory.sandbox.base import Sandbox, SandboxNeeds
from factory.workers.base import WorkerError, WorkerOutput
from factory.workers.model import INSTRUCTIONS, model_door, task_prompt, usage

AGENT_DIR = "/tmp/pi"
CLI = "/opt/pi/@earendil-works/pi-coding-agent"


class Options(BaseModel):
    """`[workers.options.pi]` in factory.toml."""

    model_config = ConfigDict(extra="forbid")

    version: str = Field(default="1.12.0", description="Release of @earendil-works/pi-coding-agent")
    node_image: str = "node:24.24.0-trixie-slim"
    thinking: str = Field(default="off", description="Pi's --thinking level")


def create(spec: WorkersSpec) -> PiWorker:
    return PiWorker(spec, Options.model_validate(spec.options.get("pi", {})))


class PiWorker:
    name = "pi"

    def __init__(self, spec: WorkersSpec, options: Options) -> None:
        self.spec, self.options = spec, options
        self.needs = SandboxNeeds(
            dockerfile=Path(__file__).with_name("Dockerfile"),
            build_args={"NODE_IMAGE": options.node_image, "PI_VERSION": options.version},
            model=model_door(spec.model, spec.max_model_calls),
        )

    def run(
        self, task: Task, sandbox: Sandbox, timeout_s: float, feedback: Sequence[str] = ()
    ) -> WorkerOutput:
        if sandbox.model_url is None:
            raise WorkerError("this sandbox was opened without the model Pi needs")
        model = self.spec.model
        config = {
            "providers": {
                "gateway": {
                    "baseUrl": sandbox.model_url,
                    "api": "openai-completions",
                    "apiKey": "added-outside-the-sandbox",
                    "models": [
                        {
                            "id": model.name,
                            "contextWindow": model.context_window,
                            "maxTokens": model.max_output_tokens,
                        }
                    ],
                }
            }
        }
        script = f"mkdir -p {AGENT_DIR} && cat > {AGENT_DIR}/models.json"
        setup = sandbox.exec(["sh", "-c", script], stdin=json.dumps(config).encode())
        entry = sandbox.exec(["node", "-p", f"Object.values(require('{CLI}/package.json').bin)[0]"])
        if not setup.ok or not entry.ok:
            raise WorkerError(f"could not set Pi up: {(setup.output + entry.output).strip()}")
        result = sandbox.exec(
            [
                "env",
                f"PI_CODING_AGENT_DIR={AGENT_DIR}",
                "PI_OFFLINE=1",
                "node",
                f"{CLI}/{entry.output.strip()}",
                *("--mode", "json", "--print", "--no-session", "--no-extensions", "--no-mcp"),
                *("--provider", "gateway", "--model", model.name),
                *("--thinking", self.options.thinking),
                *("--append-system-prompt", INSTRUCTIONS),
                "--",
                task_prompt(task, feedback),
            ],
            timeout_s=timeout_s,
        )
        text, error, tokens = read_events(result.output)
        used = usage(model, *tokens)
        if result.timed_out:
            return WorkerOutput("timeout", f"ran out of time after {timeout_s:.0f}s", usage=used)
        if error or not result.ok:
            detail = error or "\n".join(result.output.strip().splitlines()[-3:])
            return WorkerOutput("failed", detail[:500], usage=used)
        return WorkerOutput("done", text or "finished without a summary", usage=used)


def read_events(output: str) -> tuple[str, str | None, tuple[int, int]]:
    """The last assistant text, the last call's error if it failed, and total tokens."""
    text, error, tokens_in, tokens_out = "", None, 0, 0
    for line in output.split("\n"):
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue  # stderr shares the stream
        if not isinstance(event, dict) or event.get("type") != "message_end":
            continue
        message = event.get("message") or {}
        if message.get("role") != "assistant":
            continue
        used = message.get("usage") or {}
        tokens_in += sum(used.get(k) or 0 for k in ("input", "cacheRead", "cacheWrite"))
        tokens_out += used.get("output") or 0
        parts = [c.get("text", "") for c in message.get("content") or [] if c.get("type") == "text"]
        text = "".join(parts).strip() or text
        failed = message.get("stopReason") == "error"
        error = (message.get("errorMessage") or "the model call failed") if failed else None
    return text, error, (tokens_in, tokens_out)
