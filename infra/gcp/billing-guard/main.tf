# CI applies this stack after a person approves the production environment.
# A local run fails here unless break_glass is set on purpose.
resource "terraform_data" "runner_guard" {
  lifecycle {
    precondition {
      condition     = var.runner == "github-actions" || var.break_glass
      error_message = "This stack is applied by GitHub Actions. For a local plan or an emergency fix, pass -var=break_glass=true."
    }
  }
}

# Identities and the topic come from the bootstrap stack; tf-apply cannot manage project IAM.
data "google_service_account" "runtime" {
  account_id = var.runtime_account_id
}

data "google_service_account" "builder" {
  account_id = var.builder_account_id
}

data "google_service_account" "plan" {
  account_id = var.plan_account_id
}

data "google_pubsub_topic" "budget" {
  name = var.budget_topic
}

# Function source. Each change gets a new object name and Terraform deletes the old zip;
# versioning keeps it for a day in case a rollback needs it.
# The zip is public source code: Google-managed encryption is enough, and Cloud Audit Logs
# already record who changes the bucket, so no separate access-log bucket.
#trivy:ignore:GCP-0066
#trivy:ignore:GCP-0077
resource "google_storage_bucket" "source" {
  name                        = "${var.project_id}-${var.name}-source"
  location                    = upper(var.region)
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = true

  versioning {
    enabled = true
  }

  # Soft-deleted bytes are billed; versioning already covers mistakes.
  soft_delete_policy {
    retention_duration_seconds = 0
  }

  lifecycle_rule {
    condition {
      days_since_noncurrent_time = 1
    }
    action {
      type = "Delete"
    }
  }

  lifecycle_rule {
    condition {
      age = 1
    }
    action {
      type = "AbortIncompleteMultipartUpload"
    }
  }

  depends_on = [terraform_data.runner_guard]
}

# tf-plan can read the zip it plans against, nothing else in this bucket.
resource "google_storage_bucket_iam_member" "plan_reads_source" {
  for_each = toset(["roles/storage.legacyBucketReader", "roles/storage.objectViewer"])
  bucket   = google_storage_bucket.source.name
  role     = each.value
  member   = data.google_service_account.plan.member
}

data "archive_file" "source" {
  type             = "zip"
  source_dir       = "${path.module}/function"
  output_path      = "${path.module}/build/${var.name}.zip"
  output_file_mode = "0644"
  excludes         = ["__pycache__"]
}

resource "google_storage_bucket_object" "source" {
  bucket = google_storage_bucket.source.name
  name   = "${var.name}-${data.archive_file.source.output_md5}.zip"
  source = data.archive_file.source.output_path
}

resource "google_artifact_registry_repository" "images" {
  location               = var.region
  repository_id          = var.name
  format                 = "DOCKER"
  description            = "Images for the ${var.name} function"
  cleanup_policy_dry_run = false

  cleanup_policies {
    id     = "keep-latest"
    action = "KEEP"
    most_recent_versions {
      keep_count = var.keep_images
    }
  }

  cleanup_policies {
    id     = "delete-older"
    action = "DELETE"
    condition {
      tag_state = "ANY"
    }
  }

  depends_on = [terraform_data.runner_guard]
}

resource "google_cloudfunctions2_function" "guard" {
  name        = var.name
  location    = var.region
  description = "Unlinks billing from ${var.project_id} when the budget passes ${var.cost_limit}"

  build_config {
    runtime           = var.runtime
    entry_point       = var.entry_point
    service_account   = data.google_service_account.builder.id
    docker_repository = google_artifact_registry_repository.images.id

    source {
      storage_source {
        bucket = google_storage_bucket.source.name
        object = google_storage_bucket_object.source.name
      }
    }
  }

  service_config {
    min_instance_count               = 0
    max_instance_count               = 1
    max_instance_request_concurrency = 1
    available_memory                 = var.memory
    timeout_seconds                  = var.timeout_seconds
    service_account_email            = data.google_service_account.runtime.email
    ingress_settings                 = "ALLOW_INTERNAL_ONLY"
    all_traffic_on_latest_revision   = true

    environment_variables = {
      PROJECT_ID  = var.project_id
      COST_LIMIT  = tostring(var.cost_limit)
      BILLING_API = var.billing_api
      # Cloud Run functions adds this itself; declaring it avoids a permanent diff.
      LOG_EXECUTION_ID = "true"
    }
  }

  # Budget updates arrive several times a day, so a failed run is retried by the next one
  # instead of looping on a bad message.
  event_trigger {
    trigger_region        = var.region
    event_type            = "google.cloud.pubsub.topic.v1.messagePublished"
    pubsub_topic          = data.google_pubsub_topic.budget.id
    retry_policy          = "RETRY_POLICY_DO_NOT_RETRY"
    service_account_email = data.google_service_account.runtime.email
  }
}

# The trigger calls the function's Cloud Run service as billing-guard.
resource "google_cloud_run_service_iam_member" "trigger_invokes" {
  location = google_cloudfunctions2_function.guard.location
  service  = google_cloudfunctions2_function.guard.name
  role     = "roles/run.invoker"
  member   = data.google_service_account.runtime.member
}
