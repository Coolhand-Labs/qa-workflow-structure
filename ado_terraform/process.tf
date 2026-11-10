# The workflow the QA test-planning demo needs, as an inherited Azure DevOps process.
#
# This mirrors the Jira definition in ../jira/workflow/statuses.json and ../jira/fields/fields.json:
#   - the five statuses become custom states on the User Story work item type
#   - the six custom fields are added to the same type
# Transitions are not modelled: Azure DevOps lets a work item move between any two states.

locals {
  # Reference name of the system User Story type that the Agile process (and the inheriting
  # process below) already has.
  story_type = "Microsoft.VSTS.WorkItemTypes.UserStory"

  # Jira category 2 (To Do) -> Proposed, 4 (In Progress) -> InProgress. Same order as statuses.json.
  states = {
    "Ready for Test Planning" = { category = "Proposed", color = "#b2b2b2", order = 1 }
    "Generating"              = { category = "InProgress", color = "#007acc", order = 1 }
    "In Review"               = { category = "InProgress", color = "#ff9d00", order = 2 }
    "Revising"                = { category = "InProgress", color = "#f2cb1d", order = 3 }
    "Ready for Development"   = { category = "Proposed", color = "#339933", order = 2 }
  }

  # Same fields as fields.json. Jira float -> double, textfield -> string, datetime -> dateTime.
  fields = {
    test_plan_version          = { name = "Test Plan Version", type = "double", description = "Number of the latest test plan version attached to the ticket." }
    critic_blockers_unresolved = { name = "Critic Blockers Unresolved", type = "string", description = "\"true\" when the latest plan was posted with unresolved critic blockers." }
    agent_run_id               = { name = "Agent Run ID", type = "string", description = "Run ID of the agent run that holds (or last held) the claim." }
    agent_started_at           = { name = "Agent Started At", type = "dateTime", description = "When the current or last agent run started." }
    agent_finished_at          = { name = "Agent Finished At", type = "dateTime", description = "When the last agent run finished." }
    failed_attempt_count       = { name = "Failed Attempt Count", type = "double", description = "Failed agent attempts in the current status window." }
  }
}

resource "azuredevops_workitemtrackingprocess_process" "qa" {
  name                   = var.process_name
  parent_process_type_id = var.parent_process_type_id
  description            = "Workflow states and fields for the QA test-planning demo."
}

resource "azuredevops_workitemtrackingprocess_state" "qa" {
  for_each = local.states

  process_id        = azuredevops_workitemtrackingprocess_process.qa.id
  work_item_type_id = local.story_type
  name              = each.key
  state_category    = each.value.category
  color             = each.value.color
  order             = each.value.order
}

# Fields are defined once for the whole organization, then added to the story type of this process.
resource "azuredevops_workitemtracking_field" "qa" {
  for_each = local.fields

  name           = each.value.name
  reference_name = "Custom.${replace(each.value.name, " ", "")}"
  type           = each.value.type
  description    = each.value.description
}

resource "azuredevops_workitemtrackingprocess_field" "qa" {
  for_each = local.fields

  process_id        = azuredevops_workitemtrackingprocess_process.qa.id
  work_item_type_id = local.story_type
  field_id          = azuredevops_workitemtracking_field.qa[each.key].reference_name
}
