# 0009. Jev-style classifiers for typed decisions

- **Status:** Accepted
- **Date:** 2026-12-16

## Context
The factory makes many small decisions with a fixed set of answers: test depth, model tier, escalation, stuck runs, triage, duplicates, data classification. Generating text for these is slow and gives no confidence.

## Decision
Decisions go rules first, then a Jev-style classifier, then an LLM. A Jev-style classifier scores the allowed answers instead of generating text and returns an answer with a confidence; below a configured threshold, the decision falls back. Engines sit behind a `Classifier` interface: a logprob adapter over Ollama or LiteLLM, a local Simple Jev server, and the hosted Jev API for customers who want it. Every classifier has a labeled eval set; engines are compared on accuracy, calibration and speed.

A first check on the owner's laptop (qwen3 4B instruct through Ollama 0.40, six commit messages) answered 6 of 6 correctly at about 0.09 s per decision with logprob scoring, against 0.17 s for plain generation and 37 s for the reasoning model. Confidence was 1.0 on every case, so calibration needs harder, labeled data before thresholds mean anything.

## Consequences
Fast, cheap, auditable decisions with a built-in reason to escalate. Labeled data has to be collected and kept.

## Revisit when
Calibration on real labeled data is poor for every engine, or a hosted engine is clearly better per dollar.
