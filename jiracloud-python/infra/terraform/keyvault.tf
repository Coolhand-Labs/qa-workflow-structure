# The demo's few secrets, none of them Azure credentials: the Jira service account's
# API token and email, the webhook signing secret and the Coolhand key. `make demo`
# writes their values with the Azure CLI, so they never appear in Terraform state.
# The pods read them through the Secrets Store CSI driver, as the agent's identity.
resource "azurerm_key_vault" "demo" {
  name                       = replace("kv${local.base}", "-", "")
  resource_group_name        = azurerm_resource_group.demo.name
  location                   = azurerm_resource_group.demo.location
  tenant_id                  = data.azurerm_client_config.current.tenant_id
  sku_name                   = "standard"
  rbac_authorization_enabled = true
  purge_protection_enabled   = false
  soft_delete_retention_days = 7
  tags                       = local.tags
}

resource "azurerm_role_assignment" "operator_secrets_officer" {
  scope                = azurerm_key_vault.demo.id
  role_definition_name = "Key Vault Secrets Officer"
  principal_id         = data.azurerm_client_config.current.object_id
}

resource "azurerm_role_assignment" "agent_secrets_user" {
  scope                = azurerm_key_vault.demo.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = azurerm_user_assigned_identity.agent.principal_id
  principal_type       = "ServicePrincipal"
}
