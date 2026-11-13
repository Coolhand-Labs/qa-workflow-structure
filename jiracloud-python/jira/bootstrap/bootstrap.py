"""Configure the Jira Cloud site for the demo. Safe to run again: each step checks before it creates.

`make demo` runs it once the listener is up in AKS, and `make bootstrap` re-runs it.

  1. Check both logins: the admin (you, also the reviewer) and the agent (a
     service account), and find their accountIds.
  2. Create the project (company-managed, unassigned by default) with its own
     issue screen, screen scheme and issue type screen scheme, so the demo's
     fields never land on the site's shared Default Screen. Jira's software
     project templates fail through the REST API on some sites (an asynchronous
     task that ends FAILED, leaving half-made schemes), so the project is made
     from schemes instead, and its Kanban board from a saved filter, with one
     column per workflow status.
  3. Create the statuses and the workflow (jira/cloud.json), with Pass Review
     and Fail Review restricted to the Reviewers role, a comment screen on Fail
     Review, and the ticket unassigned on entering Ready for Test Planning or
     Revising. Put the workflow on the project through its own workflow scheme.
  4. Create the custom fields and add them to the project's screens.
  5. Put you in the Reviewers role and the agent in the project's
     Administrators role (browse, edit, comment, attach, assign, transition).
  6. Register the webhook at https://<ingress>/jira/webhook, signed with the
     secret from Key Vault (WEBHOOK_SECRET), for this project's issues only.
  7. Create the seed stories in Backlog.

What it creates is recorded in .state/jira.json after every step, so a failed
run can be resumed and `make reset` (jira/bootstrap/destroy.py) removes exactly
that. Atlassian's REST APIs only: there is no setup wizard or license on Cloud.
"""

import json
import os
import pathlib
import sys
import time

from cloud_http import Jira, JiraError, cloud_id, load_state, log, save_state, site_url
from stories import read_story

HERE = pathlib.Path(__file__).resolve().parent
DEMO = HERE.parents[1]
REPO = pathlib.Path(os.environ.get("REPO_ROOT", DEMO.parent))
CONFIG = json.loads((HERE.parent / "cloud.json").read_text())

PROJECT_KEY = os.environ.get("JIRA_PROJECT_KEY") or "QA"
SEED_STORIES = [tuple(s) for s in CONFIG["seed_stories"]]

FIELD_TYPES = {
    "float": ("com.atlassian.jira.plugin.system.customfieldtypes:float",
              "com.atlassian.jira.plugin.system.customfieldtypes:exactnumber"),
    "textfield": ("com.atlassian.jira.plugin.system.customfieldtypes:textfield",
                  "com.atlassian.jira.plugin.system.customfieldtypes:textsearcher"),
    "datetime": ("com.atlassian.jira.plugin.system.customfieldtypes:datetime",
                 "com.atlassian.jira.plugin.system.customfieldtypes:datetimerange"),
}


# -- 1. Logins ---------------------------------------------------------------

def check_logins(admin, agent, state):
    me = admin.get("/rest/api/3/myself")
    bot = agent.get("/rest/api/3/myself")
    if me["accountId"] == bot["accountId"]:
        raise SystemExit("JIRA_AGENT_EMAIL/TOKEN log in as you. The agent needs its own Atlassian service account "
                         "(see the README).")
    state.update(admin_account_id=me["accountId"], agent_account_id=bot["accountId"])
    log(f"Logged in as {me.get('displayName')} (admin, reviewer) and {bot.get('displayName')} (agent).")
    return me["accountId"], bot["accountId"]


# -- 2. Project ----------------------------------------------------------------

