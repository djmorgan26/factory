---
name: agent-context
description: Decides where a piece of agent guidance belongs (AGENTS.md, a scoped instruction, a skill, an agent, a hook, an MCP server, a script or a decision record), then adds, changes or prunes it through APM. Use when editing AGENTS.md or anything in .apm/, when an agent repeats the same mistake, or when instructions feel long, stale or duplicated. Not for product code.
---

# agent-context

`docs/context.md` holds the placement test, budgets and layout, and wins over this file.

## Add or change guidance

1. Run the quick test in `docs/context.md`; pick one home. Extend what already exists before adding a near-duplicate.
2. Write at the source (`AGENTS.md`, `.apm/`), never in generated folders.
3. A rule that must never break becomes a hook, check or test. Words alone are a request.
4. `uv run apm install`, then `uv run factory check`. Commit source, generated files and `apm.lock.yaml` together.

## Writing a hook

- One JSON file in `.apm/hooks/`, scripts in `.apm/hooks/scripts/`, referenced as `./scripts/<name>.py`. APM rewrites the paths per target.
- Run scripts as `uv run --no-project --quiet python ./scripts/<name>.py`: `python3` is missing on Windows, and the standard library keeps start-up near 30 ms.
- Payloads differ: Claude Code and Codex send `tool_input`, Copilot sends `toolName` and `toolArgs` (a JSON string). Deny with exit code 2 and the reason on stderr (Claude Code, Codex) or `{"permissionDecision": "deny", ...}` on stdout (Copilot).
- Fail open: catch every error and exit 0. A broken guard must never block normal work; server-side rules are the real boundary.
- Prove it fires: tests in `tests/test_hooks.py` pipe payloads to the script for each block and for normal commands.

## Prune

Delete what is obvious, restated by code, or no longer true. Move what has a cheaper home (always-on to scoped, words to a check). Re-verify the sources in `docs/context.md` and update their dates.

## Escalate when

- A hook would reach the network, or you would add a third-party APM package or MCP server (a supply chain change).
- Two instructions contradict each other and the right one is unclear.
