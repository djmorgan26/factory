# 0012. OpenTelemetry everywhere; Grafana first, Langfuse later

- **Status:** Accepted
- **Date:** 2026-12-16

## Context
Agents, workflows, checks and apps all need to be traced together, on a laptop first and in a cluster later.

## Decision
Instrument everything with OpenTelemetry, using the GenAI conventions for agent spans, with one trace per work item. Locally, one Grafana all-in-one container stores metrics, logs and traces. Langfuse is added for agent traces when the machine or cluster can afford it. Backends are swapped by exporter config, never by code changes.

## Consequences
One trace tells the whole story of a work item. Grafana's agent-trace views are thinner than Langfuse's until it is added.

## Revisit when
Agent debugging is blocked by missing views in Grafana, or the stack moves to a cluster with room for Langfuse.
