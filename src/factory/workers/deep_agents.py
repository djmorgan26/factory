"""Deep Agents (LangChain): the agent loop runs here, and only its tools enter the sandbox.

Splitting the loop from the sandbox keeps the model key and the agent's state out of
reach of code the agent wrote. What this adapter uses from Deep Agents, rather than
building it again: file and shell tools over our sandbox, planning, a subagent with its
own context, summarization and offloading when context grows, skills loaded on demand,
AGENTS.md as memory, file permissions, call limits and retries.

Install with `uv sync --extra deepagents`.
"""

from __future__ import annotations

import base64
import time
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field

from factory.config import WorkersSpec
from factory.contracts import Task
from factory.sandbox.base import Sandbox, SandboxNeeds
from factory.workers.base import WorkerError, WorkerOutput
from factory.workers.model import INSTRUCTIONS, api_key, task_prompt, usage

WORKDIR = "/work"


class Options(BaseModel):
    """`[workers.options.deepagents]` in factory.toml."""

    model_config = ConfigDict(extra="forbid")

    skills: list[str] = Field(
        default=[".agents/skills"], description="Skill folders in the project, if they exist"
    )
    memory: list[str] = Field(
        default=["AGENTS.md"], description="Always-loaded notes in the project, if they exist"
    )
    model_retries: int = Field(default=2, ge=0)


class OutOfTime(Exception):
    pass


def create(spec: WorkersSpec) -> DeepAgentsWorker:
    return DeepAgentsWorker(spec, Options.model_validate(spec.options.get("deepagents", {})))


class DeepAgentsWorker:
    name = "deepagents"
    needs = SandboxNeeds()  # the loop is outside, so the sandbox needs nothing extra

    def __init__(self, spec: WorkersSpec, options: Options) -> None:
        try:
            import deepagents  # noqa: F401
            import langchain_openai  # noqa: F401
        except ImportError:
            raise WorkerError("Deep Agents is not installed: uv sync --extra deepagents") from None
        self.spec, self.options, self.key = spec, options, api_key(spec.model)

    def run(
        self, task: Task, sandbox: Sandbox, timeout_s: float, feedback: Sequence[str] = ()
    ) -> WorkerOutput:
        from langchain.agents.middleware import ModelCallLimitMiddleware
        from langchain.agents.middleware.model_call_limit import ModelCallLimitExceededError
        from langchain_core.callbacks import UsageMetadataCallbackHandler

        deadline = time.monotonic() + timeout_s
        counter = UsageMetadataCallbackHandler()  # counts subagents too

        def output(status, summary: str) -> WorkerOutput:
            totals = counter.usage_metadata.values()
            tokens = [sum(u[k] for u in totals) for k in ("input_tokens", "output_tokens")]
            return WorkerOutput(status, summary, usage=usage(self.spec.model, *tokens))

        agent = self._agent(
            sandbox,
            deadline,
            ModelCallLimitMiddleware(run_limit=self.spec.max_model_calls, exit_behavior="error"),
        )
        prompt = {"messages": [{"role": "user", "content": task_prompt(task, feedback)}]}
        # Every model call is a few graph steps; the call limit is the one that counts.
        config = {"callbacks": [counter], "recursion_limit": self.spec.max_model_calls * 20}
        last = None
        try:
            for state in agent.stream(prompt, config, stream_mode="values"):
                last = state["messages"][-1]
                if time.monotonic() >= deadline:
                    raise OutOfTime
        except OutOfTime:
            return output("timeout", f"ran out of time after {timeout_s:.0f}s")
        except ModelCallLimitExceededError:
            limit = self.spec.max_model_calls
            return output("failed", f"used all {limit} model calls without finishing")
        except Exception:
            if time.monotonic() >= deadline:  # the last call was cut short by the limit
                return output("timeout", f"ran out of time after {timeout_s:.0f}s")
            raise
        return output("done", (last.text if last else "").strip() or "finished without a summary")

    def _agent(self, sandbox: Sandbox, deadline: float, limit):
        from deepagents import create_deep_agent
        from langchain_openai import ChatOpenAI

        model = self.spec.model
        left = max(1.0, deadline - time.monotonic())
        chat = ChatOpenAI(
            model=model.name,
            base_url=model.base_url,
            api_key=self.key or "none",
            use_responses_api=False,  # the gateway contract is chat completions
            max_tokens=model.max_output_tokens,
            timeout=min(model.timeout_s, left),
            max_retries=self.options.model_retries,
            profile={"max_input_tokens": model.context_window},  # when to summarize
        )
        paths = [*self.options.skills, *self.options.memory]
        found = sandbox.exec(["ls", "-d", *paths]).output.split() if paths else []
        return create_deep_agent(
            chat,
            system_prompt=f"{INSTRUCTIONS}\nThe project is in {WORKDIR}. Use absolute paths.",
            backend=_backend(sandbox, deadline),
            skills=[f"{WORKDIR}/{p}/" for p in self.options.skills if p in found] or None,
            memory=[f"{WORKDIR}/{p}" for p in self.options.memory if p in found] or None,
            middleware=[limit],
        )


def _backend(sandbox: Sandbox, deadline: float):
    """Our sandbox as a Deep Agents backend. Its file tools are built on these three calls."""
    from deepagents.backends.protocol import (
        ExecuteResponse,
        FileDownloadResponse,
        FileUploadResponse,
    )
    from deepagents.backends.sandbox import BaseSandbox

    class Backend(BaseSandbox):
        @property
        def id(self) -> str:
            return sandbox.name

        def _run(self, command: list[str], timeout: float | None = None, stdin=None):
            left = deadline - time.monotonic()
            if left <= 0:
                raise OutOfTime
            result = sandbox.exec(command, timeout_s=min(timeout or left, left), stdin=stdin)
            if result.timed_out and time.monotonic() >= deadline - 1:
                raise OutOfTime
            return result

        def execute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
            result = self._run(["sh", "-c", command], timeout)
            note = f"\n(stopped after {result.duration_s:.0f}s)" if result.timed_out else ""
            return ExecuteResponse(output=result.output + note, exit_code=result.exit_code)

        def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
            script = 'mkdir -p "$(dirname "$1")" && cat > "$1"'
            done = [(p, self._run(["sh", "-c", script, "write", p], stdin=c)) for p, c in files]
            return [FileUploadResponse(p, None if r.ok else r.output.strip()) for p, r in done]

        def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
            found = []
            for path in paths:
                result = self._run(["base64", "-w0", path])
                if result.ok:
                    found.append(FileDownloadResponse(path, base64.b64decode(result.output)))
                else:
                    found.append(FileDownloadResponse(path, error="file_not_found"))
            return found

    return Backend()
