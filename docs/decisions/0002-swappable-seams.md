# 0002. Open standards and small interfaces at every seam

- **Status:** Accepted
- **Date:** 2026-12-16

## Context
Agent SDKs, models and runtimes change every few months. A better one will come along, and enterprise buyers will bring their own.

## Decision
Seams use open standards where they exist: OpenAI-compatible model APIs, MCP, A2A, OpenTelemetry, CloudEvents, Agent Skills, OCI, in-toto. Where none exists (worker, orchestrator, sandbox, classifier, tracker, check), we own a small interface with a conformance test suite. The core never imports a vendor SDK; adapters do, and an architecture test enforces it. A swap is: adapter, conformance suite, bake-off on frozen past tasks, config change.

## Consequences
No dead ends, and the product works with what a customer already runs. Each interface must stay small, and adapters are extra code to maintain.

## Revisit when
An interface needs vendor-specific escape hatches in most calls, which means the abstraction is wrong.
