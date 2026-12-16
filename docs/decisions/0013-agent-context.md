# 0013. AGENTS.md for always-on rules, APM for everything else

- **Status:** Accepted
- **Date:** 2026-12-16

## Context
Each agent tool reads guidance from its own places: `CLAUDE.md`, `.claude/skills/`, `.github/instructions/`, `.agents/skills/`, `.cursor/rules/`. Copying by hand drifts, and the factory has to work with whichever tools a customer uses. Always-on context is paid for in every request, and adherence drops as it grows.

## Decision
`AGENTS.md` is the only always-on instruction file. It is written by hand and kept short; every supported tool reads it directly, including Claude Code since 2.1.277, so there is no `CLAUDE.md`.

Every other primitive (skills, scoped instructions, agents, hooks, MCP servers, shared packages) is authored once in `.apm/` or `apm.yml` and deployed by [Microsoft APM](https://microsoft.github.io/apm/) to Claude Code, GitHub Copilot and Codex. APM is a pinned dev dependency, so `uv sync` installs it. Generated files and `apm.lock.yaml` are committed, and `apm audit --ci` runs inside `factory check` to fail on drift. `apm compile` is not used, because it would generate a `CLAUDE.md`.

The rules for what goes where are in [docs/context.md](../context.md).

## Consequences
One source per fact, and supporting a new tool is a line in `targets`. Drift between source and generated files fails CI. Skills can later be shared with customers as APM packages. APM is young (0.x) and adds about 60 packages to the dev environment, and generated folders appear in diffs (marked `linguist-generated`).

## Revisit when
APM breaks a target or stalls, a supported tool stops reading `AGENTS.md`, or we need per-tool guidance that APM cannot express.
