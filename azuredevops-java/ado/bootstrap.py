"""Set up, or resume, the demo's Azure DevOps project. `make demo` runs this; safe to run again.

Azure DevOps Services runs in the cloud, in an organization you already have (organizations can't be created
by API). In order:
  1. Check the token and organization.
  2. Create the inherited process "QA Test Planning Demo" (from Agile), unless it exists: the User Story type
     gets the workflow's states, the agent's visibility fields and the Fail Review rule (ado/process.json).
  3. Create the project on that process, unless it exists, and set up its board columns.
  4. Create the seed stories in New (stories/seed/), unless they exist.
  5. Write the webhook secret (.state/webhook_secret).
  6. Point the service hooks at the tunnel's current address and enable them. The quick tunnel's address
     changes each time it starts, and `make down` pauses the hooks, so a rerun resumes the project.
Everything created is recorded in .state/ado.json, which `make down`, `make open` and `make reset` read.
"""

import json
import os
import pathlib
import secrets
import sys
import time
import urllib.parse
import urllib.request

from ado_http import PROCESS, STATE_DIR, Ado, AdoError, load_state, log, save_state, settings
from stories import read_story

REPO = pathlib.Path(__file__).resolve().parents[1]
STORIES = REPO / "stories"
TUNNEL_METRICS_URL = os.environ.get("TUNNEL_METRICS_URL", "http://tunnel:2000/quicktunnel")


# 1. Token and organization ------------------------------------------------------

def check_access(ado):
    data = ado.get("/_apis/connectionData?api-version=7.1-preview")
    user = data.get("authenticatedUser", {})
    name = user.get("providerDisplayName") or user.get("customDisplayName") or "?"
    if not user.get("id") or user.get("id") == "aa1fb2b1-a3e7-4a4a-a4d6-6a4c7cd35ee9":   # the anonymous identity
        raise AdoError("the token wasn't accepted by the organization. Check ADO_ORG_URL and ADO_PAT.")
    log(f"Signed in to {ado.org} as {name}. The agent acts as this account.")
    return name


# 2. Process ------------------------------------------------------------------------

def ensure_process(ado):
    spec = PROCESS["process"]
    processes = ado.get("/_apis/work/processes")["value"]
    process = next((p for p in processes if p["name"] == spec["name"]), None)
    if process is None:
        process = ado.post("/_apis/work/processes", {"name": spec["name"], "description": spec["description"],
                                                     "parentProcessTypeId": spec["parent"]})
        log(f"Created the process {spec['name']!r} (inherits Agile).")
    pid = process["typeId"]
    base = f"/_apis/work/processes/{pid}/workitemtypes"

    def story_type():
        types = ado.get(base)["value"]
        return next((t for t in types if t.get("inherits") == PROCESS["work_item_type"]
                     or (t["name"] == "User Story" and t.get("customization") == "inherited")), None)

    wit = story_type()
    if wit is None:
        system = next(t for t in ado.get(base)["value"] if t["referenceName"] == PROCESS["work_item_type"])
        ado.post(base, {"name": system["name"], "inheritsFrom": PROCESS["work_item_type"], "color": system.get("color"),
                        "icon": system.get("icon"), "description": system.get("description", ""), "isDisabled": False})
        wit = story_type()
        log("Customised the User Story type for the process.")
    ref = wit["referenceName"]

    ensure_states(ado, f"{base}/{ref}/states")
    ensure_fields(ado, pid, ref)
    ensure_rules(ado, f"{base}/{ref}/rules")
    return pid, ref


def ensure_states(ado, url):
    existing = {s["name"]: s for s in ado.get(url)["value"]}
    for state in PROCESS["states"]:   # Azure DevOps orders them by category
        if state["name"] not in existing:
            ado.post(url, {"name": state["name"], "stateCategory": state["category"], "color": state["color"]})
            log(f"Added the state {state['name']!r}.")
    for name in PROCESS["hide_states"]:
        s = existing.get(name)
        if s and not s.get("hidden"):
            ado.put(f"{url}/{s['id']}", {"hidden": True})
            log(f"Hid the Agile state {name!r} (not part of this workflow).")


