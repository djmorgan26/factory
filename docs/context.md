# Agent context

What an agent sees decides what it does. This page says where each kind of knowledge lives, so agents get the smallest set of high-signal context the task needs, and the setup stays correct as the project grows and drifts.

## Principles

1. **Code is the source of truth for what.** Layout, commands, dependencies and behavior are read from the code, `factory.toml`, `pyproject.toml`, tests and `--help`. Prose that restates them goes stale, so we do not write it.
2. **Docs hold the why.** Reasons the code cannot show live in [decision records](decisions/), the [North Star](../NORTH_STAR.md) and the [plan](plan.md).
3. **Instructions hold only what an agent would get wrong.** If a capable agent would do it anyway, leave it out. Add a line when an agent makes the same mistake twice, or when a new teammate would need it on day one.
4. **Load just in time.** Always-on context is paid for in every request and dilutes everything else. Prefer what loads on demand: skills, scoped instructions, docs an instruction points to.
5. **Machines enforce, words guide.** A rule that must never break is a check, test or hook. An instruction is a request; a check is a guarantee.
6. **One source per fact.** Primitives are written once in `.apm/` and deployed by APM to every tool. Generated folders are never edited by hand.

## Where things go

The quick test, in order. Stop at the first yes.

1. Would a capable agent do it anyway? **Drop it.**
2. Can code, config or a test say it? **Let it.**
3. Must it happen every time, without judgment? **Hook or check.**
4. Is it a procedure with steps? **Skill.**
5. Does it only matter for some files? **Scoped instruction.**
6. Does it flood the context, or need its own role and tools? **Agent.**
7. Does it need an outside system? **MCP server.**
8. Is it a reason, not a rule? **Decision record.**
9. Still here, and true for every task? **One line in `AGENTS.md`.**

| Kind | Source | Loaded | Example |
|---|---|---|---|
| Always-on instruction | `AGENTS.md` | Every session | "Never push to `main`" |
| Scoped instruction | `.apm/instructions/<name>.instructions.md` with `applyTo` | When matching files are touched | How `infra/**` changes reach the cloud |
| Skill | `.apm/skills/<name>/SKILL.md` | When its description matches the task | Writing an issue or PR |
| Agent | `.apm/agents/<name>.agent.md` | When called, in its own context | A security reviewer |
| Hook | `.apm/hooks/<name>.json` | On its event, every time | Block a push to `main` |
| MCP server | `dependencies.mcp` in `apm.yml` | Tool names always, results on demand | GitHub, a database |
| Shared package | `dependencies.apm` in `apm.yml` | As its primitives | A team's skill set |
| Script or command | `src/factory/`, `factory.toml` | When run | `factory check` |
| Decision record | `docs/decisions/` | When someone reads it | Why LangGraph |

Prompt files (`.prompt.md`) are left out on purpose: some targets do not load them. A task the user starts by name is a skill.

### Skills are harvested, not guessed

A skill holds practice that outlives this repo and that agents may not know from training: Terraform state handling, networking, cloud identity, release hygiene. Write one only after the work it describes has settled; until then, let the agent work it out and keep the code as the record. Keep project-specific names out of skills so they serve any project, and turn stable patterns into templates.

## Budgets

| Item | Budget | Why |
|---|---|---|
| `AGENTS.md` | 60 lines | Loaded in every request. Anthropic advises under 200 lines; we stay far below |
| Skill description | 1 to 1024 characters: what it does, then "Use when" | It is all an agent sees when choosing a skill |
| Skill body | Under 500 lines; detail goes in `references/`, one level deep | Agent Skills specification |
| Number of skills | As few as cover the work; merge overlaps | Every description costs context, and overlapping ones confuse the choice |

`tests/test_agent_context.py` enforces these where a machine can.

## How the setup is managed

