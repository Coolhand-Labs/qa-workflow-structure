# Counterpart of ../jira/webhooks/webhooks.json: call the listener on every story created or updated.
# Created only when listener_webhook_url is set. The provider allows one event block per hook,
# so "created" and "updated" are two resources.

locals {
  hooks_enabled = var.listener_webhook_url != ""

  hook_headers = var.listener_webhook_secret == "" ? {} : { "X-Webhook-Secret" = var.listener_webhook_secret }
}

resource "azuredevops_servicehook_webhook_tfs" "story_created" {
  count = local.hooks_enabled ? 1 : 0

  project_id   = azuredevops_project.qa.id
  url          = var.listener_webhook_url
  http_headers = local.hook_headers

  work_item_created {
    work_item_type = "User Story"
  }
}

resource "azuredevops_servicehook_webhook_tfs" "story_updated" {
  count = local.hooks_enabled ? 1 : 0

  project_id   = azuredevops_project.qa.id
  url          = var.listener_webhook_url
  http_headers = local.hook_headers

  work_item_updated {
    work_item_type = "User Story"
    changed_fields = "System.State"
  }
}
