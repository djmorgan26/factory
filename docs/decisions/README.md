# Decision records

One file per decision that is hard to reverse. Each record says what would make us revisit it, so a redesign is a planned event, not a surprise. Change a decision with a new record that supersedes the old one; never edit history.

| # | Decision | Status |
|---|---|---|
| [0001](0001-record-decisions.md) | Record decisions as short records with a revisit condition | Accepted |
| [0002](0002-swappable-seams.md) | Open standards and small interfaces at every seam | Accepted |
| [0003](0003-languages.md) | Python core; TypeScript for Pi and the control center | Accepted |
| [0004](0004-orchestration.md) | LangGraph for workflows, behind an `Orchestrator` interface | Accepted |
| [0005](0005-workers.md) | Pi and Claude Code as the first two worker adapters | Accepted |
| [0006](0006-model-gateway.md) | LiteLLM is the only door to models; code uses tier names | Accepted |
| [0007](0007-local-first.md) | Everything runs locally in Docker before any paid resource | Accepted |
| [0008](0008-inference-strategy.md) | Who pays for which inference | Accepted |
| [0009](0009-classifiers.md) | Jev-style classifiers for typed decisions | Accepted |
| [0010](0010-requirements.md) | Specs with criterion IDs; tests reference IDs, not issues | Accepted |
| [0011](0011-evidence.md) | A signed evidence manifest for every change | Accepted |
| [0012](0012-observability.md) | OpenTelemetry everywhere; Grafana first, Langfuse later | Accepted |
| [0013](0013-agent-context.md) | AGENTS.md for always-on rules, APM for everything else | Accepted |
| [0014](0014-sandbox.md) | Sandboxes: a copied workspace behind an allowlist proxy | Accepted |
| [0015](0015-infrastructure-and-secrets.md) | Infrastructure as code, applied by CI, on Google Cloud free tiers | Accepted |
| [0016](0016-agent-harnesses.md) | Agent harnesses are swappable, and an eval picks between them | Accepted |
| [0017](0017-readiness-tests.md) | Readiness is proven on a throwaway local Kubernetes cluster | Accepted |
| [0018](0018-tests-and-proof.md) | Tests are tested, and results carry proof | Accepted |
| [0019](0019-more-than-http.md) | Browser, queue, gRPC and WebSocket probes | Accepted |
| [0020](0020-shared-clusters.md) | Without a privileged container: a cluster the team already has | Accepted |

## Template

```markdown
# NNNN. Title

- **Status:** Proposed | Accepted | Superseded by NNNN
- **Date:** YYYY-MM-DD

## Context
What forces the decision.

## Decision
What we do.

## Consequences
What gets easier, what gets harder.

## Revisit when
The condition that reopens this decision.
```
