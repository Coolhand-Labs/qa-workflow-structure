"""Delete everything make demo created in Azure DevOps (`make reset`): service hooks, project, process, fields.

Only what .state/ado.json records is deleted, so a project or process this demo didn't create is never touched.
A deleted project goes to the organization's recycle bin for 28 days.
"""

import sys

from ado_http import PROCESS, Ado, AdoError, load_state, log, settings


def main():
    state = load_state()
    if not state:
        log("Nothing recorded in .state/ado.json; nothing to delete in Azure DevOps.")
        return
    org, project, pat = settings()
    ado = Ado(state.get("org_url", org), state.get("project", project), pat)
    for sub_id in state.get("subscriptions", {}).values():
        ado.delete(f"/_apis/hooks/subscriptions/{sub_id}", ok_missing=True)
    if state.get("subscriptions"):
        log("Deleted the service hooks.")
    if state.get("project_id"):
        operation = ado.delete(f"/_apis/projects/{state['project_id']}", ok_missing=True)
        if operation:
            ado.wait_for_operation(operation, "Deleting the project")
            log(f"Deleted the project {state['project']!r} (it stays in the recycle bin for 28 days).")
    if state.get("process_id"):
        try:
            ado.delete(f"/_apis/work/processes/{state['process_id']}", ok_missing=True)
            log(f"Deleted the process {PROCESS['process']['name']!r}.")
        except AdoError as err:
            log(f"Note: kept the process {PROCESS['process']['name']!r}: {err}")
            return   # its fields are still in use
    for field in PROCESS["fields"]:
        try:
            ado.delete(f"/_apis/wit/fields/{field['ref']}", ok_missing=True)
        except AdoError as err:
            log(f"Note: kept the field {field['name']!r} (another process uses it): {err}")
    log("Deleted the agent's custom fields.")


if __name__ == "__main__":
    try:
        main()
    except AdoError as err:
        sys.exit(f"[ado] Azure DevOps cleanup failed: {err}")
