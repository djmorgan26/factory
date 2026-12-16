# 0011. A signed evidence manifest for every change

- **Status:** Accepted
- **Date:** 2026-12-16

## Context
Trust is the product. Reviewers, auditors and governance gates need proof, not claims.

## Decision
Every change produces an evidence manifest: criteria and results, which checks ran and why, scans and SBOM, trace IDs, agent, model and skill versions, approvals, and file hashes. It is signed as an in-toto attestation, builds carry SLSA provenance, and manifests are stored immutably. Releases roll up their changes' manifests.

## Consequences
Governance reuses evidence instead of recreating it, and outside tools can verify it. Every check must emit structured results.

## Revisit when
A clearly better open attestation standard becomes common.
