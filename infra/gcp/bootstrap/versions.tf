terraform {
  required_version = ">= 1.5"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.12"
    }
    github = {
      source  = "integrations/github"
      version = "~> 6.0"
    }
  }

  # Partial config: `terraform init -backend-config=bucket=<state bucket>`.
  # The very first apply runs with local state, then migrates (see README.md).
  backend "gcs" {
    prefix = "gcp/bootstrap"
  }
}

provider "google" {
  region = var.region
}

provider "google" {
  alias                 = "billing"
  region                = var.region
  billing_project       = local.project_id
  user_project_override = true
}

# Token from GITHUB_TOKEN; locally: GITHUB_TOKEN=$(gh auth token).
provider "github" {
  owner = var.github_owner
}
