# 0006. LiteLLM is the only door to models; code uses tier names

- **Status:** Accepted
- **Date:** 2026-12-16

## Context
Models change constantly, cost must be capped, and enterprises approve specific endpoints per data classification.

## Decision
Every model call from the factory goes through LiteLLM. Code asks for a tier (`orchestrator`, `worker`, `fast`), never a model name; LiteLLM config maps tiers to models, with fallbacks, budgets per project and run, and guardrails. Exception: the Claude Code worker uses its own sign-in, as the terms require.

## Consequences
Models change by config. One place for spend, limits and logs. One more service to run.

## Revisit when
LiteLLM cannot support a required provider or policy, or its overhead shows up in latency.