def ensure_fields(ado, pid, ref):
    for field in PROCESS["fields"]:
        if ado.get(f"/_apis/wit/fields/{field['ref']}", ok_missing=True) is None:
            ado.post("/_apis/wit/fields", {"name": field["name"], "referenceName": field["ref"], "type": field["type"],
                                           "usage": "workItem", "description": field["description"]})
            log(f"Created the field {field['name']!r}.")
    url = f"/_apis/work/processes/{pid}/workItemTypes/{ref}/fields"
    on_type = {f["referenceName"] for f in ado.get(url)["value"]}
    for field in PROCESS["fields"]:
        if field["ref"] not in on_type:
            ado.post(url, {"referenceName": field["ref"]})
    ensure_form_group(ado, pid, ref)


def ensure_form_group(ado, pid, ref):
    """Show the agent's fields on the story form in their own group (visibility only, so failures only warn)."""
    try:
        layout = ado.get(f"/_apis/work/processes/{pid}/workItemTypes/{ref}/layout")
        page = next(p for p in layout["pages"] if p.get("pageType") == "custom" or p["label"] == "Details")
        groups = [g for s in page["sections"] for g in s.get("groups", [])]
        if any(g["label"] == "Test planning agent" for g in groups):
            return
        controls = [{"id": f["ref"], "label": f["name"], "visible": True, "readOnly": False} for f in PROCESS["fields"]]
        errors = []
        for section in reversed(page["sections"]):   # the right-hand column first
            try:
                ado.post(f"/_apis/work/processes/{pid}/workItemTypes/{ref}/layout/pages/{urllib.parse.quote(page['id'])}"
                         f"/sections/{urllib.parse.quote(section['id'])}/groups",
                         {"label": "Test planning agent", "visible": True, "controls": controls})
                log("Added the 'Test planning agent' group to the story form.")
                return
            except AdoError as err:
                errors.append(str(err))
        raise AdoError(errors[-1] if errors else "no sections")
    except (AdoError, StopIteration, KeyError, ValueError) as err:
        log(f"Note: couldn't add the agent's fields to the story form ({err}); they still work.")


def ensure_rules(ado, url):
    existing = {r["name"] for r in ado.get(url)["value"]}
    for rule in PROCESS["rules"]:
        if rule["name"] not in existing:
            ado.post(url, {**rule, "isDisabled": False})
            log(f"Added the rule {rule['name']!r}.")


# 3. Project ------------------------------------------------------------------------

def ensure_project(ado, pid):
    project = ado.get(f"/_apis/projects/{ado.project}?includeCapabilities=true", ok_missing=True)
    if project is None:
        log(f"Creating the project {ado.project!r} (takes a minute)...")
        operation = ado.post("/_apis/projects", {
            "name": ado.project,
            "description": "QA test planning demo: an agent writes test plans for user stories. Fictional data only.",
            "capabilities": {"versioncontrol": {"sourceControlType": "Git"}, "processTemplate": {"templateTypeId": pid}}})
        ado.wait_for_operation(operation, "Creating the project")
        project = ado.get(f"/_apis/projects/{ado.project}?includeCapabilities=true")
        log(f"Created the project {ado.project!r}.")
    template = project.get("capabilities", {}).get("processTemplate", {}).get("templateTypeId")
    if template and template != pid:
        raise AdoError(f"a project named {ado.project!r} already exists on another process. "
                       "Set ADO_PROJECT in .env to a new name.")
    return project


def ensure_board(ado, project):
    """Board columns that follow the workflow, with only stories on the board."""
    team = project.get("defaultTeam", {}).get("name") or f"{ado.project} Team"
    team_url = f"{ado.project_url}/{urllib.request.quote(team)}"
    try:
        ado.patch(f"{team_url}/_apis/work/teamsettings", {"bugsBehavior": "asTasks"})
        boards = ado.get(f"{team_url}/_apis/work/boards")["value"]
        board = next(b for b in boards if b["name"] == "Stories")
        url = f"{team_url}/_apis/work/boards/{board['id']}/columns"
        current = ado.get(url)["value"]
        wanted = PROCESS["board_columns"]
        if [c["name"] for c in current] == wanted:
            return board
        columns = []
        for i, name in enumerate(wanted):
            kind = "incoming" if i == 0 else "outgoing" if i == len(wanted) - 1 else "inProgress"
            old = next((c for c in current if c["name"] == name), None)
            column = {"name": name, "columnType": kind, "stateMappings": {"User Story": name}}
            if old:
                column["id"] = old["id"]
            if kind == "inProgress":
                column.update({"itemLimit": 0, "isSplit": False})
            columns.append(column)
        ado.put(url, columns)
        log("Set the board's columns to the workflow's states.")
        return board
    except (AdoError, StopIteration) as err:
        log(f"Note: couldn't set up the board columns ({err}). Stories still work; use the State field.")
        return None


