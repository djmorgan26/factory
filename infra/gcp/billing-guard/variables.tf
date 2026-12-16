variable "project_id" {
  description = "Project that owns the budget. CI sets it from the GCP_PROJECT_ID variable."
  type        = string
}

variable "region" {
  description = "us-east1, us-west1 and us-central1 qualify for the Cloud Storage free tier."
  type        = string
  default     = "us-east1"
}

variable "runner" {
  description = "Who runs Terraform. CI sets TF_VAR_runner=github-actions; anything else is refused unless break_glass is true."
  type        = string
  default     = "local"
}

variable "break_glass" {
  description = "Allow a run outside GitHub Actions. Only for local plans or an owner's emergency fix."
  type        = bool
  default     = false
}

variable "cost_limit" {
  description = "Unlink billing when the budget's cost passes this amount, in the budget's currency. 0 means the first cent."
  type        = number
  default     = 0

  validation {
    condition     = var.cost_limit >= 0
    error_message = "cost_limit cannot be negative."
  }
}

variable "name" {
  description = "Name of the function, its Artifact Registry repository and its source bucket suffix."
  type        = string
  default     = "billing-guard"
}

variable "budget_topic" {
  description = "Pub/Sub topic the budget publishes to (created by the bootstrap stack)."
  type        = string
  default     = "budget-alerts"
}

variable "runtime_account_id" {
  description = "Service account the function and its trigger run as (created by the bootstrap stack)."
  type        = string
  default     = "billing-guard"
}

variable "builder_account_id" {
  description = "Service account Cloud Build uses to build the function (created by the bootstrap stack)."
  type        = string
  default     = "function-builder"
}

variable "plan_account_id" {
  description = "Service account CI plans with; it gets read access to the source bucket only."
  type        = string
  default     = "tf-plan"
}

variable "runtime" {
  type    = string
  default = "python313"
}

variable "entry_point" {
  type    = string
  default = "on_budget_alert"
}

variable "memory" {
  type    = string
  default = "256M"
}

variable "timeout_seconds" {
  type    = number
  default = 60
}

variable "keep_images" {
  description = "Most recent image versions to keep per package; older ones are deleted."
  type        = number
  default     = 2
}

variable "billing_api" {
  description = "Base URL of the Cloud Billing API."
  type        = string
  default     = "https://cloudbilling.googleapis.com/v1"
}

variable "labels" {
  type = map(string)
  default = {
    project    = "factory"
    managed-by = "terraform"
  }
}
