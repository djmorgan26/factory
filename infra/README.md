# Infrastructure

Each folder under `infra/gcp/` is one Terraform stack with its own state in the bootstrap's GCS bucket. GitHub Actions plans every stack on pull requests and applies on `main` after approval in the `production` environment.

## Local stack

`local/` runs Postgres, the LiteLLM model gateway and Grafana's all-in-one OpenTelemetry backend in Docker Compose, about 1.5 GB in use:

```bash
uv run factory stack up       # renders local/generated/litellm.json from local/stack.toml, waits until healthy
uv run factory stack smoke    # one completion on the fast tier, then finds its trace in Tempo
uv run factory stack status   # health per service and which tiers are available
uv run factory stack down     # add --volumes to delete the data
```

The `fast` tier is Ollama on the host. `worker` and `orchestrator` appear once `GROQ_API_KEY` or `CEREBRAS_API_KEY` is set in the environment or the repo's `.env`; with no keys the stack still starts and those tiers are unavailable. Ports bind to 127.0.0.1 and each can be moved with the variable named in `local/compose.yaml`.

## Bootstrap (break-glass, local only)

`gcp/bootstrap` creates what CI needs to exist first: the project, state bucket, Workload Identity Federation, CI service accounts, the budget and the GitHub repository settings. It changes rarely and only from an owner's machine:

```bash
cd infra/gcp/bootstrap
cp terraform.tfvars.example terraform.tfvars   # billing account, private
export GITHUB_TOKEN=$(gh auth token)
terraform init -backend-config=bucket=$(gh variable get TF_STATE_BUCKET)
terraform plan -out=tfplan && terraform apply tfplan
```

Google API calls bill a quota project, so `gcloud config get billing/quota_project` and the ADC quota project must be the factory project.
