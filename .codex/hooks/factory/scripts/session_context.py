"""SessionStart hook: tell the agent which CLIs this machine has.

Runs `uv run factory doctor` and returns its output as session context, in the
shape each harness reads. Prints nothing if doctor cannot run.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

HEADER = (
    "CLIs on this machine (`uv run factory doctor`). Use them and `--help` instead of "
    "guessing, and always pass the target explicitly (`--project`, `--repo`)."
)


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        payload = {}
    try:
        proc = subprocess.run(
            ["uv", "run", "--quiet", "factory", "doctor"],
            cwd=payload.get("cwd") or os.getcwd(),
            capture_output=True,
            text=True,
            timeout=25,
        )
    except (OSError, subprocess.TimeoutExpired):
        return 0
    if not proc.stdout.strip():
        return 0
    context = f"{HEADER}\n{proc.stdout.rstrip()}"
    if "sessionId" in payload:  # Copilot reads only JSON additionalContext
        print(json.dumps({"additionalContext": context}))
    else:  # Claude Code and Codex add plain stdout to the context
        print(context)
    return 0


if __name__ == "__main__":
    sys.exit(main())