def ensure_project(admin, lead, state):
    try:
        project = admin.get(f"/rest/api/3/project/{PROJECT_KEY}")
        if state.get("project_id") not in (None, project["id"]):
            raise SystemExit(f"Project {PROJECT_KEY} exists but isn't the one this demo created. "
                             f"Set JIRA_PROJECT_KEY to an unused key.")
        if "project_id" not in state:
            raise SystemExit(f"Project {PROJECT_KEY} already exists on this site and wasn't created by this demo. "
                             f"Set JIRA_PROJECT_KEY in .env to an unused key.")
        log(f"Project {PROJECT_KEY} exists.")
        return project
    except JiraError as err:
        if err.status != 404:
            raise
    cfg = CONFIG["project"]
    itss_id = ensure_issue_screens(admin, state)
    created = admin.post("/rest/api/3/project", {
        "key": PROJECT_KEY, "name": cfg["name"], "projectTypeKey": "software",
        "leadAccountId": lead, "assigneeType": "UNASSIGNED",
        "description": "Generated QA test plans from user stories (fictional demo content).",
        "issueTypeScheme": 10000,                    # the site's Default Issue Type Scheme: every type, Story included
        "issueTypeScreenScheme": int(itss_id),
        "permissionScheme": default_permission_scheme(admin),
    })
    state["project_id"] = str(created["id"])
    save_state(state)
    log(f"Created project {PROJECT_KEY}.")
    return admin.get(f"/rest/api/3/project/{PROJECT_KEY}")


def default_permission_scheme(admin):
    schemes = admin.get("/rest/api/3/permissionscheme")["permissionSchemes"]
    return next((s["id"] for s in schemes if s["name"] == "Default software scheme"), 0)


def ensure_issue_screens(admin, state):
    """The project's own issue screen (system fields; the custom fields are added later),
    in its own screen scheme and issue type screen scheme. Returns the latter's id."""
    names = CONFIG["issue_screens"]
    if not state.get("issue_screen_id"):
        screen = admin.post("/rest/api/3/screens", {"name": names["screen"],
                                                   "description": "The demo project's create, edit and view screen."})
        state["issue_screen_id"] = str(screen["id"])
        save_state(state)
        tab = admin.get(f"/rest/api/3/screens/{screen['id']}/tabs")[0]["id"]
        for field in CONFIG["issue_screens"]["system_fields"]:
            admin.post(f"/rest/api/3/screens/{screen['id']}/tabs/{tab}/fields", {"fieldId": field})
        log(f"Created screen {names['screen']}.")
    if not state.get("screen_scheme_id"):
        scheme = admin.post("/rest/api/3/screenscheme", {"name": names["screen_scheme"],
                                                         "screens": {"default": int(state["issue_screen_id"])}})
        state["screen_scheme_id"] = str(scheme["id"])
        save_state(state)
    if not state.get("issue_type_screen_scheme_id"):
        # Adopt one a crashed run made before it could record it.
        found = admin.get("/rest/api/3/issuetypescreenscheme?" + _q(queryString=names["issue_type_screen_scheme"]))
        itss = next((i for i in found.get("values", []) if i["name"] == names["issue_type_screen_scheme"]), None)
        if itss is None:
            itss = admin.post("/rest/api/3/issuetypescreenscheme", {
                "name": names["issue_type_screen_scheme"],
                "issueTypeMappings": [{"issueTypeId": "default", "screenSchemeId": state["screen_scheme_id"]}]})
        state["issue_type_screen_scheme_id"] = str(itss.get("id") or itss.get("issueTypeScreenSchemeId"))
        save_state(state)
    return state["issue_type_screen_scheme_id"]


def ensure_board(admin, state, project_id):
    """A Kanban board over the project's issues: a saved filter shared with the project, and the board."""
    if not state.get("filter_id"):
        found = admin.post("/rest/api/3/filter", {
            "name": f"{CONFIG['project']['name']} ({PROJECT_KEY}) board",
            "jql": f"project = {PROJECT_KEY} ORDER BY Rank ASC",
            "sharePermissions": [{"type": "project", "project": {"id": project_id}}]})
        state["filter_id"] = str(found["id"])
        save_state(state)
    if not state.get("board_id"):
        board = admin.post("/rest/agile/1.0/board", {
            "name": CONFIG["project"]["name"], "type": "kanban", "filterId": int(state["filter_id"]),
            "location": {"type": "project", "projectKeyOrId": PROJECT_KEY}})
        state["board_id"] = str(board["id"])
        save_state(state)
        log("Created the Kanban board.")
    return f"{site_url()}/jira/software/c/projects/{PROJECT_KEY}/boards/{state['board_id']}"


