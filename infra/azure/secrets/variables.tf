variable "subscription_id" {
  description = "Azure subscription to deploy into. Null uses the one selected in `az account`."
  type        = string
  default     = null
}

variable "name" {
  description = "Short name used in resource names."
  type        = string
  default     = "factory"

  validation {
    condition     = can(regex("^[a-z][a-z0-9]{1,11}$", var.name))
    error_message = "Use 2 to 12 lowercase letters or digits, starting with a letter."
  }
}

variable "location" {
  description = "Azure region."
  type        = string
  default     = "eastus"
}

variable "max_secret_validity_days" {
  description = "Secrets must expire within this many days of being set."
  type        = number
  default     = 365

  validation {
    condition     = var.max_secret_validity_days >= 1 && var.max_secret_validity_days <= 365
    error_message = "Must be between 1 and 365 days."
  }
}

variable "policy_effect" {
  description = "Deny blocks non-compliant secrets; Audit only reports them."
  type        = string
  default     = "Deny"

  validation {
    condition     = contains(["Deny", "Audit"], var.policy_effect)
    error_message = "Use Deny or Audit."
  }
}

variable "monthly_budget" {
  description = "Monthly budget for the resource group, in the billing currency."
  type        = number
  default     = 5
}

variable "budget_emails" {
  description = "Who is emailed when spending nears the budget. Set in terraform.tfvars, never committed."
  type        = list(string)

  validation {
    condition     = length(var.budget_emails) > 0
    error_message = "Give at least one email address."
  }
}

variable "tags" {
  description = "Tags added to every resource."
  type        = map(string)
  default = {
    project    = "factory"
    managed-by = "terraform"
  }
}
