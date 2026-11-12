"""Configure a fresh Jira Data Center for the QA test planning demo.

Run by `make demo` (as the `bootstrap` service in docker-compose.yml).
Every step checks what already exists first, so running it again is safe
and changes nothing.

Steps:
  1. Wait for Jira, then run the setup wizard with the timebomb license.
  2. Create the demo users and the Reviewers project role.
  3. Create the QA project, statuses, the Fail Review screen and the
     workflow, and attach the workflow to the project.
     New issues start unassigned.
  4. Create the custom fields and add them to the project's screens, and
     give the project board one column per workflow status.
  5. Register the webhook to the listener, signed with a shared secret.
  6. Create the agent's personal access token for the listener.
  7. Create the seed stories in Backlog (stories/seed/, see SEED_STORIES).

Generated secrets (agent token, webhook secret, cached license key) go in
.state/, which is gitignored.
"""

import json
import os
import pathlib
import re
import secrets
import sys
import time

from jira_http import JiraError, JiraHttp
from license import get_license_key
from stories import read_story

REPO = pathlib.Path(__file__).resolve().parents[2]
JIRA_DIR = REPO / "jira"
STATE_DIR = pathlib.Path(os.environ.get("STATE_DIR", REPO / ".state"))

JIRA_URL = os.environ.get("JIRA_URL", "http://localhost:8280")
JIRA_BASE_URL = os.environ.get("JIRA_BASE_URL", "http://localhost:8280")
LISTENER_WEBHOOK_URL = os.environ.get("LISTENER_WEBHOOK_URL", "http://listener:8000/jira/webhook")

ADMIN = ("admin", os.environ.get("JIRA_ADMIN_PASSWORD", "admin-demo"))
AGENT = ("qa-agent", os.environ.get("JIRA_AGENT_PASSWORD", "agent-demo"))
REVIEWER = ("reviewer", os.environ.get("JIRA_REVIEWER_PASSWORD", "reviewer-demo"))

PROJECT_KEY = "QA"
PROJECT_NAME = "QA Test Planning"
WORKFLOW_NAME = "QA Test Planning Workflow"
SCHEME_NAME = "QA Test Planning Scheme"
REVIEWERS_ROLE = "Reviewers"
FAIL_REVIEW_SCREEN = "QA: Fail Review Screen"
# Stories created in Backlog at startup, in this order (so the sample story
# stays QA-1). Each has its own label, which is how a rerun finds it.
SEED_STORIES = [
    ("sample-story.md", "demo-sample"),
    ("formulary-prescribing.md", "demo-seed-formulary"),
    ("on-demand-consult.md", "demo-seed-on-demand"),
]

FIELD_TYPES = {
    "float": ("com.atlassian.jira.plugin.system.customfieldtypes:float",
              "com.atlassian.jira.plugin.system.customfieldtypes:exactnumber"),
    "textfield": ("com.atlassian.jira.plugin.system.customfieldtypes:textfield",
                  "com.atlassian.jira.plugin.system.customfieldtypes:textsearcher"),
    "datetime": ("com.atlassian.jira.plugin.system.customfieldtypes:datetime",
                 "com.atlassian.jira.plugin.system.customfieldtypes:datetimerange"),
}

def post_functions(unassign=False):
    # Unassigning has to run before the change history is written, like
    # Jira's own "Update Issue Field" post-function added in the UI.
    unassign_fn = [("com.atlassian.jira.workflow.function.issue.UpdateIssueFieldFunction",
                    '<arg name="field.name">assignee</arg><arg name="field.value"></arg>')]
    return "".join(
        f'<function type="class"><arg name="class.name">{cls}</arg>{extra}</function>'
        for cls, extra in [
            ("com.atlassian.jira.workflow.function.issue.UpdateIssueStatusFunction", ""),
            ("com.atlassian.jira.workflow.function.misc.CreateCommentFunction", ""),
            *(unassign_fn if unassign else []),
            ("com.atlassian.jira.workflow.function.issue.GenerateChangeHistoryFunction", ""),
            ("com.atlassian.jira.workflow.function.issue.IssueReindexFunction", ""),
            ("com.atlassian.jira.workflow.function.event.FireIssueEventFunction", '<arg name="eventTypeId">13</arg>'),
        ]
    )


def log(message):
    print(f"[bootstrap] {message}", flush=True)


