# ado_terraform

Terraform for the Azure DevOps (ADO) version of the QA test-planning demo. It builds, inside an
existing ADO organization:

- the inherited process **QA Test Planning Demo** (inherits the built-in Agile process),
- its workflow states and custom fields on the **User Story** type,
- the project **QA-Test-Planning-Demo**, created on that process,
- optionally, two service hooks that call the listener when a story is created or its state changes.

It replaces the manual steps of creating a personal access token and running a script. **No token is
needed**: the provider uses your `az login` session.

## What Terraform cannot do

Azure DevOps has no API for creating an organization, so that one step stays manual and is done once.

## One-time setup (manual)

1. Go to <https://dev.azure.com> and create an organization (or use one you own). Don't create a project.
2. Connect the organization to your Microsoft Entra tenant: Organization settings > Microsoft Entra.
   `az login` only works against organizations backed by the tenant the signed-in user belongs to.
3. Make sure the person running Terraform is in the organization and may create processes and projects.
   The simplest way is membership of **Project Collection Administrators**; the organization owner
   already has this. A narrower grant of the organization-level *Create process* and *Edit process*
   permissions plus project creation rights should also work, but verify it in the Permissions page.

## Run it

```bash
az login                              # as a user in the organization
cd ado_terraform
cp terraform.tfvars.example terraform.tfvars   # set org_service_url
terraform init
terraform plan                        # review it
terraform apply
```

Optional service hooks: set `listener_webhook_url` (and `listener_webhook_secret`) in `terraform.tfvars`.
They are off by default because the listener's webhook handling is Jira-specific today. The secret ends up
in Terraform state, which is local and git-ignored here; use a remote backend with access controls if you
share state.

## How it maps from Jira

| Jira (`../jira/`) | Azure DevOps (this directory) |
|---|---|
| Statuses in `workflow/statuses.json` | Custom states on User Story, `process.tf` |
| Status category 2 (To Do) | State category `Proposed` |
| Status category 4 (In Progress) | State category `InProgress` |
| Custom fields in `fields/fields.json` | Organization fields added to User Story, `process.tf` |
| Field type `float` / `textfield` / `datetime` | `double` / `string` / `dateTime` |
| Webhook in `webhooks/webhooks.json` | Two service hooks, `servicehook.tf` |
| Transitions (Start Test Planning, Pass Review, ...) | Not modelled: ADO allows free moves between states |

States: Ready for Test Planning, Generating, In Review, Revising, Ready for Development.

## Status and known gaps

- **Validated, not applied.** `terraform fmt` and `terraform validate` pass against provider 1.16, but no
  organization was available when this was written, so it has not been planned or applied. Expect to adjust
  arguments on the first real `plan`, especially the newer `workitemtrackingprocess_*` resources.
- The state and field resources attach to the system User Story type
  (`Microsoft.VSTS.WorkItemTypes.UserStory`) of the inherited process. If Azure DevOps rejects that, switch to a
  custom work item type (`azuredevops_workitemtrackingprocess_workitemtype`) and point `story_type` at it.
- Field names are organization-wide in ADO. Applying this twice in one organization under other process
  names will conflict on the `Custom.*` reference names.
- The listener side (receiving ADO payloads, writing states and fields back) is not part of this change.
- Destroying the project deletes its work items. Run `terraform plan -destroy` and read it before use.
