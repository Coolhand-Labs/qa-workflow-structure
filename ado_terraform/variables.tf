variable "org_service_url" {
  description = "URL of the Azure DevOps organization, e.g. https://dev.azure.com/your-org-name. The organization itself must already exist: Azure DevOps has no API to create one."
  type        = string

  validation {
    condition     = can(regex("^https://dev\\.azure\\.com/[^/]+/?$", var.org_service_url))
    error_message = "org_service_url must look like https://dev.azure.com/<organization>."
  }
}

variable "process_name" {
  description = "Name of the inherited process the demo project uses."
  type        = string
  default     = "QA Test Planning Demo"
}

variable "project_name" {
  description = "Name of the demo project."
  type        = string
  default     = "QA-Test-Planning-Demo"
}

variable "parent_process_type_id" {
  description = "System process the custom process inherits from. Default is the built-in Agile process. Other built-ins: Basic, Scrum, CMMI (look their IDs up with `azuredevops_workitemtrackingprocess_process` data or the Process settings page)."
  type        = string
  default     = "adcc42ab-9882-485e-a3ed-7678f01f66bc" # Agile
}

variable "listener_webhook_url" {
  description = "Public URL of the listener that receives work item events. Leave empty to skip creating the service hooks (the listener's payload handling is Jira-specific today)."
  type        = string
  default     = ""
}

variable "listener_webhook_secret" {
  description = "Optional shared secret sent to the listener in the X-Webhook-Secret header. Note that it is stored in Terraform state."
  type        = string
  default     = ""
  sensitive   = true
}