def wait_for(check, what, timeout=900, interval=5):
    start = time.time()
    last_note = 0
    while True:
        result = check()
        if result:
            return result
        elapsed = time.time() - start
        if elapsed > timeout:
            raise SystemExit(f"Timed out after {int(elapsed)}s waiting for {what}.")
        if elapsed - last_note >= 30:
            log(f"Still waiting for {what} ({int(elapsed)}s)...")
            last_note = elapsed
        time.sleep(interval)


def jira_state(jira):
    resp = jira.get("/status", ok=None)
    if resp.status == 200:
        try:
            return resp.json().get("state")
        except ValueError:
            return None
    return None


# 1. Setup wizard ----------------------------------------------------------

def wizard_steps():
    username, password = ADMIN
    return {
        "SetupApplicationProperties": lambda: {
            "title": "QA Demo Jira", "mode": "private", "baseURL": JIRA_BASE_URL, "nextStep": "true"},
        "SetupLicense": lambda: {"setupLicenseKey": get_license_key(STATE_DIR / "jira.license")},
        "SetupAdminAccount": lambda: {
            "fullname": "Demo Admin", "email": "admin@example.com",
            "username": username, "password": password, "confirm": password},
        "SetupMailNotifications": lambda: {"noemail": "true", "analytics-enabled": "false"},
    }


def run_setup_wizard(jira):
    """Complete the setup wizard.

    Loading "/" first matters: it goes through Jira's database step, which
    loads Jira's default data before the wizard continues. After that, each
    submitted step returns the page for the next one.
    """
    log("Jira is on its first run; running the setup wizard.")
    steps = wizard_steps()

    def first_step_url():
        # Right after reporting FIRST_RUN, Jira can still be initializing and
        # "/" doesn't lead to the wizard yet. Wait until it does.
        url = jira.get("/", ok=None).url
        return url if any(f"/{name}" in url for name in steps) else None

    current = wait_for(first_step_url, "the setup wizard to open")
    for _ in range(len(steps) + 2):
        step = next((name for name in steps if f"/{name}" in current), None)
        if step is None:
            if jira_state(jira) == "FIRST_RUN" and "Setup" in current:
                raise SystemExit(f"Setup wizard: unexpected step {current}")
            log("Setup wizard finished.")
            return
        result = jira.submit_form(f"/secure/{step}!default.jspa", f"/secure/{step}.jspa", steps[step]())
        if f"/{step}" in result.url and step != "SetupAdminAccount":
            # Jira re-shows a step's own page when it rejects the input.
            if step == "SetupLicense":
                raise SystemExit("Setup wizard: Jira rejected the license key. See the README section on the license.")
            raise SystemExit(f"Setup wizard: Jira rejected the {step} step.")
        log(f"Setup wizard: {step} done.")
        current = result.url
        # The admin step's response URL is still SetupAdminAccount.jspa even
        # though it shows the mail page; tell the two apart by the form.
        if step == "SetupAdminAccount" and "noemail" in result.input_names():
            current = "/secure/SetupMailNotifications"
    raise SystemExit("Setup wizard didn't finish; open Jira in a browser to see where it stopped.")


def admin_client():
    """Log in as admin once Jira's admin APIs are up; returns the session.

    After a start, plugins keep loading for a minute or so and their REST
    endpoints return 503. Finishing the setup wizard also restarts parts of
    Jira and drops existing sessions, so each attempt logs in afresh.
    """
    def attempt():
        client = JiraHttp(JIRA_URL)
        login = client.request("POST", "/rest/auth/1/session", ok=None,
                               json_body={"username": ADMIN[0], "password": ADMIN[1]})
        if login.status != 200:
            return None
        for path in ("/rest/api/2/myself", "/rest/jira-webhook/1.0/webhooks",
                     "/rest/plugins/applications/1.0/installed/jira-software/license"):
            if client.get(path, ok=None).status != 200:
                return None
        return client
    return wait_for(attempt, "Jira's admin APIs")


def report_license(jira):
    lic = jira.get("/rest/plugins/applications/1.0/installed/jira-software/license").json()
    expires = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(lic["expiryDate"] / 1000))
    if lic.get("expired") or not lic.get("valid"):
        log(f"WARNING: the Jira license has expired ({expires}). Run `make restart-jira` for a fresh 3 hours.")
    else:
        log(f"License valid until {expires} (3 hours after Jira started; `make restart-jira` renews it).")


# 2. Users and roles ---------------------------------------------------------

