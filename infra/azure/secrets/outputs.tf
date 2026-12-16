output "vault_name" {
  value = azurerm_key_vault.factory.name
}

output "vault_url" {
  description = "Put this in factory.toml under [secrets]."
  value       = azurerm_key_vault.factory.vault_uri
}

output "resource_group" {
  value = azurerm_resource_group.factory.name
}
