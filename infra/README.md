# Infrastructure

Each folder under `infra/` is one Terraform stack with its own state in the bootstrap's GCS bucket. GitHub Actions plans every stack on pull requests and applies on `main` after approval in the `production` environment.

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
