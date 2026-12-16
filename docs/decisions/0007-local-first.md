# 0007. Everything runs locally in Docker before any paid resource

- **Status:** Accepted
- **Date:** 2026-12-16

## Context
Cost should stay near zero until the design is proven, and a product others can try must start with one command.

## Decision
Phases 0 to 3 run entirely in Docker Compose on a laptop, in optional groups: `core` (Postgres with pgvector, LiteLLM, API, worker sandbox), `observability` (Grafana all-in-one), `agent-traces` (Langfuse), `k8s` (kind) and `enterprise-sim` (egress proxy, package mirror, Keycloak). A devcontainer makes it identical across operating systems. Paid resources start in phase 4 (capped model budget) and phase 6 (hosted demo).

## Consequences
Free to build, easy for others to try. The owner's 16 GB laptop limits what runs at once: Langfuse and kind are on demand, and heavy load tests wait for CI or the cloud.

## Revisit when
Local resources block progress on a phase gate.