def ensure_board_columns(admin, state, status_ids):
    """One board column per status, in workflow order, so the demo can be watched on the board.

    A new board gets Jira's default columns (To Do, In Progress, Done), which
    lump the statuses together by category. Jira has no public REST API for
    board columns, so this uses the endpoint the board settings page uses,
    as jira-python does on Data Center.
    """
    board = int(state["board_id"])
    wanted = [(s["name"], status_ids[s["name"]]) for s in CONFIG["statuses"]]
    model = admin.get(f"/rest/greenhopper/1.0/rapidviewconfig/editmodel.json?rapidViewId={board}")
    current = [(c["name"], [str(m["id"]) for m in c["mappedStatuses"]])
               for c in model["rapidListConfig"]["mappedColumns"] if not c["isKanPlanColumn"]]
    if current == [(name, [sid]) for name, sid in wanted]:
        return
    admin.put("/rest/greenhopper/1.0/rapidviewconfig/columns", {
        "rapidViewId": board, "currentStatisticsField": {"id": "issueCount_"},
        "mappedColumns": [{"name": name, "min": "", "max": "", "isKanPlanColumn": False, "mappedStatuses": [{"id": sid}]}
                          for name, sid in wanted]})
    log("Set the board's columns to the workflow statuses.")


# -- 3. Statuses, workflow, scheme ---------------------------------------------

def find_global_status(admin, name):
    found = admin.get("/rest/api/3/statuses/search?" + _q(searchString=name, maxResults=200))
    for status in found.get("values", []):
        if status["name"].lower() == name.lower() and (status.get("scope") or {}).get("type", "GLOBAL") == "GLOBAL":
            return status
    return None


def ensure_statuses(admin, state):
    ids = {}
    created = state.setdefault("created_statuses", [])
    for spec in CONFIG["statuses"]:
        status = find_global_status(admin, spec["name"])
        if status is None:
            status = admin.post("/rest/api/3/statuses", {
                "scope": {"type": "GLOBAL"},
                "statuses": [{"name": spec["name"], "statusCategory": spec["category"], "description": spec["description"]}],
            })[0]
            created.append(str(status["id"]))
            save_state(state)
            log(f"Created status {spec['name']}.")
        ids[spec["name"]] = str(status["id"])
    return ids


def ensure_fail_review_screen(admin, state):
    name = CONFIG["fail_review_screen"]
    found = admin.get("/rest/api/3/screens?" + _q(queryString=name, maxResults=50))
    for screen in found.get("values", []):
        if screen["name"] == name:
            return str(screen["id"])
    screen = admin.post("/rest/api/3/screens", {
        "name": name, "description": "Fail Review's transition screen: the reviewer's comment box."})
    state["fail_review_screen_id"] = str(screen["id"])
    save_state(state)
    log(f"Created screen {name}.")
    return str(screen["id"])


def ensure_reviewers_role(admin, state):
    spec = CONFIG["roles"]["reviewers"]
    for role in admin.get("/rest/api/3/role"):
        if role["name"] == spec["name"]:
            return str(role["id"])
    role = admin.post("/rest/api/3/role", {"name": spec["name"], "description": spec["description"]})
    state["reviewers_role_id"] = str(role["id"])
    save_state(state)
    log(f"Created project role {spec['name']}.")
    return str(role["id"])