def ensure_user(jira, username, password, display_name, email):
    if jira.get(f"/rest/api/2/user?username={username}", ok=None).status == 200:
        return
    jira.post_json("/rest/api/2/user", {
        "name": username, "password": password, "emailAddress": email,
        "displayName": display_name, "applicationKeys": ["jira-software"],
    })
    log(f"Created user {username}.")


def ensure_role(jira, name, description):
    for role in jira.get("/rest/api/2/role").json():
        if role["name"] == name:
            return role["id"]
    role = jira.post_json("/rest/api/2/role", {"name": name, "description": description}).json()
    log(f"Created project role {name}.")
    return role["id"]


# 3. Project, statuses, workflow --------------------------------------------

def ensure_project(jira):
    if jira.get(f"/rest/api/2/project/{PROJECT_KEY}", ok=None).status == 200:
        return jira.get(f"/rest/api/2/project/{PROJECT_KEY}").json()
    jira.post_json("/rest/api/2/project", {
        "key": PROJECT_KEY, "name": PROJECT_NAME, "projectTypeKey": "software",
        "projectTemplateKey": "com.pyxis.greenhopper.jira:gh-kanban-template", "lead": ADMIN[0],
    })
    log(f"Created project {PROJECT_KEY}.")
    return jira.get(f"/rest/api/2/project/{PROJECT_KEY}").json()


def ensure_unassigned_by_default(jira):
    """New issues start unassigned, not with the project lead.

    People and the agent act as different users: the agent assigns itself
    only to unassigned tickets while it works on them, so tickets must
    start unassigned. That needs Jira's "Allow unassigned issues" setting,
    which is on in a fresh Jira; its REST property can't be read on Data
    Center 11, so check the admin page.
    """
    page = re.sub(r"<[^>]+>", " ", jira.get("/secure/admin/ViewApplicationProperties.jspa").body)
    if not re.search(r"Allow unassigned issues\s+ON", re.sub(r"\s+", " ", page)):
        raise SystemExit("Jira's 'Allow unassigned issues' setting is off. Turn it on under Administration > "
                         "System > General configuration, then run `make bootstrap` again.")
    if jira.get(f"/rest/api/2/project/{PROJECT_KEY}").json().get("assigneeType") != "UNASSIGNED":
        jira.put_json(f"/rest/api/2/project/{PROJECT_KEY}", {"assigneeType": "UNASSIGNED"})
        log(f"Set {PROJECT_KEY}'s default assignee to Unassigned.")


def status_ids(jira):
    """Map status name to ID, read from the admin page.

    /rest/api/2/status only lists statuses already used by a workflow,
    so it can't see newly created ones.
    """
    page = jira.get("/secure/admin/ViewStatuses.jspa").body
    ids = {}
    for row in re.findall(r"<tr\b.*?</tr>", page, re.S):
        sid = re.search(r'id="edit_(\d+)"', row)
        name = re.search(r"<td>\s*<b>([^<]+)</b>", row)
        if sid and name:
            ids[name.group(1).strip()] = sid.group(1)
    return ids


def ensure_statuses(jira):
    wanted = json.loads((JIRA_DIR / "workflow" / "statuses.json").read_text())["statuses"]
    existing = status_ids(jira)
    for status in wanted:
        if status["name"] in existing:
            continue
        jira.submit_form("/secure/admin/AddStatus!default.jspa", "/secure/admin/AddStatus.jspa", {
            "name": status["name"], "description": status["description"],
            "statusCategory": str(status["category"]), "Add": "Add",
        })
        log(f"Created status {status['name']}.")
    ids = status_ids(jira)
    missing = [s["name"] for s in wanted if s["name"] not in ids] + [n for n in ["Backlog"] if n not in ids]
    if missing:
        raise SystemExit(f"Statuses missing after creation: {missing}")
    return ids


def ensure_fail_review_screen(jira):
    """An empty transition screen: Jira adds the comment box to it."""
    def find():
        return next((s["id"] for s in jira.get("/rest/api/2/screens").json() if s["name"] == FAIL_REVIEW_SCREEN), None)
    screen_id = find()
    if screen_id is None:
        # No REST endpoint creates screens in Data Center; use the admin form.
        jira.submit_form("/secure/admin/AddNewFieldScreen.jspa", "/secure/admin/AddFieldScreen.jspa", {
            "fieldScreenName": FAIL_REVIEW_SCREEN,
            "fieldScreenDescription": "Shown on Fail Review so the reviewer can say what to change.",
            "Add": "Add",
        })
        screen_id = find()
        if screen_id is None:
            raise SystemExit("Couldn't create the Fail Review screen.")
        log(f"Created screen {FAIL_REVIEW_SCREEN}.")
    return screen_id


