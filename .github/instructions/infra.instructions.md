---
description: How infrastructure changes reach the cloud
applyTo: "infra/**"
---

- Changes reach the cloud through a pull request: CI plans it, and `main` applies after a person approves the `production` environment. Agents plan; they never apply or approve.
- `infra/gcp/bootstrap` is break-glass, applied from the owner's machine ([infra/README.md](../../infra/README.md)).
- The terraform-operations skill covers state, imports and bootstrapping.
