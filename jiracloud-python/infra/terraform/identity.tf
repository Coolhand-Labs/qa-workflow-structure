# The agent's identity. Every listener pod runs as it, through the Kubernetes service
# account qa-demo/qa-agent and a federated credential: no secret is ever issued.
resource "azurerm_user_assigned_identity" "agent" {
  name                = "qa-agent"
  resource_group_name = azurerm_resource_group.demo.name
  location            = azurerm_resource_group.demo.location
  tags                = local.tags
}

resource "azurerm_federated_identity_credential" "agent" {
  name                = "aks-${local.namespace}-${local.service_account}"
  resource_group_name = azurerm_resource_group.demo.name
  parent_id           = azurerm_user_assigned_identity.agent.id
  audience            = ["api://AzureADTokenExchange"]
  issuer              = azurerm_kubernetes_cluster.aks.oidc_issuer_url
  subject             = "system:serviceaccount:${local.namespace}:${local.service_account}"
}
