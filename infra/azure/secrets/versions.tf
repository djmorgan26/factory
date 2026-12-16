terraform {
  # 1.5 is the last open-source Terraform release; this also works with OpenTofu.
  required_version = ">= 1.5"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.0"
    }
  }
}

provider "azurerm" {
  # Reads ARM_SUBSCRIPTION_ID, or uses the subscription selected in `az login`.
  subscription_id = var.subscription_id
  features {}
}
