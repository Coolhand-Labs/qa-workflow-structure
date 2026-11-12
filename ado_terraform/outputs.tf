output "project_id" {
  description = "ID of the demo project."
  value       = azuredevops_project.qa.id
}

output "project_url" {
  description = "Board URL for the demo project."
  value       = "${trimsuffix(var.org_service_url, "/")}/${azuredevops_project.qa.name}"
}

output "process_id" {
  description = "ID of the inherited QA process."
  value       = azuredevops_workitemtrackingprocess_process.qa.id
}
