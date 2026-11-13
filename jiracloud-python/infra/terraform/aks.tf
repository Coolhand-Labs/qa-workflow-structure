# One small cluster for the listener copies, the ingress and mailpit.
resource "azurerm_kubernetes_cluster" "aks" {
  name                = "aks-${local.base}"
  resource_group_name = azurerm_resource_group.demo.name
  location            = azurerm_resource_group.demo.location
  dns_prefix          = replace(local.base, "-", "")
  sku_tier            = "Free"
  tags                = local.tags

  # Pods sign in to Azure as a managed identity through federated tokens.
  oidc_issuer_enabled       = true
  workload_identity_enabled = true

  # People sign in with Microsoft Entra and Azure RBAC; there is no shared admin kubeconfig.
  local_account_disabled            = true
  role_based_access_control_enabled = true
  azure_active_directory_role_based_access_control {
    azure_rbac_enabled = true
    tenant_id          = data.azurerm_client_config.current.tenant_id
  }

  default_node_pool {
    name                        = "system"
    vm_size                     = var.node_size
    node_count                  = var.node_count
    os_disk_size_gb             = var.node_os_disk_gb
    temporary_name_for_rotation = "rotate"
    upgrade_settings {
      max_surge = "10%"
    }
  }

  identity {
    type = "SystemAssigned"
  }

  # Cilium enforces NetworkPolicy, which the db-down drill uses to cut the agent off from Postgres.
  network_profile {
    network_plugin      = "azure"
    network_plugin_mode = "overlay"
    network_data_plane  = "cilium"
    network_policy      = "cilium"
    load_balancer_sku   = "standard"
  }

  # AKS's managed nginx ingress (application routing). deploy/k8s/ingress.yaml adds
  # the demo's own controller, whose public IP gets an Azure DNS name. The add-on's
  # default controller is off: it would hold a second public IP that nothing uses.
  web_app_routing {
    dns_zone_ids             = []
    default_nginx_controller = "None"
  }

  # Mounts Key Vault secrets into the pods (deploy/k8s/secrets.yaml).
  key_vault_secrets_provider {
    secret_rotation_enabled = true
  }
}

# Whoever runs `make demo` administers the cluster through Azure RBAC.
resource "azurerm_role_assignment" "operator_cluster_admin" {
  scope                = azurerm_kubernetes_cluster.aks.id
  role_definition_name = "Azure Kubernetes Service RBAC Cluster Admin"
  principal_id         = data.azurerm_client_config.current.object_id
}

resource "azurerm_role_assignment" "kubelet_acr_pull" {
  scope                            = azurerm_container_registry.acr.id
  role_definition_name             = "AcrPull"
  principal_id                     = azurerm_kubernetes_cluster.aks.kubelet_identity[0].object_id
  skip_service_principal_aad_check = true
}

# New Azure role assignments take a little while to reach the cluster's API server.
resource "time_sleep" "cluster_admin_propagation" {
  depends_on      = [azurerm_role_assignment.operator_cluster_admin]
  create_duration = "90s"
}

# cert-manager gets the webhook endpoint a Let's Encrypt certificate (HTTP-01 through
# the ingress). Jira Cloud only delivers webhooks to valid HTTPS.
resource "helm_release" "cert_manager" {
  depends_on       = [time_sleep.cluster_admin_propagation]
  name             = "cert-manager"
  repository       = "https://charts.jetstack.io"
  chart            = "cert-manager"
  version          = "v1.21.3"
  namespace        = "cert-manager"
  create_namespace = true
  wait             = true
  timeout          = 600

  set = [
    { name = "crds.enabled", value = "true" },
  ]
}
