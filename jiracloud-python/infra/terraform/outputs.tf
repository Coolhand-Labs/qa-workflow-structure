# Read by scripts/cloud.sh (terraform output -json) to deploy the app and configure Jira.
output "resource_group" { value = azurerm_resource_group.demo.name }
output "location" { value = azurerm_resource_group.demo.location }
output "tenant_id" { value = data.azurerm_client_config.current.tenant_id }
output "acr_name" { value = azurerm_container_registry.acr.name }
output "acr_login_server" { value = azurerm_container_registry.acr.login_server }
output "aks_name" { value = azurerm_kubernetes_cluster.aks.name }
output "agent_client_id" { value = azurerm_user_assigned_identity.agent.client_id }
output "foundry_name" { value = azurerm_cognitive_account.foundry.name }
output "foundry_endpoint" { value = "https://${azurerm_cognitive_account.foundry.custom_subdomain_name}.openai.azure.com" }
output "model_deployment" { value = azurerm_cognitive_deployment.model.name }
output "key_vault_name" { value = azurerm_key_vault.demo.name }
output "dns_label" { value = local.base }
output "ingress_host" { value = "${local.base}.${azurerm_resource_group.demo.location}.cloudapp.azure.com" }
output "namespace" { value = local.namespace }
output "service_account" { value = local.service_account }
