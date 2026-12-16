# 0008. Who pays for which inference

- **Status:** Accepted
- **Date:** 2026-12-16

## Context
Free models are weak and noisy, a Claude subscription covers ordinary individual use of Claude Code, and the product will eventually run with customers' own credentials.

## Decision
- Building the factory: Claude Code on the owner's subscription.
- Factory worker early on: the Claude Code adapter, used lightly, signed in as the owner.
- Pi worker: LiteLLM with free providers for plumbing, then a capped paid budget from phase 4.
- Fast tier and classifiers: local Ollama models and Jev-style scoring.
- Weakest-model evals: free or local models.
- Customers: their own endpoints and credentials.

The product never offers Claude sign-in inside third-party agents, and never resells or routes Claude usage on a user's behalf. No secrets or customer data go to free tiers that train on prompts.

## Consequences
Near-zero cost early, quality where it matters, and a design that fits enterprise procurement.

## Revisit when
Provider terms or prices change, or free models become good enough for the worker tier.
