---
description: How infrastructure changes reach the cloud
applyTo: "infra/**"
---

- Changes reach the cloud through a pull request: CI plans it, and `main` applies once the `production` environment is approved. Agents never apply locally (a hook blocks it).
- An agent may approve `production` only when the plan costs nothing: no new or larger billable resource. Otherwise the owner approves.
- `infra/gcp/bootstrap` is break-glass, applied from the owner's machine ([infra/README.md](../../infra/README.md)).
