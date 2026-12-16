variable "billing_account" {
  description = "Billing account ID. Private: set in terraform.tfvars (gitignored)."
  type        = string

  validation {
    condition     = can(regex("^[0-9A-F]{6}-[0-9A-F]{6}-[0-9A-F]{6}$", var.billing_account))
    error_message = "Use the form XXXXXX-XXXXXX-XXXXXX (see `gcloud billing accounts list`)."
  }
}

variable "name" {
  type    = string
  default = "factory"

  validation {
    condition     = can(regex("^[a-z][a-z0-9]{1,11}$", var.name))
    error_message = "Use 2 to 12 lowercase letters or digits, starting with a letter."
  }
}

variable "region" {
  description = "us-east1, us-west1 and us-central1 qualify for the Cloud Storage free tier."
  type        = string
  default     = "us-east1"
}

variable "monthly_budget" {
  description = "Budget amount. A budget only alerts; billing-guard acts on it."
  type        = number
  default     = 1
}

variable "alert_thresholds" {
  type    = list(number)
  default = [0.01, 0.5, 1.0]
}

variable "currency" {
  type    = string
  default = "USD"
}

variable "github_owner" {
  type = string
}

variable "github_owner_id" {
  description = "Numeric ID of the repository owner, used in GitHub's immutable OIDC subject."
  type        = string
}

variable "github_repository" {
  type = string
}

variable "github_repository_id" {
  description = "Numeric ID; trusting it instead of the name survives renames and blocks look-alike repos."
  type        = string
}

variable "github_reviewer_ids" {
  description = "GitHub user IDs who approve production applies."
  type        = list(number)
}

variable "required_checks" {
  description = "Status checks that must pass before merging to main."
  type        = list(string)
}

variable "labels" {
  type = map(string)
  default = {
    project    = "factory"
    managed-by = "terraform"
  }
}
