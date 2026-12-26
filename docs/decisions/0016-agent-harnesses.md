# 0016. Agent harnesses are swappable, and an eval picks between them

- **Status:** Accepted
- **Date:** 2026-12-26
- **Changes:** [0005](0005-workers.md): Deep Agents joins Pi, and both come before Claude Code

## Context
There are many good agent harnesses and none stays best. Two shapes exist: the loop runs outside the sandbox and only its tools go in (Deep Agents), or the whole agent runs inside (Pi, Claude Code, most command-line agents). An interface that fits only one shape would lock us in.

## Decision
- **One `Worker` interface for both shapes.** It takes a task, a sandbox, a time limit and the last round's failures. A worker says what its sandbox needs: an extra image layer, or a door to a model.
- **Two adapters now:** Deep Agents and Pi. `[workers] adapter` picks one, and nothing else changes. Both pass the same conformance suite, running for real against a scripted model, so it costs nothing.
- **Keys stay outside.** An agent inside the sandbox calls its model through the egress proxy, which adds the key, allows only the model API and counts calls.
- **What decides is ours, not the harness's.** Rounds, budgets, protected files, checks and review live in `factory.loop` as plain code, so they hold for every harness.
- **`factory eval` chooses.** The same tasks, words, limits and hidden tests for each harness; the report has pass rate with its 95% range, rounds, time, tokens and cost.

### What a company needs from agents, and where it lives here
The list follows LangChain's [Building Persistent Agents](https://www.langchain.com/blog/building-persistent-agents). Its open-source harness gives us the first group. The hosted LangSmith parts are paid, so each maps to a part of the factory.

| Need | Where | State |
|---|---|---|
| File and shell tools, subagents with their own context | Deep Agents, over our sandbox | Used |
| Long work: summarizing, moving big results out of context | Deep Agents, sized by `context_window` | Used |
| Skills loaded on demand, AGENTS.md as memory | Deep Agents, read from the project | Used |
| Call limits and retries | Deep Agents, plus the model door for agents inside the sandbox | Used |
| Agent loop kept apart from the code it runs | Our sandbox behind the Deep Agents backend interface | Used |
| Credentials added outside the sandbox, egress denied by default | Egress proxy and model door | Used |
| Checks the agent cannot skip | `factory.loop` in a fresh sandbox | Used |
| Offline evals, records of what each run did | `factory eval`, run records and in-toto evidence | Used |
| Spend caps | `[loop]` budgets per run now, LiteLLM budgets per project later | Part |
| Memory that improves over runs | Reviewed changes to skills and AGENTS.md | Phase 4 |
| Schedules, queues, durable and always-on runs | LangGraph and the event bus | Phases 3, 5 and 6 |
| Chat channels, approvals, agent registry and identity, kill switch | Control center, tracker adapter, policy | Phases 3 and 6 |
| Traces and online evals | OpenTelemetry to our own backend | Phase 3 |

## Consequences
A new harness is one module and a line in the conformance suite. Deep Agents brings many dependencies, so it is an optional extra. Its shell commands go through the sandbox like any other, so its own permission rules are not relied on. A comparison means something only with a real model and enough repeats; the scripted mode proves the plumbing and says so.

## Revisit when
A harness fits neither shape, or one wins by enough, for long enough, that keeping the others costs more than it saves.
