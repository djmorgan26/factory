# 0010. Specs with criterion IDs; tests reference IDs, not issues

- **Status:** Accepted
- **Date:** 2026-12-16

## Context
Requirements will change and will start out ambiguous. A link from each requirement to the tests that prove it must not mean rewriting hundreds of tests for one small change.

## Decision
Each feature is a spec in Git with criteria that have stable IDs (for example `AUTH-3.2`), each naming its check, environment and level. Open questions block ready; assumptions carry an owner and an expiry. Tests tag the criterion IDs they prove and read thresholds and examples from the spec. Acceptance tests use a thin driver layer and test behavior at boundaries. The traceability map is generated, never maintained by hand. A requirement change is a spec PR, and an impact step plans only the work tagged with the changed IDs.

## Consequences
Small requirement changes stay small. Authors must write provable criteria, which the definition-of-ready check enforces.

## Revisit when
Impact analysis misses affected work in practice, or spec upkeep costs more than it saves.
