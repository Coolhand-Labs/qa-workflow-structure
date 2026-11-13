# The Azure side of the Jira Cloud + AKS + Foundry demo. See "Jira Cloud + AKS +
# Foundry demo" in qa_workflow_plan.md.
#
# Nothing here uses a key or password: the agent's pods run as a user-assigned
# managed identity (AKS workload identity), which signs in to Foundry, the
# coordination database and Key Vault. Foundry and Postgres have key and
# password sign-in turned off entirely.

data "azurerm_client_config" "current" {}

resource "random_string" "suffix" {
  length  = 5
  upper   = false
  special = false
}

locals {
  suffix = random_string.suffix.result
  base   = "${var.name}-${local.suffix}"
  # Kubernetes names the deploy manifests use (deploy/k8s/).
  namespace       = "qa-demo"
  service_account = "qa-agent"
  tags            = { demo = "qa-test-planning", runtime = "jiracloud-python" }
}

resource "azurerm_resource_group" "demo" {
  name     = "rg-${local.base}"
  location = var.location
  tags     = local.tags
}

# The agent's image. AKS pulls it with the kubelet's identity (AcrPull), not a password.
resource "azurerm_container_registry" "acr" {
  name                = replace("acr${local.base}", "-", "")
  resource_group_name = azurerm_resource_group.demo.name
  location            = azurerm_resource_group.demo.location
  sku                 = "Basic"
  admin_enabled       = false
  tags                = local.tags
}
