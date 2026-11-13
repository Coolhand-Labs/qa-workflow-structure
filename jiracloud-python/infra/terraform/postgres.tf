# The coordination database: claims, runs, failed attempts, plan versions.
#
# Entra sign-in only (password_auth_enabled = false). The agent's identity is the
# server's Entra administrator, because every listener copy runs the migrations at
# startup; it signs in as "qa-agent" with a token (app/coord.py).
resource "azurerm_postgresql_flexible_server" "coord" {
  name                          = "psql-${local.base}"
  resource_group_name           = azurerm_resource_group.demo.name
  location                      = azurerm_resource_group.demo.location
  version                       = "16"
  sku_name                      = "B_Standard_B1ms"
  storage_mb                    = 32768
  backup_retention_days         = 7
  public_network_access_enabled = true
  tags                          = local.tags

  authentication {
    active_directory_auth_enabled = true
    password_auth_enabled         = false
    tenant_id                     = data.azurerm_client_config.current.tenant_id
  }

  lifecycle {
    # Azure picks the zone; don't fight it on later applies.
    ignore_changes = [zone, high_availability[0].standby_availability_zone]
  }
}

resource "azurerm_postgresql_flexible_server_active_directory_administrator" "agent" {
  server_name         = azurerm_postgresql_flexible_server.coord.name
  resource_group_name = azurerm_resource_group.demo.name
  tenant_id           = data.azurerm_client_config.current.tenant_id
  object_id           = azurerm_user_assigned_identity.agent.principal_id
  principal_name      = azurerm_user_assigned_identity.agent.name
  principal_type      = "ServicePrincipal"
}

resource "azurerm_postgresql_flexible_server_database" "coord" {
  name      = "coord"
  server_id = azurerm_postgresql_flexible_server.coord.id
  charset   = "UTF8"
  collation = "en_US.utf8"
}

# Reachable from Azure (the cluster's outbound IP) only. Sign-in still needs an Entra token.
resource "azurerm_postgresql_flexible_server_firewall_rule" "azure" {
  name             = "allow-azure-services"
  server_id        = azurerm_postgresql_flexible_server.coord.id
  start_ip_address = "0.0.0.0"
  end_ip_address   = "0.0.0.0"
}
