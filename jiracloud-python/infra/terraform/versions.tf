terraform {
  required_version = ">= 1.16.0"

  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = "4.81.0" }
    azapi   = { source = "Azure/azapi", version = "2.12.0" }
    helm    = { source = "hashicorp/helm", version = "3.2.0" }
    random  = { source = "hashicorp/random", version = "3.9.0" }
    time    = { source = "hashicorp/time", version = "0.13.1" }
  }

  # Local state in jiracloud-python/.state/terraform (git-ignored). `make demo`
  # passes the path to `terraform init`; `make reset` deletes it after destroy.
  backend "local" {}
}

provider "azurerm" {
  subscription_id = var.subscription_id
  # The Azure CLI login in .state/azure (make login). No service principal secrets.
  use_cli = true

  features {
    key_vault {
      # make reset leaves nothing behind: deleted vaults and secrets are purged, not kept soft-deleted.
      purge_soft_delete_on_destroy    = true
      recover_soft_deleted_key_vaults = false
    }
    cognitive_account {
      purge_soft_delete_on_destroy = true
    }
    resource_group {
      prevent_deletion_if_contains_resources = false
    }
  }
}

provider "azapi" {
  subscription_id = var.subscription_id
  use_cli         = true
}

# The cluster takes Microsoft Entra sign-ins only (local accounts are off), so Helm
# gets its token from kubelogin, through the same Azure CLI login.
provider "helm" {
  kubernetes = {
    host                   = azurerm_kubernetes_cluster.aks.kube_config[0].host
    cluster_ca_certificate = base64decode(azurerm_kubernetes_cluster.aks.kube_config[0].cluster_ca_certificate)
    exec = {
      api_version = "client.authentication.k8s.io/v1beta1"
      command     = "kubelogin"
      # 6dae42f8-… is the fixed application ID of the AKS Entra server, the same in every tenant.
      args = ["get-token", "--login", "azurecli", "--server-id", "6dae42f8-4368-4678-94ff-3960e28e3630"]
    }
  }
}
