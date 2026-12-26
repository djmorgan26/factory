"""A stand-in model: an OpenAI-compatible server that follows a script instead of thinking.

A real agent harness talks to it as it would to any model, so the whole path (harness,
sandbox, model door, tools, checks, records) runs for free and the same way every time.
It proves the plumbing and says nothing about quality.

A script is a list of shell commands for one task, found by the task's title in the
prompt. Each call answers with the next command, through whichever shell tool the
harness offers, and then with a closing sentence.
"""

from __future__ import annotations

import base64
import json
import secrets
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SHELL_TOOLS = ("execute", "bash", "shell")
DONE = "Followed the script to its end."


def write_file(path: str, content: str) -> str:
    """A shell command that writes a file, whatever it contains."""
    encoded = base64.b64encode(content.encode()).decode()
    return f'mkdir -p "$(dirname {path})" && echo {encoded} | base64 -d > {path}'


def overlay(folder: Path) -> list[str]:
    """Commands that write every file in a folder, such as a task's known-good fix."""
    files = sorted(p for p in folder.rglob("*") if p.is_file())
    return [
        write_file(p.relative_to(folder).as_posix(), p.read_text(encoding="utf-8")) for p in files
    ]


def _text(message: dict) -> str:
    content = message.get("content") or ""
    if isinstance(content, str):
        return content
    return "\n".join(part.get("text", "") for part in content if isinstance(part, dict))


def reply(request: dict, scripts: Mapping[str, Sequence[str]]) -> dict:
    """The next assistant message for a chat completion request."""
    messages = request.get("messages", [])
    prompt = "\n".join(_text(m) for m in messages if m.get("role") == "user")
    script = next((s for title, s in scripts.items() if f"# {title}\n" in prompt), None)
    if script is None:
        return {"role": "assistant", "content": "No script matches this task."}
    step = sum(m.get("role") == "tool" for m in messages)
    if step >= len(script):
        return {"role": "assistant", "content": DONE}
    offered = {t["function"]["name"] for t in request.get("tools", []) if "function" in t}
    tool = next((name for name in SHELL_TOOLS if name in offered), None)
    if tool is None:
        return {"role": "assistant", "content": f"No shell tool among: {sorted(offered)}"}
    call = {"name": tool, "arguments": json.dumps({"command": script[step]})}
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [{"id": f"call_{step}", "type": "function", "function": call}],
    }


class _Handler(BaseHTTPRequestHandler):
    server: _Server

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.headers.get("Authorization") != f"Bearer {self.server.key}":
            return self._send(401, "application/json", b'{"error": {"message": "bad key"}}')
        request = json.loads(body)
        message = reply(request, self.server.scripts)
        self.server.count(request)
        reason = "tool_calls" if message.get("tool_calls") else "stop"
        used = {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}
        base = {"id": "scripted", "created": 0, "model": request.get("model", "scripted")}
        if not request.get("stream"):
            choice = {"index": 0, "message": message, "finish_reason": reason}
            answer = {**base, "object": "chat.completion", "choices": [choice], "usage": used}
            return self._send(200, "application/json", json.dumps(answer).encode())
        if message.get("tool_calls"):
            message["tool_calls"][0]["index"] = 0
        base["object"] = "chat.completion.chunk"
        chunks = [
            {**base, "choices": [{"index": 0, "delta": message, "finish_reason": None}]},
            {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": reason}]},
            {**base, "choices": [], "usage": used},
        ]
        events = [f"data: {json.dumps(c)}\n\n" for c in chunks] + ["data: [DONE]\n\n"]
        return self._send(200, "text/event-stream", "".join(events).encode())

    def _send(self, status: int, kind: str, data: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args) -> None:
        pass


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, scripts: Mapping[str, Sequence[str]]) -> None:
        # Every interface, so sandboxes can reach it; the key is random and lives as long.
        super().__init__(("0.0.0.0", 0), _Handler)
        self.scripts, self.key = scripts, secrets.token_urlsafe(24)
        self.requests: list[dict] = []  # what the harness really sent, for tests to read
        self._lock = threading.Lock()

    def count(self, request: dict) -> None:
        with self._lock:
            self.requests.append(request)

    @property
    def calls(self) -> int:
        return len(self.requests)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/v1"


@contextmanager
def scripted_model(scripts: Mapping[str, Sequence[str]]) -> Iterator[_Server]:
    """Serve scripts (task title to commands) until the block ends."""
    server = _Server(scripts)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
