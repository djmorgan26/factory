---
name: agent-context
description: Decides where a piece of agent guidance belongs (AGENTS.md, a scoped instruction, a skill, an agent, a hook, an MCP server, a script or a decision record), then adds, changes or prunes it through APM. Use when editing AGENTS.md or anything in .apm/, when an agent repeats the same mistake, or when instructions feel long, stale or duplicated. Not for product code.
---

# agent-context

## Inputs

- The guidance: what an agent should know or do, and the evidence it is needed (a repeated mistake, a procedure pasted more than twice, a rule that broke).
- `docs/context.md`: the placement rules and budgets. Read it first; it wins over this file if they disagree.
- `AGENTS.md`, `apm.yml` and everything under `.apm/`.

## Steps

### Mode 1: add or change guidance

1. Run the quick test in `docs/context.md` and pick one home. Drop the guidance if a capable agent would do it anyway, or if the code, config or `--help` already says it.
2. Search for an existing home: `AGENTS.md`, `.apm/`, `docs/decisions/`. Extend or replace what is there rather than adding a near-duplicate.
3. Write it at the source, never in a generated folder (`.claude/`, `.agents/`, `.github/instructions/`). Make it specific and checkable: "Run `uv run factory check`", not "test your changes".
4. A rule that must never break becomes a check, test or hook as well as (or instead of) words.
5. Deploy and verify: `uv run apm install`, then `uv run factory check`.
6. If the change records a hard-to-reverse choice, add a decision record.

### Mode 2: prune

1. For each line of `AGENTS.md` and each primitive in `.apm/`: delete it if it is obvious, restated by code, or no longer true; move it if a cheaper home fits (always-on to scoped, words to a check).
2. Re-verify each link under "Sources" in `docs/context.md` and update its date.
3. Deploy and verify as in mode 1.

## Done when

- [ ] Each piece of guidance has exactly one source, in the home the quick test picks.
- [ ] `AGENTS.md` and every skill are within the budgets in `docs/context.md`.
- [ ] `uv run factory check` passes, including the `agents` check (`apm audit --ci`).
- [ ] No `CLAUDE.md` or `CLAUDE.local.md` exists.

## Sources of truth

- Placement rules and budgets: `docs/context.md`.
- APM primitives and layout: https://microsoft.github.io/apm/producer/write-primitives/ (last verified 2026-12-16).
- Agent Skills format: https://agentskills.io/specification (last verified 2026-12-16).

## Escalate when

- The guidance needs a hook that runs code on other people's machines or reaches the network.
- Adding a third-party APM package or MCP server (it is a supply chain change).
- Two instructions contradict each other and the right one is unclear.

## Output

The diff, plus one line per change: what moved, added or went away, the home it landed in, and why.
