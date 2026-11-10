# No token in this repo or in variables. With no credential arguments the provider falls back to the
# Azure CLI session, so run `az login` as a user who belongs to the organization (see README.md).
# For CI later, the provider also accepts a service principal, OIDC or a managed identity.

provider "azuredevops" {
  org_service_url = var.org_service_url
}
