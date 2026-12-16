locals {
  # Project IDs and bucket names are global, so add a stable suffix.
  suffix     = substr(sha1(var.billing_account), 0, 6)
  project_id = "${var.name}-${local.suffix}"

  services = [
    "artifactregistry.googleapis.com",
    "billingbudgets.googleapis.com",
    "cloudbilling.googleapis.com",
    "cloudbuild.googleapis.com",
    "cloudfunctions.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "eventarc.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "logging.googleapis.com",
    "pubsub.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "serviceusage.googleapis.com",
    "storage.googleapis.com",
    "sts.googleapis.com",
  ]
}

# The Compute API is not enabled, so no default network exists.
#trivy:ignore:GCP-0010
resource "google_project" "factory" {
  project_id      = local.project_id
  name            = var.name
  billing_account = var.billing_account
  labels          = var.labels
  deletion_policy = "PREVENT"
}

resource "google_project_service" "services" {
  for_each           = toset(local.services)
  project            = google_project.factory.project_id
  service            = each.value
  disable_on_destroy = false
}