def workflow_payload(status_ids, reviewers_role_id, screen_id):
    """The bulk workflow API's create request (POST /rest/api/3/workflows/create)."""
    wf = CONFIG["workflow"]
    statuses = CONFIG["statuses"]
    ref = {s["name"]: status_ids[s["name"]] for s in statuses}

    def transition(t):
        out = {
            "id": t["id"], "name": t["name"], "description": t["description"], "type": "DIRECTED",
            "toStatusReference": ref[t["to"]],
            "links": [{"fromStatusReference": ref[t["from"]], "fromPort": 0, "toPort": 1}],
            "actions": [], "validators": [], "triggers": [], "properties": {},
        }
        if t.get("unassign"):
            # Entering the status unassigns the ticket, so the agent can pick it up.
            out["actions"].append({"ruleKey": "system:change-assignee", "parameters": {"type": "to-unassigned"}})
        if t.get("reviewers_only"):
            out["conditions"] = {"operation": "ALL", "conditions": [
                {"ruleKey": "system:restrict-issue-transition", "parameters": {"roleIds": reviewers_role_id}}]}
        if t.get("screen"):
            # A transition screen is what gives Fail Review a comment box.
            out["transitionScreen"] = {"ruleKey": "system:transition-screen", "parameters": {"screenId": screen_id}}
        return out

    return {
        "scope": {"type": "GLOBAL"},
        "statuses": [{"id": ref[s["name"]], "name": s["name"], "statusCategory": s["category"],
                      "statusReference": ref[s["name"]]} for s in statuses],
        "workflows": [{
            "name": wf["name"], "description": wf["description"],
            "startPointLayout": {"x": -120, "y": 0},
            "statuses": [{"statusReference": ref[s["name"]], "properties": {}, "layout": {"x": i * 220, "y": 0}}
                         for i, s in enumerate(statuses)],
            "transitions": [{"id": "1", "name": "Create", "description": "", "type": "INITIAL",
                             "toStatusReference": ref[wf["initial"]], "links": [], "actions": [],
                             "validators": [], "triggers": [], "properties": {}}]
                           + [transition(t) for t in wf["transitions"]],
        }],
    }


def ensure_workflow(admin, state, status_ids, reviewers_role_id, screen_id):
    name = CONFIG["workflow"]["name"]
    found = admin.get("/rest/api/3/workflows/search?" + _q(queryString=name, maxResults=50))
    for workflow in found.get("values", []):
        if workflow["name"] == name:
            return workflow["id"]["entityId"] if isinstance(workflow["id"], dict) else workflow["id"]
    payload = workflow_payload(status_ids, reviewers_role_id, screen_id)
    check = admin.post("/rest/api/3/workflows/create/validation",
                       {"payload": payload, "validationOptions": {"levels": ["ERROR"]}})
    errors = check.get("errors") or []
    if errors:
        raise SystemExit("Jira rejected the workflow:\n" + "\n".join(f"  - {e.get('message')} ({e.get('elementReference')})"
                                                                     for e in errors))
    created = admin.post("/rest/api/3/workflows/create", payload)
    workflow_id = created["workflows"][0]["id"]
    state["workflow_id"] = workflow_id
    state["workflow_name"] = name
    save_state(state)
    log(f"Created workflow {name}.")
    return workflow_id


def ensure_workflow_scheme(admin, state, project_id):
    name = f"{PROJECT_KEY}: QA Test Planning"
    current = admin.get("/rest/api/3/workflowscheme/project?" + _q(projectId=project_id))
    for item in current.get("values", []):
        scheme = item.get("workflowScheme") or {}
        if scheme.get("name") == name:
            return str(scheme["id"])
    if "workflow_scheme_id" in state:
        scheme_id = state["workflow_scheme_id"]
    else:
        scheme = admin.post("/rest/api/3/workflowscheme", {
            "name": name, "description": "The QA test planning demo's workflow for every issue type.",
            "defaultWorkflow": CONFIG["workflow"]["name"]})
        scheme_id = str(scheme["id"])
        state["workflow_scheme_id"] = scheme_id
        save_state(state)
        log(f"Created workflow scheme {name}.")
    # Switching a project's workflow scheme is an asynchronous task.
    result = admin.request("PUT", "/rest/api/3/workflowscheme/project",
                           {"projectId": project_id, "workflowSchemeId": scheme_id}, ok=(200, 202, 204, 303))
    if isinstance(result, dict) and result.get("self"):
        admin.wait_for_task(result["self"], "switching the project's workflow scheme")
    log(f"Project {PROJECT_KEY} uses the QA Test Planning workflow.")
    return scheme_id