def render_workflow(ids, role_id, screen_id):
    xml = (JIRA_DIR / "workflow" / "qa-test-planning.xml").read_text()
    # The template's comments mention the placeholder syntax; drop them first.
    xml = re.sub(r"<!--.*?-->", "", xml, flags=re.S)
    xml = xml.replace("{{standard-post-functions}}", post_functions())
    xml = xml.replace("{{unassign-post-functions}}", post_functions(unassign=True))
    xml = xml.replace(f"{{{{role:{REVIEWERS_ROLE}}}}}", str(role_id))
    xml = xml.replace(f"{{{{screen:{FAIL_REVIEW_SCREEN}}}}}", str(screen_id))
    xml = re.sub(r"\{\{status:([^}]+)\}\}", lambda m: ids[m.group(1)], xml)
    leftover = re.findall(r"\{\{[^}]+\}\}", xml)
    if leftover:
        raise SystemExit(f"Unfilled placeholders in the workflow template: {leftover}")
    return xml


def ensure_workflow(jira, ids, role_id, screen_id):
    # Only imports when the workflow doesn't exist yet. Jira can't replace an
    # active workflow in place, so after changing the template run `make reset`.
    names = [w["name"] for w in jira.get("/rest/api/2/workflow").json()]
    if WORKFLOW_NAME in names:
        return
    jira.submit_form("/secure/admin/workflows/ImportWorkflowFromXml!default.jspa",
                     "/secure/admin/workflows/ImportWorkflowFromXml.jspa", {
                         "name": WORKFLOW_NAME,
                         "description": "QA test planning (imported by bootstrap from jira/workflow/)",
                         "workflowXML": render_workflow(ids, role_id, screen_id),
                     })
    names = [w["name"] for w in jira.get("/rest/api/2/workflow").json()]
    if WORKFLOW_NAME not in names:
        raise SystemExit("Workflow import failed; check the workflow template.")
    log(f"Imported workflow {WORKFLOW_NAME}.")


def current_scheme_name(jira):
    return jira.get(f"/rest/projectconfig/latest/workflowscheme/{PROJECT_KEY}").json().get("name")


def ensure_workflow_scheme(jira, project_id):
    if current_scheme_name(jira) == SCHEME_NAME:
        return
    scheme = jira.post_json("/rest/api/2/workflowscheme",
                            {"name": SCHEME_NAME, "description": "QA test planning",
                             "defaultWorkflow": WORKFLOW_NAME}).json()
    # Attaching a scheme to a project has no REST endpoint; it's a two-step admin form.
    query = f"projectId={project_id}&schemeId={scheme['id']}"
    jira.submit_form(f"/secure/project/SelectProjectWorkflowScheme!default.jspa?projectId={project_id}",
                     "/secure/project/SelectProjectWorkflowSchemeStep2!default.jspa",
                     {"projectId": project_id, "schemeId": scheme["id"], "Associate": "Associate"})
    jira.submit_form(f"/secure/project/SelectProjectWorkflowSchemeStep2!default.jspa?{query}",
                     "/secure/project/SelectProjectWorkflowSchemeStep2.jspa", {"Associate": "Associate"})
    wait_for(lambda: current_scheme_name(jira) == SCHEME_NAME, "the workflow scheme to attach", timeout=120)
    log(f"Attached {SCHEME_NAME} to project {PROJECT_KEY}.")


def ensure_project_role_members(jira, role_id, usernames):
    role = jira.get(f"/rest/api/2/project/{PROJECT_KEY}/role/{role_id}").json()
    present = {actor.get("name") for actor in role.get("actors", [])}
    missing = [u for u in usernames if u not in present]
    if missing:
        jira.post_json(f"/rest/api/2/project/{PROJECT_KEY}/role/{role_id}", {"user": missing})
        log(f"Added {', '.join(missing)} to the {REVIEWERS_ROLE} role in {PROJECT_KEY}.")


# 4. Custom fields -----------------------------------------------------------

