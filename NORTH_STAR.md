# North Star

The one page every plan, review and decision in this repo is graded against. People own it and change it only by pull request, with the reason written in the change log at the bottom.

## Mission

Build a software factory that turns clear intent into verified, running software, where every change ships with the evidence that proves it, so a small team (or one person) can deliver work an enterprise would trust.

## Who it is for

1. **Now:** the owner, building real projects with it every week.
2. **Next:** other engineers who clone it and get value on day one without the owner's help.
3. **Later:** enterprises that buy it, or pay for help setting it up, inside locked-down networks.

## Goals

Each goal has a metric. The alignment review grades each one from 0 (no progress) to 3 (met) with evidence.

| # | Goal | Metric |
|---|---|---|
| G1 | **Trustworthy output.** Merged changes work and are proven. | Share of agent PRs merged without rework; bugs found after merge per 10 PRs |
| G2 | **Fast loop.** Intent becomes a reviewed PR quickly. | Median time from a ready issue to a PR waiting for review |
| G3 | **Cheap to run.** Cost stays visible and low. | Model and infra cost per merged PR |
| G4 | **Anyone can use it.** Someone else succeeds without the owner. | Minutes from `git clone` to a first verified run, measured on a clean machine |
| G5 | **Enterprise ready.** It works behind a proxy, with a private registry and corporate identity. | The `enterprise-sim` profile passes the full loop |
| G6 | **Swappable parts.** No component is a dead end. | Every core interface has at least two working adapters and a conformance suite |

## Non-goals

- Replacing human approval of merges, or of promotion to stage and production.
- Building our own model, agent loop, workflow engine or observability backend when a good open one exists.
- Supporting every tool on day one. Integrations arrive as packs, when a real project needs them.
- Anything tied to one employer's internal process. Organization specifics are configuration.

## Principles

1. **Open standards at every seam:** OpenAI-compatible model APIs, MCP, A2A, OpenTelemetry, CloudEvents, Agent Skills, OCI, in-toto.
2. **Deterministic core, agents at the edges.** Git, lint, tests and deploys are fixed steps. Agents do judgment.
3. **The maker never grades its own work.** Review and verification run in a fresh context, with a different model where possible.
4. **Everything changes through a PR,** including skills, prompts, memories, policy and the harness.
5. **Nothing that can change is hardcoded.** One typed config schema, layered by profile and environment.
6. **One artifact everywhere.** The same image, chart and config schema from a laptop to production.
7. **Few, deep parts with plain names.** A new skill, service or dependency must earn its place.
8. **Rework is expected.** Make it cheap, deliberate and visible, never accidental.

## Current phase

**Phase 0: Foundations.** See [docs/plan.md](docs/plan.md#7-phases).

**Gate to leave it:** `factory doctor` passes on macOS, Linux and Windows; the local core stack starts with one command; a fake run produces a trace and a run record.

## Change log

| Date | Change | Why |
|---|---|---|
| 2026-12-16 | First version | Written from the December 2026 design sessions |
