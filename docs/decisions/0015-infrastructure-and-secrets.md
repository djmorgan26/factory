# 0015. Infrastructure as code, applied by CI, on Google Cloud free tiers

- **Status:** Accepted
- **Date:** 2026-12-16

## Context
The factory needs a secret store, Terraform state and cloud resources set up the way an enterprise would, while spending nothing until free tiers run out. Azure Key Vault has no free tier, and JFrog has no permanent free cloud tier, so its Terraform backend is out for now.

## Decision
- **Google Cloud, one project,** created by the `infra/gcp/bootstrap` stack. Secrets live in Secret Manager; every secret expires within 365 days, enforced by the `factory secrets` commands because a personal account has no organization policy.
- **Terraform state in a GCS bucket** with native locking and versioning, one prefix per stack. Backend settings come from `-backend-config`, so moving state to JFrog later is a config change.
- **CI applies everything.** GitHub Actions signs in with Workload Identity Federation (no keys). `tf-plan` is read-only for pull requests; `tf-apply` can only be used by jobs in the `production` environment, which must be approved. An agent may approve a change that costs nothing; anything that could cost money waits for the owner (policy since 2026-12-16).
- **Bootstrap is break-glass:** it holds IAM and GitHub settings, so it is applied locally by the owner.
- **Cost guard:** a 1 USD budget alerts from the first cent and publishes to Pub/Sub; the `billing-guard` function unlinks billing from the project when spend passes its limit.
- **GitHub settings are code too:** rulesets, the `production` environment, labels and Actions variables live in the bootstrap stack.

The Azure Key Vault version is kept on the `spike/azure-key-vault` branch.

## Consequences
Everything is reproducible and reviewed, and nothing holds a long-lived credential. Bootstrap changes need the owner's machine. Google's free tier is per billing account (6 secret versions, 10,000 reads a month), so secrets must stay few and old versions must be destroyed.

## Revisit when
A free tier is exceeded for a real reason, an enterprise needs Azure or JFrog (the adapters slot in behind the same interfaces), or the project moves under a Google Cloud organization, which allows policy to enforce expiry.