# -- 4. Fields -----------------------------------------------------------------

def ensure_fields(admin, state, project_id):
    specs = json.loads((HERE.parent / "fields" / "fields.json").read_text())["fields"]
    existing = {f["name"]: f["id"] for f in admin.get("/rest/api/3/field") if f.get("custom")}
    created = state.setdefault("created_fields", [])
    ids = []
    for spec in specs:
        field_id = existing.get(spec["name"])
        if field_id is None:
            type_key, searcher = FIELD_TYPES[spec["type"]]
            field_id = admin.post("/rest/api/3/field", {"name": spec["name"], "description": spec["description"],
                                                        "type": type_key, "searcherKey": searcher})["id"]
            created.append(field_id)
            save_state(state)
            log(f"Created field {spec['name']}.")
        ids.append(field_id)
    for screen_id in project_screens(admin, project_id):
        tabs = admin.get(f"/rest/api/3/screens/{screen_id}/tabs")
        if not tabs:
            continue
        on_screen = {f["id"] for tab in tabs for f in admin.get(f"/rest/api/3/screens/{screen_id}/tabs/{tab['id']}/fields")}
        for field_id in ids:
            if field_id not in on_screen:
                admin.post(f"/rest/api/3/screens/{screen_id}/tabs/{tabs[0]['id']}/fields", {"fieldId": field_id})
    log("Custom fields are on the project's screens.")


def project_screens(admin, project_id):
    """Every screen the project's issue types use (create, edit, view, default)."""
    found = admin.get("/rest/api/3/issuetypescreenscheme/project?" + _q(projectId=project_id))
    screens = set()
    for item in found.get("values", []):
        scheme_id = item["issueTypeScreenScheme"]["id"]
        mappings = admin.get("/rest/api/3/issuetypescreenscheme/mapping?" + _q(issueTypeScreenSchemeId=scheme_id))
        for screen_scheme_id in {m["screenSchemeId"] for m in mappings.get("values", [])}:
            for scheme in admin.get("/rest/api/3/screenscheme?" + _q(id=screen_scheme_id)).get("values", []):
                screens.update(str(s) for s in (scheme.get("screens") or {}).values())
    return sorted(screens)


# -- 5. Roles ------------------------------------------------------------------

def ensure_role_members(admin, project_id, reviewers_role_id, admin_id, agent_id):
    roles = admin.get(f"/rest/api/3/project/{project_id}/role")
    agent_role = roles.get(CONFIG["roles"]["agent_role"])
    if agent_role is None:
        raise SystemExit(f"Project {PROJECT_KEY} has no {CONFIG['roles']['agent_role']} role.")
    for role_url, account in ((agent_role, agent_id), (f"/rest/api/3/project/{project_id}/role/{reviewers_role_id}", admin_id)):
        path = role_url.split("/rest/", 1)[-1]
        role = admin.get(f"/rest/{path}")
        if any(a.get("actorUser", {}).get("accountId") == account for a in role.get("actors", [])):
            continue
        admin.post(f"/rest/{path}", {"user": [account]})
    log("You are in the Reviewers role; the agent is in the project's Administrators role.")


# -- 6. Webhook ----------------------------------------------------------------

