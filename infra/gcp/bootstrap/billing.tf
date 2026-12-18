# The budget publishes spend updates to a topic; the billing-guard stack unlinks
# billing from this project when spend passes its limit.
resource "google_pubsub_topic" "budget" {
  project    = google_project.factory.project_id
  name       = "budget-alerts"
  labels     = var.labels
  depends_on = [google_project_service.services]
}

resource "google_billing_budget" "factory" {
  provider        = google.billing
  billing_account = var.billing_account
  display_name    = var.name

  budget_filter {
    projects = ["projects/${google_project.factory.number}"]
  }

  amount {
    specified_amount {
      currency_code = var.currency
      units         = tostring(var.monthly_budget)
    }
  }

  dynamic "threshold_rules" {
    for_each = var.alert_thresholds
    content {
      threshold_percent = threshold_rules.value
    }
  }

  all_updates_rule {
    pubsub_topic   = google_pubsub_topic.budget.id
    schema_version = "1.0"
  }

  depends_on = [google_project_service.services]
}

# Identities for billing-guard. Created here so tf-apply never needs IAM admin.
resource "google_service_account" "billing_guard" {
  project      = google_project.factory.project_id
  account_id   = "billing-guard"
  display_name = "Unlinks billing when the budget is exceeded"
}

resource "google_service_account" "builder" {
  project      = google_project.factory.project_id
  account_id   = "function-builder"
  display_name = "Builds Cloud Run functions"
}

# projectManager can unlink billing; browser adds resourcemanager.projects.get,
# which reading the project's billing info requires.
resource "google_project_iam_member" "billing_guard" {
  for_each = toset(["roles/billing.projectManager", "roles/browser"])
  project  = google_project.factory.project_id
  role     = each.value
  member   = google_service_account.billing_guard.member
}

moved {
  from = google_project_iam_member.billing_guard
  to   = google_project_iam_member.billing_guard["roles/billing.projectManager"]
}

resource "google_project_iam_member" "builder" {
  for_each = toset([
    "roles/artifactregistry.writer",
    "roles/logging.logWriter",
    "roles/storage.objectViewer",
  ])
  project = google_project.factory.project_id
  role    = each.value
  member  = google_service_account.builder.member
}

# tf-apply may run functions as these identities, nothing more.
resource "google_service_account_iam_member" "apply_uses" {
  for_each = {
    billing_guard = google_service_account.billing_guard.name
    builder       = google_service_account.builder.name
  }
  service_account_id = each.value
  role               = "roles/iam.serviceAccountUser"
  member             = google_service_account.tf_apply.member
}
