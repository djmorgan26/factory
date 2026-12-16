# GitHub Actions signs in with OIDC; no keys exist anywhere.
resource "google_iam_workload_identity_pool" "github" {
  project                   = google_project.factory.project_id
  workload_identity_pool_id = "github"
  display_name              = "GitHub Actions"
  depends_on                = [google_project_service.services]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  project                            = google_project.factory.project_id
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-actions"
  display_name                       = "GitHub Actions"
  attribute_condition                = "assertion.repository_id == '${var.github_repository_id}'"

  attribute_mapping = {
    "google.subject"          = "assertion.sub"
    "attribute.repository_id" = "assertion.repository_id"
    "attribute.ref"           = "assertion.ref"
  }

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

locals {
  pool = google_iam_workload_identity_pool.github.name
  # Any workflow in this repository (pull requests, pushes, schedules).
  any_job = "principalSet://iam.googleapis.com/${local.pool}/attribute.repository_id/${var.github_repository_id}"
  # Only jobs in the protected `production` environment. GitHub's immutable subject
  # format carries numeric IDs, so a renamed or recreated repo cannot match it.
  github_subject = "repo:${var.github_owner}@${var.github_owner_id}/${var.github_repository}@${var.github_repository_id}"
  production_job = "principal://iam.googleapis.com/${local.pool}/subject/${local.github_subject}:environment:production"

  # tf-plan reads everything; tf-apply deploys workloads but cannot change project IAM.
  plan_roles = ["roles/viewer", "roles/iam.securityReviewer"]
  apply_roles = [
    "roles/artifactregistry.admin",
    "roles/cloudfunctions.admin",
    "roles/eventarc.admin",
    "roles/pubsub.editor",
    "roles/run.admin",
    "roles/serviceusage.serviceUsageConsumer",
    "roles/storage.admin",
  ]
}

resource "google_service_account" "tf_plan" {
  project      = google_project.factory.project_id
  account_id   = "tf-plan"
  display_name = "Terraform plan (GitHub Actions)"
}

resource "google_service_account" "tf_apply" {
  project      = google_project.factory.project_id
  account_id   = "tf-apply"
  display_name = "Terraform apply (GitHub Actions, production)"
}

resource "google_service_account_iam_member" "plan_federation" {
  service_account_id = google_service_account.tf_plan.name
  role               = "roles/iam.workloadIdentityUser"
  member             = local.any_job
}

resource "google_service_account_iam_member" "apply_federation" {
  service_account_id = google_service_account.tf_apply.name
  role               = "roles/iam.workloadIdentityUser"
  member             = local.production_job
}

resource "google_project_iam_member" "plan" {
  for_each = toset(local.plan_roles)
  project  = google_project.factory.project_id
  role     = each.value
  member   = google_service_account.tf_plan.member
}

resource "google_project_iam_member" "apply" {
  for_each = toset(local.apply_roles)
  project  = google_project.factory.project_id
  role     = each.value
  member   = google_service_account.tf_apply.member
}

# Plans take the state lock, so tf-plan needs to write lock files.
resource "google_storage_bucket_iam_member" "plan_state" {
  bucket = google_storage_bucket.state.name
  role   = "roles/storage.objectAdmin"
  member = google_service_account.tf_plan.member
}