def ensure_fields(jira):
    wanted = json.loads((JIRA_DIR / "fields" / "fields.json").read_text())["fields"]
    existing = {f["name"]: f["id"] for f in jira.get("/rest/api/2/field").json() if f.get("custom")}
    for field in wanted:
        if field["name"] in existing:
            continue
        type_key, searcher = FIELD_TYPES[field["type"]]
        created = jira.post_json("/rest/api/2/field", {
            "name": field["name"], "description": field["description"],
            "type": type_key, "searcherKey": searcher,
        }).json()
        existing[field["name"]] = created["id"]
        log(f"Created custom field {field['name']}.")
    return {f["name"]: existing[f["name"]] for f in wanted}


def project_screens(jira):
    # Without paging parameters this returns a plain list of every screen.
    screens = jira.get("/rest/api/2/screens").json()
    # The Fail Review screen stays empty so the reviewer only sees the comment box.
    return [s for s in screens if s["name"].startswith(f"{PROJECT_KEY}:") and s["name"] != FAIL_REVIEW_SCREEN]


def ensure_fields_on_screens(jira, field_ids):
    for screen in project_screens(jira):
        tabs = jira.get(f"/rest/api/2/screens/{screen['id']}/tabs").json()
        tab_id = tabs[0]["id"]
        on_screen = {f["id"] for f in jira.get(f"/rest/api/2/screens/{screen['id']}/tabs/{tab_id}/fields").json()}
        for name, fid in field_ids.items():
            if fid not in on_screen:
                jira.post_json(f"/rest/api/2/screens/{screen['id']}/tabs/{tab_id}/fields", {"fieldId": fid})
                log(f"Added {name} to screen {screen['name']}.")


# 5. Webhook -----------------------------------------------------------------

def ensure_board_columns(jira, ids):
    """One board column per status, in workflow order, so the demo can be watched on the board.

    The Kanban project template's board has its own columns (Selected for
    Development, In Progress, Done), which would leave our statuses off the
    board. Jira Data Center has no public REST API for board columns, so
    this uses the endpoint the board settings page uses.
    """
    board = jira.get(f"/rest/agile/1.0/board?projectKeyOrId={PROJECT_KEY}").json()["values"][0]["id"]
    statuses = json.loads((JIRA_DIR / "workflow" / "statuses.json").read_text())["statuses"]
    wanted = [("Backlog", ids["Backlog"])] + [(st["name"], ids[st["name"]]) for st in statuses]
    model = jira.get(f"/rest/greenhopper/1.0/rapidviewconfig/editmodel.json?rapidViewId={board}").json()
    current = [(c["name"], [m["id"] for m in c["mappedStatuses"]])
               for c in model["rapidListConfig"]["mappedColumns"] if not c["isKanPlanColumn"]]
    if current == [(name, [sid]) for name, sid in wanted]:
        return board
    jira.put_json("/rest/greenhopper/1.0/rapidviewconfig/columns", {
        "rapidViewId": board, "currentStatisticsField": {"id": "issueCount_"},
        "mappedColumns": [{"name": name, "min": "", "max": "", "isKanPlanColumn": False, "mappedStatuses": [{"id": sid}]}
                          for name, sid in wanted],
    })
    log("Set the board's columns to the workflow statuses.")
    return board


def webhook_secret():
    path = STATE_DIR / "webhook_secret"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_hex(32))
    return path.read_text().strip()


def ensure_webhook(jira):
    spec = json.loads((JIRA_DIR / "webhooks" / "webhooks.json").read_text())["webhooks"][0]
    body = {
        "name": spec["name"],
        "url": spec["url"].replace("${LISTENER_WEBHOOK_URL}", LISTENER_WEBHOOK_URL),
        "events": spec["events"],
        # Jira signs each delivery with SECRET (HMAC-SHA256 in X-Hub-Signature).
        "configuration": {"FILTERS": spec["jql"], "EXCLUDE_BODY": "false", "SECRET": webhook_secret()},
        "active": True,
    }
    for hook in jira.get("/rest/jira-webhook/1.0/webhooks").json():
        if hook["name"] == spec["name"]:
            current = (hook["url"], hook.get("configuration", {}).get("SECRET"))
            if current != (body["url"], body["configuration"]["SECRET"]):
                jira.put_json(f"/rest/jira-webhook/1.0/webhooks/{hook['id']}", body)
                log(f"Updated webhook {spec['name']} ({body['url']}, signed).")
            return hook
    hook = jira.post_json("/rest/jira-webhook/1.0/webhooks", body).json()
    log(f"Registered webhook {spec['name']} -> {body['url']} (signed).")
    return hook


