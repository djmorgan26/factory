---
name: terraform-operations
description: Safe Terraform and OpenTofu practice for state, bootstrapping, imports and CI applies. Use when creating or changing a stack, moving or recovering state, importing existing resources, or reviewing a plan. Not for writing application code.
---

# terraform-operations

## State

- Every stack uses a remote backend with locking, one state per stack. Pass backend settings with `-backend-config` so the backend can change without editing code.
- **Never delete local state until a migration is verified:** the new backend lists the same resources (`terraform state list`) and `terraform plan -detailed-exitcode` exits 0. Chain steps with `&&`, never `;`, so a failure stops the cleanup.
- Secret values never go in Terraform. State stores them in plain text.

## Bootstrapping

The stack that creates the state bucket starts with local state: add a gitignored `backend_override.tf` with `backend "local" {}`, apply, delete the override, then `terraform init -migrate-state -backend-config=...` and verify as above.

## Importing and recovering state

- Rebuild lost state with one `import` block per resource, then plan. The plan must show imports only; read every update and stop at any replacement.
- `import` blocks with `for_each` need Terraform 1.7 or later, and files ending in `_override.tf` cannot hold `import` blocks.
- Provider quirks change import IDs. For example, a Google bucket imported by name alone loses its project and plans a replacement; import it as `project/bucket`. Labels often show as updates right after an import; that is harmless.

## Google Cloud

API calls with user credentials bill a quota project. Set it to a project with billing, for both `gcloud config set billing/quota_project` and `gcloud auth application-default set-quota-project`, or calls fail with misleading billing errors.

## Applying

- Plans run on pull requests with a read-only identity. Applies run in CI on the main branch with a separate identity, after approval, using the exact saved plan.
- CI signs in with federated credentials (OIDC), never stored keys.
- Read the whole plan before approving: any destroy or replace needs a stated reason, and anything that adds cost needs the owner.

## Escalate when

- A plan wants to destroy or replace stateful resources (databases, buckets, key stores).
- State is missing, corrupted or locked by a run that is not active.