[APM](https://microsoft.github.io/apm/) (Agent Package Manager) manages everything except `AGENTS.md`. Why: [decision 0013](decisions/0013-agent-context.md).

- `apm.yml` names the targets (Claude Code, GitHub Copilot, Codex) and any dependencies.
- Write primitives in `.apm/`, then run `uv run apm install`. It deploys them and records each file's hash in `apm.lock.yaml`. Commit all three: the source, the generated files and the lockfile.
  - Skills go to `.claude/skills/` and `.agents/skills/` (Codex and Copilot).
  - Scoped instructions go to `.claude/rules/` and `.github/instructions/`. Codex has no scoped instructions, so it gets these rules only through hooks and checks.
  - Hooks merge into `.claude/settings.json`, `.codex/hooks.json` and `.github/hooks/`, with their scripts copied beside each. Codex runs project hooks only after you trust them with `/hooks`.
- `AGENTS.md` is written by hand, and every target reads it directly (Claude Code since 2.1.277). There is no `CLAUDE.md`, and `apm compile` is not used because it would create one. A `CLAUDE.md` or `CLAUDE.local.md` would make Claude Code ignore `AGENTS.md`, so a test fails if either exists.
- `uv run factory check` runs `apm audit --ci`, which fails when generated files drift from their source or the lockfile, and a test fails on any file in a generated folder that APM did not deploy.

### Hooks guard mistakes, not attacks

Hooks stop an agent from doing by accident what the rules forbid, and say why. Anything a hook cannot parse is allowed, so a broken hook never blocks normal work. The real boundary is server-side: the `main` ruleset and the `production` environment in `infra/gcp/bootstrap`. How to write one: the agent-context skill.

### What stays outside APM

- `AGENTS.md`, written by hand (above).
- **Issue forms and the pull request template** in `.github/`. APM deploys only agent primitives (skills, instructions, agents, prompts, hooks, MCP servers) and has no way to place an arbitrary file; GitHub reads these from fixed paths, and people use them as much as agents. They stay the single source, and the github-workflow skill points to them.
- **Server-side rules**: rulesets, environments and repository settings, as Terraform in `infra/`.
- **Checks**: `factory.toml` and `tests/`, run by `uv run factory check` and CI.

## Keeping it from drifting

- **Checks catch what they can:** APM audit (drift, hidden Unicode), and tests for the skill format, budgets, broken links and dashes.
- **When an agent ignores an instruction twice,** turn it into a check or hook instead of rewording it louder.
- **When a doc restates the code,** delete the doc.
- **Every alignment review prunes:** the [template](alignment-review.md) asks for guidance to cut and sources to re-verify. The [agent-context skill](../.apm/skills/agent-context/SKILL.md) has the steps.

## Sources

Each was read on the date shown. Re-verify at alignment reviews; these move fast.

- Anthropic, [Effective context engineering for AI agents](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents): smallest high-signal context, the right altitude, just-in-time retrieval, subagents with clean context. 2026-12-16.
- Claude Code docs, [Memory](https://code.claude.com/docs/en/memory): reading `AGENTS.md`, what belongs in instructions, the 200-line guidance. 2026-12-16.
- Claude Code docs, [Features overview](https://code.claude.com/docs/en/features-overview): when to reach for instructions, skills, subagents, hooks, MCP and plugins. 2026-12-16.
- Claude, [Steering Claude Code](https://claude.com/resources/articles/steering-claude-code-skills-hooks-rules-subagents-and-more): procedures belong in skills, guarantees belong in hooks. 2026-12-16.
- Microsoft APM, [Write primitives](https://microsoft.github.io/apm/producer/write-primitives/), [How APM works](https://microsoft.github.io/apm/concepts/how-apm-works/) and [Targets matrix](https://microsoft.github.io/apm/reference/targets-matrix/). 2026-12-16.
- Hook payloads and decisions: Claude Code [Hooks](https://code.claude.com/docs/en/hooks), Codex [Hooks](https://developers.openai.com/codex/hooks), GitHub [Copilot hooks configuration](https://docs.github.com/en/copilot/reference/hooks-configuration). 2026-12-16.
- [AGENTS.md](https://agents.md), stewarded by the Agentic AI Foundation: the closest file to the edited code wins. 2026-12-16.
- [Agent Skills specification](https://agentskills.io/specification): skill names, descriptions and size. 2026-12-16.