# 6. Agent token -------------------------------------------------------------

def ensure_agent_token():
    path = STATE_DIR / "agent.token"
    if path.exists():
        token = path.read_text().strip()
        if JiraHttp(JIRA_URL, token=token).get("/rest/api/2/myself", ok=None).status == 200:
            return
    agent = JiraHttp(JIRA_URL)
    agent.login(*AGENT)
    created = agent.post_json("/rest/pat/latest/tokens", {"name": "qa-listener", "expirationDuration": 90}).json()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(created["rawToken"])
    path.chmod(0o600)
    log("Created the agent's personal access token (.state/agent.token).")


# 7. Seed stories ------------------------------------------------------------

def ensure_seed_stories(jira):
    """Create each seed story unless one with its label exists. Returns [(key, summary)]."""
    stories = []
    for filename, label in SEED_STORIES:
        summary, description = read_story(REPO / "stories" / "seed" / filename)
        jql = f'project = {PROJECT_KEY} AND labels = "{label}"'
        found = jira.post_json("/rest/api/2/search", {"jql": jql, "fields": ["status", "assignee"],
                                                       "maxResults": 1}).json()
        if found["total"]:
            issue = found["issues"][0]
            # Installs from before Oct 22, 2026 assigned new issues to the
            # project lead; seed stories still waiting in Backlog are unassigned.
            if (issue["fields"]["status"]["name"] == "Backlog"
                    and (issue["fields"].get("assignee") or {}).get("name") == ADMIN[0]):
                jira.put_json(f"/rest/api/2/issue/{issue['key']}/assignee", {"name": None})
                log(f"Unassigned seed story {issue['key']}.")
            stories.append((issue["key"], summary))
            continue
        issue = jira.post_json("/rest/api/2/issue", {"fields": {
            "project": {"key": PROJECT_KEY}, "issuetype": {"name": "Story"},
            "summary": summary, "description": description, "labels": [label],
        }}).json()
        log(f"Created seed story {issue['key']} in Backlog.")
        stories.append((issue["key"], summary))
    return stories


def main():
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    jira = JiraHttp(JIRA_URL)

    log(f"Waiting for Jira at {JIRA_URL} (a first start takes a few minutes).")
    state = wait_for(lambda: jira_state(jira) in ("FIRST_RUN", "RUNNING") and jira_state(jira), "Jira to start")
    if state == "FIRST_RUN":
        run_setup_wizard(jira)
        wait_for(lambda: jira_state(jira) == "RUNNING", "Jira to finish setup")

    jira = admin_client()
    report_license(jira)

    ensure_user(jira, AGENT[0], AGENT[1], "QA Test Plan Agent", "qa-agent@example.com")
    ensure_user(jira, REVIEWER[0], REVIEWER[1], "Demo Reviewer", "reviewer@example.com")
    role_id = ensure_role(jira, REVIEWERS_ROLE, "Can use Pass Review and Fail Review on test plans.")

    project = ensure_project(jira)
    ensure_unassigned_by_default(jira)
    ids = ensure_statuses(jira)
    screen_id = ensure_fail_review_screen(jira)
    ensure_workflow(jira, ids, role_id, screen_id)
    ensure_workflow_scheme(jira, project["id"])
    ensure_project_role_members(jira, role_id, [REVIEWER[0], ADMIN[0]])

    field_ids = ensure_fields(jira)
    ensure_fields_on_screens(jira, field_ids)
    board = ensure_board_columns(jira, ids)
    ensure_webhook(jira)
    ensure_agent_token()
    stories = ensure_seed_stories(jira)

    log("Done.")
    log(f"  Board:         {JIRA_BASE_URL}/secure/RapidBoard.jspa?rapidView={board}   (`make open` opens it)")
    log("  Seed stories:  (created in Backlog; use Start Test Planning)")
    for key, summary in stories:
        log(f"                 {JIRA_BASE_URL}/browse/{key}  {summary}")
    log(f"  Log in as:     {REVIEWER[0]} / {REVIEWER[1]}   (can use every transition a person uses)")
    log(f"                 {ADMIN[0]} / {ADMIN[1]}   (Jira administrator)")


if __name__ == "__main__":
    try:
        main()
    except JiraError as err:
        sys.exit(f"[bootstrap] Jira request failed: {err}")
