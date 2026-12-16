# The factory's secret store: one Key Vault, its access, its rules and its budget.
# Secret values are never managed here, because Terraform state would hold them in plain text.
# Set them with `factory secrets set NAME`.

data "azurerm_client_config" "current" {}

locals {
  # Vault names are global, so add a stable suffix from the subscription.
  suffix     = substr(sha1(data.azurerm_client_config.current.subscription_id), 0, 6)
  vault_name = "kv-${var.name}-${local.suffix}"

  # Built-in Azure Policy definitions (Microsoft.KeyVault.Data mode).
  policy_expiration_required = "/providers/Microsoft.Authorization/policyDefinitions/98728c90-32c7-4049-8429-847dc0f4fe37"
  policy_max_validity        = "/providers/Microsoft.Authorization/policyDefinitions/342e8053-e12e-4c44-be01-c3c2f318400f"
}

resource "azurerm_resource_group" "factory" {
  name     = "rg-${var.name}"
  location = var.location
  tags     = var.tags
}

resource "azurerm_key_vault" "factory" {
  name                = local.vault_name
  resource_group_name = azurerm_resource_group.factory.name
  location            = azurerm_resource_group.factory.location
  tenant_id           = data.azurerm_client_config.current.tenant_id
  sku_name            = "standard"

  rbac_authorization_enabled = true
  purge_protection_enabled   = true
  soft_delete_retention_days = 7

  tags = var.tags
}

# Whoever runs Terraform can manage secrets. CI gets read-only access separately.
resource "azurerm_role_assignment" "owner_secrets" {
  scope                = azurerm_key_vault.factory.id
  role_definition_name = "Key Vault Secrets Officer"
  principal_id         = data.azurerm_client_config.current.object_id
}

resource "azurerm_resource_group_policy_assignment" "expiration_required" {
  name                 = "secrets-must-expire"
  display_name         = "Key Vault secrets must have an expiration date"
  resource_group_id    = azurerm_resource_group.factory.id
  policy_definition_id = local.policy_expiration_required
  parameters           = jsonencode({ effect = { value = var.policy_effect } })
}

resource "azurerm_resource_group_policy_assignment" "max_validity" {
  name                 = "secrets-max-validity"
  display_name         = "Key Vault secrets must expire within ${var.max_secret_validity_days} days"
  resource_group_id    = azurerm_resource_group.factory.id
  policy_definition_id = local.policy_max_validity
  parameters = jsonencode({
    effect                = { value = var.policy_effect }
    maximumValidityInDays = { value = var.max_secret_validity_days }
  })
}

resource "azurerm_consumption_budget_resource_group" "factory" {
  name              = "budget-${var.name}"
  resource_group_id = azurerm_resource_group.factory.id
  amount            = var.monthly_budget
  time_grain        = "Monthly"

  time_period {
    start_date = formatdate("YYYY-MM-01'T'00:00:00Z", timestamp())
  }

  notification {
    enabled        = true
    operator       = "GreaterThan"
    threshold      = 80
    threshold_type = "Actual"
    contact_emails = var.budget_emails
  }

  notification {
    enabled        = true
    operator       = "GreaterThan"
    threshold      = 100
    threshold_type = "Forecasted"
    contact_emails = var.budget_emails
  }

  lifecycle {
    # The start date is fixed once the budget exists.
    ignore_changes = [time_period]
  }
}
