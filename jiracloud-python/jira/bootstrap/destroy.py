"""`make reset`: delete from the Jira Cloud site exactly what bootstrap recorded in .state/jira.json.

Order matters: the webhook first (so nothing is sent to a cluster being torn
down), the board and its filter, then the project (which frees its schemes),
the workflow scheme, the workflow, the screen schemes and screens, then the
role, statuses and fields, which nothing uses any more. Anything that was already on the site before the demo is left alone.
Each step is best effort, so a partly set-up site can still be cleaned.
"""

import sys

from cloud_http import Jira, JiraError, load_state, log, save_state


def attempt(what, call):
    try:
        call()
        log(f"Deleted {what}.")
        return True
    except JiraError as err:
        if err.status == 404:
            log(f"{what} was already gone.")
            return True
        log(f"Couldn't delete {what}: {err}")
        return False


def main():
    state = load_state()
    if not state:
        log("Nothing recorded in .state/jira.json; nothing to delete in Jira.")
        return
    admin = Jira.admin()
    if hook := state.get("webhook_id"):
        attempt("the webhook", lambda: admin.delete(f"/rest/webhooks/1.0/webhook/{hook}"))
    if board := state.get("board_id"):
        attempt("the board", lambda: admin.delete(f"/rest/agile/1.0/board/{board}"))
    if found := state.get("filter_id"):
        attempt("the board's filter", lambda: admin.delete(f"/rest/api/3/filter/{found}"))
    if state.get("project_id"):
        attempt(f"project {state['project_key']}",
                lambda: admin.delete(f"/rest/api/3/project/{state['project_id']}?enableUndo=false"))
    if scheme := state.get("workflow_scheme_id"):
        attempt("the workflow scheme", lambda: admin.delete(f"/rest/api/3/workflowscheme/{scheme}"))
    if workflow := state.get("workflow_id"):
        attempt("the workflow", lambda: admin.delete(f"/rest/api/3/workflow/{workflow}"))
    if itss := state.get("issue_type_screen_scheme_id"):
        attempt("the issue type screen scheme", lambda: admin.delete(f"/rest/api/3/issuetypescreenscheme/{itss}"))
    if scheme := state.get("screen_scheme_id"):
        attempt("the screen scheme", lambda: admin.delete(f"/rest/api/3/screenscheme/{scheme}"))
    if screen := state.get("issue_screen_id"):
        attempt("the issue screen", lambda: admin.delete(f"/rest/api/3/screens/{screen}"))
    if screen := state.get("fail_review_screen_id"):
        attempt("the Fail Review screen", lambda: admin.delete(f"/rest/api/3/screens/{screen}"))
    if role := state.get("reviewers_role_id"):
        attempt("the Reviewers role", lambda: admin.delete(f"/rest/api/3/role/{role}"))
    for status in state.get("created_statuses", []):
        attempt(f"status {status}", lambda s=status: admin.delete(f"/rest/api/3/statuses?id={s}"))
    for field in state.get("created_fields", []):
        # Jira answers 303 See Other: it accepted the delete and finishes it as a background task.
        attempt(f"field {field}", lambda f=field: admin.delete(f"/rest/api/3/field/{f}", ok=(200, 204, 303)))
    save_state({})


if __name__ == "__main__":
    try:
        main()
    except JiraError as err:
        sys.exit(f"Jira request failed: {err}")
