# 0005. Pi and Claude Code as the first two worker adapters

- **Status:** Accepted, changed by [0016](0016-agent-harnesses.md): Deep Agents and Pi come first
- **Date:** 2026-12-16

## Context
The worker is the part most likely to be replaced. Proving the seam early is cheaper than retrofitting it.

## Decision
Build the `Worker` interface (task in, result and handoff note out) with two adapters in phase 1: Pi, reaching models through LiteLLM, and Claude Code, running the unmodified binary with the user's own sign-in. The same task must pass on both.

## Consequences
The seam is real from day one. Claude Code gives strong results while the loop is tuned; Pi proves the open, bring-your-own-model path enterprises need.

## Revisit when
Another SDK beats both in a bake-off, or a provider's terms change what an adapter may do.
