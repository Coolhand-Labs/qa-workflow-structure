# Azure AI Foundry: an AI Services account with an OpenAI model deployment, and a
# Foundry project so the deployment shows up in the Foundry portal.
#
# local_auth_enabled = false turns API keys off for the whole account: the only way
# in is a Microsoft Entra token, which the agent gets as its managed identity.
resource "azurerm_cognitive_account" "foundry" {
  name                       = "foundry-${local.base}"
  resource_group_name        = azurerm_resource_group.demo.name
  location                   = azurerm_resource_group.demo.location
  kind                       = "AIServices"
  sku_name                   = "S0"
  custom_subdomain_name      = "foundry-${local.base}"
  local_auth_enabled         = false
  project_management_enabled = true
  tags                       = local.tags

  identity {
    type = "SystemAssigned"
  }
}

resource "azapi_resource" "foundry_project" {
  type      = "Microsoft.CognitiveServices/accounts/projects@2025-06-01"
  name      = "qa-test-planning"
  parent_id = azurerm_cognitive_account.foundry.id
  location  = azurerm_resource_group.demo.location
  # The account takes one change at a time: creating both at once fails with 409 RequestConflict.
  depends_on = [azurerm_cognitive_deployment.model]

  identity {
    type = "SystemAssigned"
  }

  body = {
    properties = {
      displayName = "QA test planning demo"
      description = "The Jira Cloud demo's test plan agent."
    }
  }
}

resource "azurerm_cognitive_deployment" "model" {
  name                   = var.model_name
  cognitive_account_id   = azurerm_cognitive_account.foundry.id
  version_upgrade_option = "NoAutoUpgrade"

  model {
    format  = "OpenAI"
    name    = var.model_name
    version = var.model_version
  }

  sku {
    name     = "GlobalStandard"
    capacity = var.model_capacity
  }
}

# The agent may call the deployed models, and nothing else on the account.
resource "azurerm_role_assignment" "agent_openai_user" {
  scope                = azurerm_cognitive_account.foundry.id
  role_definition_name = "Cognitive Services OpenAI User"
  principal_id         = azurerm_user_assigned_identity.agent.principal_id
  principal_type       = "ServicePrincipal"
}
