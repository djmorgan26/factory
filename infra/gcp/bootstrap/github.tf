# Repository settings that CI and the workflow depend on. Existing settings are imported.

import {
  to = github_repository.factory
  id = "factory"
}

# Public on purpose: the factory is built in the open.
#trivy:ignore:GIT-0001
resource "github_repository" "factory" {
  name                        = var.github_repository
  description                 = "software factory"
  visibility                  = "public"
  has_issues                  = true
  has_projects                = true
  has_wiki                    = false
  allow_squash_merge          = true
  allow_merge_commit          = false
  allow_rebase_merge          = false
  allow_auto_merge            = false
  delete_branch_on_merge      = true
  squash_merge_commit_title   = "PR_TITLE"
  squash_merge_commit_message = "PR_BODY"

  lifecycle {
    prevent_destroy = true
  }
}

# Private vulnerability reporting (see SECURITY.md) has no resource in the GitHub
# provider as of 6.13, so it is turned on outside Terraform:
#   gh api -X PUT repos/<owner>/<repo>/private-vulnerability-reporting
# Replace this note with a resource once the provider supports it.
resource "github_repository_vulnerability_alerts" "factory" {
  repository = github_repository.factory.name
  enabled    = true
}

locals {
  issue_labels = {
    bug      = { color = "d73a4a", description = "Something behaves wrongly" }
    feature  = { color = "1d76db", description = "A behavior change someone will want to find later" }
    spike    = { color = "fbca04", description = "A time-boxed question to answer before building" }
    tracking = { color = "5319e7", description = "Parent issue whose sub-issues are the pieces" }
  }
}

import {
  to = github_issue_label.labels["bug"]
  id = "factory:bug"
}

import {
  to = github_issue_label.labels["feature"]
  id = "factory:feature"
}

import {
  to = github_issue_label.labels["spike"]
  id = "factory:spike"
}

import {
  to = github_issue_label.labels["tracking"]
  id = "factory:tracking"
}

resource "github_issue_label" "labels" {
  for_each    = local.issue_labels
  repository  = github_repository.factory.name
  name        = each.key
  color       = each.value.color
  description = each.value.description
}

resource "github_repository_ruleset" "main" {
  name        = "main"
  repository  = github_repository.factory.name
  target      = "branch"
  enforcement = "active"

  conditions {
    ref_name {
      include = ["~DEFAULT_BRANCH"]
      exclude = []
    }
  }

  rules {
    deletion         = true
    non_fast_forward = true

    pull_request {
      required_approving_review_count = 0
    }

    required_status_checks {
      strict_required_status_checks_policy = false
      dynamic "required_check" {
        for_each = var.required_checks
        content {
          context = required_check.value
        }
      }
    }
  }
}

# Applies wait here for approval. An agent may approve a change that costs nothing;
# anything that could cost money waits for the owner.
resource "github_repository_environment" "production" {
  repository  = github_repository.factory.name
  environment = "production"

  reviewers {
    users = var.github_reviewer_ids
  }

  deployment_branch_policy {
    protected_branches     = false
    custom_branch_policies = true
  }
}

resource "github_repository_environment_deployment_policy" "main_only" {
  repository     = github_repository.factory.name
  environment    = github_repository_environment.production.environment
  branch_pattern = "main"
}

resource "github_actions_variable" "ci" {
  for_each = {
    GCP_PROJECT_ID   = google_project.factory.project_id
    GCP_REGION       = var.region
    GCP_WIF_PROVIDER = google_iam_workload_identity_pool_provider.github.name
    GCP_PLAN_SA      = google_service_account.tf_plan.email
    GCP_APPLY_SA     = google_service_account.tf_apply.email
    TF_STATE_BUCKET  = google_storage_bucket.state.name
  }
  repository    = github_repository.factory.name
  variable_name = each.key
  value         = each.value
}

resource "github_repository_dependabot_security_updates" "factory" {
  repository = github_repository.factory.name
  enabled    = true
}

# Every action must be pinned to a full commit SHA.
resource "github_actions_repository_permissions" "factory" {
  repository           = github_repository.factory.name
  enabled              = true
  allowed_actions      = "all"
  sha_pinning_required = true
}
