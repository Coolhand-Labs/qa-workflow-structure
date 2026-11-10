# The demo project, built on the inherited process so its stories get the QA states and fields.
# work_item_template takes the process by name; referencing the resource makes Terraform create
# the process (and its states and fields) first.

resource "azuredevops_project" "qa" {
  name               = var.project_name
  description        = "QA test-planning demo: stories move through test planning with generated, reviewed plans."
  visibility         = "private"
  version_control    = "Git"
  work_item_template = azuredevops_workitemtrackingprocess_process.qa.name

  depends_on = [
    azuredevops_workitemtrackingprocess_state.qa,
    azuredevops_workitemtrackingprocess_field.qa,
  ]
}