# 4. Seed stories -------------------------------------------------------------------

def ensure_seed_stories(ado):
    stories = []
    for seed in PROCESS["seed_stories"]:
        summary, description = read_story(STORIES / "seed" / seed["file"])
        found = ado.wiql("SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = @project "
                         f"AND [System.Tags] CONTAINS '{seed['tag']}'")
        if found:
            stories.append((found[0], summary))
            continue
        item = ado.create_story(summary, description, tags=seed["tag"])
        log(f"Created seed story {item['id']} in New.")
        stories.append((item["id"], summary))
    return stories


# 5 and 6. Webhook secret and service hooks -----------------------------------------

def ensure_secret():
    path = STATE_DIR / "webhook_secret"
    if not path.exists():
        path.write_text(secrets.token_urlsafe(32) + "\n")
        log("Created the webhook secret (.state/webhook_secret).")
    return path.read_text().strip()


def tunnel_url(timeout=90):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(TUNNEL_METRICS_URL, timeout=5) as resp:
                host = json.loads(resp.read()).get("hostname")
                if host:
                    return f"https://{host}"
        except OSError:
            pass
        time.sleep(2)
    raise AdoError("the tunnel didn't report a public address. Check `make logs`.")


def hook_body(event, project_id, url, secret, status="enabled"):
    return {
        "publisherId": "tfs", "eventType": event, "resourceVersion": "1.0",
        "consumerId": "webHooks", "consumerActionId": "httpRequest", "status": status,
        "publisherInputs": {"projectId": project_id, "workItemType": "User Story"},
        "consumerInputs": {"url": url, "httpHeaders": f"X-QA-Demo-Secret:{secret}", "resourceDetailsToSend": "all",
                           "messagesToSend": "none", "detailedMessagesToSend": "none"},
    }


def ensure_hooks(ado, project_id, base_url, secret, state):
    url = f"{base_url}/ado/webhook"
    hooks = state.get("subscriptions", {})
    for event in PROCESS["service_hooks"]:
        body = hook_body(event, project_id, url, secret)
        existing = hooks.get(event) and ado.get(f"/_apis/hooks/subscriptions/{hooks[event]}", ok_missing=True)
        if existing:
            ado.put(f"/_apis/hooks/subscriptions/{hooks[event]}", {**body, "id": hooks[event]})
        else:
            hooks[event] = ado.post("/_apis/hooks/subscriptions", body)["id"]
    log(f"Service hooks enabled, sending to {url}")
    return hooks


def main():
    org, project, pat = settings()
    ado = Ado(org, project, pat)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    state = load_state()
    if state.get("project") not in (None, project):
        raise SystemExit(f"ADO_PROJECT changed from {state['project']!r} to {project!r}. Run `make reset` first, "
                         "or set it back.")
    who = check_access(ado)
    pid, ref = ensure_process(ado)
    state.update({"org_url": org, "project": project, "process_id": pid, "work_item_type": ref})
    save_state(state)   # so `make reset` can clean up even if a later step fails

    proj = ensure_project(ado, pid)
    board = ensure_board(ado, proj)
    board_url = f"{ado.project_url}/_boards/board/t/{urllib.request.quote(proj.get('defaultTeam', {}).get('name', project + ' Team'))}/Stories"
    state.update({"project_id": proj["id"], "project_url": ado.project_url, "board_url": board_url if board else
                  f"{ado.project_url}/_workitems"})
    save_state(state)

    stories = ensure_seed_stories(ado)
    secret = ensure_secret()
    base_url = tunnel_url()
    state["subscriptions"] = ensure_hooks(ado, proj["id"], base_url, secret, state)
    state["tunnel_url"] = base_url
    save_state(state)

    log("Done.")
    log(f"  Board:         {state['board_url']}   (`make open` opens it)")
    log("  Seed stories:  (created in New; move one to Ready for Test Planning to start)")
    for item_id, summary in stories:
        log(f"                 {ado.item_url(item_id)}  {summary}")
    log(f"  Signed in as:  {who} (the token's owner; change State to use the workflow's transitions)")


if __name__ == "__main__":
    try:
        main()
    except AdoError as err:
        sys.exit(f"[ado] Azure DevOps setup failed: {err}")