def ensure_webhook(admin, state, url, secret):
    spec = CONFIG["webhook"]
    # No JQL filter: Jira Cloud checks a filter against its search index, which lags behind
    # writes, so a filtered webhook silently drops most events for a just-changed issue (6 of
    # 7 in a test on Nov 13, 2026). The listener ignores other projects' issues itself.
    body = {"name": spec["name"], "url": url, "events": spec["events"], "excludeBody": False, "enabled": True,
            "filters": {"issue-related-events-section": ""}, "secret": secret}
    hook_id = state.get("webhook_id")
    if hook_id:
        try:
            admin.put(f"/rest/webhooks/1.0/webhook/{hook_id}", body)
            log(f"Webhook points at {url}.")
            return
        except JiraError as err:
            if err.status != 404:
                raise
    created = admin.post("/rest/webhooks/1.0/webhook", body)
    state["webhook_id"] = created["self"].rstrip("/").rsplit("/", 1)[-1]
    state["webhook_url"] = url
    save_state(state)
    log(f"Registered the webhook at {url}.")


# -- 7. Seed stories -----------------------------------------------------------

def ensure_seed_stories(admin, issue_type):
    stories = []
    for filename, label in SEED_STORIES:
        summary, description = read_story(REPO / "stories" / "seed" / filename)
        found = admin.post("/rest/api/3/search/jql", {"jql": f'project = {PROJECT_KEY} AND labels = "{label}"',
                                                      "fields": ["status"], "maxResults": 1})
        if found.get("issues"):
            stories.append((found["issues"][0]["key"], summary))
            continue
        issue = admin.post("/rest/api/2/issue", {"fields": {
            "project": {"key": PROJECT_KEY}, "issuetype": {"name": issue_type},
            "summary": summary, "description": description, "labels": [label]}})
        stories.append((issue["key"], summary))
        log(f"Created seed story {issue['key']}: {summary}")
    return stories


def _q(**params):
    from urllib.parse import urlencode
    return urlencode(params)


def main():
    webhook_url = os.environ.get("WEBHOOK_URL")
    secret = os.environ.get("WEBHOOK_SECRET")
    if not webhook_url or not secret:
        raise SystemExit("WEBHOOK_URL and WEBHOOK_SECRET must be set (make demo does this).")
    state = load_state()
    if state.get("project_key") not in (None, PROJECT_KEY):
        raise SystemExit(f"This demo set up project {state['project_key']}, but JIRA_PROJECT_KEY is now {PROJECT_KEY}. "
                         f"Run make reset first, or set it back.")
    state["project_key"] = PROJECT_KEY
    state["site"] = site_url()
    state["cloud_id"] = cloud_id()
    admin = Jira.admin()
    agent = Jira.agent(state["cloud_id"])

    admin_id, agent_id = check_logins(admin, agent, state)
    save_state(state)
    project = ensure_project(admin, admin_id, state)
    project_id = str(project["id"])
    status_ids = ensure_statuses(admin, state)
    screen_id = ensure_fail_review_screen(admin, state)
    reviewers_role_id = ensure_reviewers_role(admin, state)
    ensure_workflow(admin, state, status_ids, reviewers_role_id, screen_id)
    ensure_workflow_scheme(admin, state, project_id)
    ensure_fields(admin, state, project_id)
    ensure_role_members(admin, project_id, reviewers_role_id, admin_id, agent_id)
    ensure_webhook(admin, state, webhook_url, secret)
    stories = ensure_seed_stories(admin, CONFIG["project"]["issue_type"])
    state["board_url"] = ensure_board(admin, state, project_id)
    ensure_board_columns(admin, state, status_ids)
    state["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    save_state(state)

    log("")
    log(f"Jira is ready: {state['board_url']}")
    for key, summary in stories:
        log(f"  {key}  {summary}  (Backlog: use Start Test Planning to start)")


if __name__ == "__main__":
    try:
        main()
    except JiraError as err:
        sys.exit(f"Jira request failed: {err}")
