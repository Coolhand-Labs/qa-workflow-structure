"""Set up the demo's team in your Linear workspace. Safe to run again: each step checks before it creates.

`make demo` runs it once the listener and tunnel are up; `make bootstrap` re-runs it.

  1. Check both logins: you (LINEAR_ADMIN_API_KEY, an admin) and the agent's
     OAuth app (client credentials), and find their user ids.
  2. Create the team LINEAR_TEAM_KEY. A team with that key that this demo
     didn't create is never touched: setup stops and asks for another key.
  3. Give the team exactly the workflow's states (linear/linear.json), by
     renaming the defaults Linear creates and adding the rest. Canceled and
     Duplicate stay: Linear keeps one of each kind.
  4. Check the agent app can see the team's issues.
  5. Wait until the tunnel's address answers, then register the webhook at
     <tunnel>/linear/webhook for the team's issues, signed with a generated
     secret (.state/webhook_secret), or point the existing one at the
     tunnel's current address and turn it on. After the seed stories, check
     Linear hasn't switched it off.
  6. Create the seed stories in Backlog (stories/seed/, found again by label).

What it creates is recorded in .state/linear.json after every step, so a
failed run can be resumed and `make reset` (linear/destroy.py) removes
exactly that.
"""

import json
import os
import pathlib
import secrets
import sys
import time
import urllib.request

from linear_http import STATE_DIR, Linear, LinearError, env, load_state, log, save_state
from stories import read_story

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent if (HERE.parent / "stories").is_dir() else pathlib.Path("/repo")
CONFIG = json.loads((HERE / "linear.json").read_text())
TEAM_KEY = os.environ.get("LINEAR_TEAM_KEY", "QATP").strip().upper()
TEAM_NAME = os.environ.get("LINEAR_TEAM_NAME", "QA Test Planning").strip()
TUNNEL_METRICS_URL = os.environ.get("TUNNEL_METRICS_URL", "http://tunnel:2000/quicktunnel")
SEED_STORIES = [tuple(s) for s in CONFIG["seed_stories"]]


# -- 1. Logins -----------------------------------------------------------------

def check_logins(admin: Linear, agent: Linear, state: dict) -> None:
    me = admin.query("query { viewer { id name admin organization { urlKey name } } }")["viewer"]
    if not me["admin"]:
        raise SystemExit(f"{me['name']} isn't an admin of {me['organization']['name']}. Webhooks and deleting "
                         f"the demo's team need an admin (see README.md, \"Your Linear workspace\").")
    app = agent.query("query { viewer { id name } }")["viewer"]
    state.update(admin_user_id=me["id"], agent_user_id=app["id"], workspace=me["organization"]["urlKey"])
    log(f"Logged in as {me['name']} (admin, reviewer) and {app['name']} (the agent's app).")


# -- 2. Team -------------------------------------------------------------------

def find_team(admin: Linear):
    found = admin.query("query($key: String!) { teams(filter: {key: {eq: $key}}) { nodes { id key name } } }",
                        {"key": TEAM_KEY})["teams"]["nodes"]
    return found[0] if found else None


def ensure_team(admin: Linear, state: dict) -> str:
    team = find_team(admin)
    if team and team["id"] != state.get("team_id"):
        raise SystemExit(f"Your workspace already has a team with key {TEAM_KEY} ({team['name']}) that this demo "
                         f"didn't create. Set LINEAR_TEAM_KEY in .env to an unused key and run make demo again.")
    if team is None:
        if state.get("team_id"):
            raise SystemExit(f"The demo's team ({state['team_id']}) is gone. Run make reset, then make demo.")
        team = admin.query("""mutation($input: TeamCreateInput!) { teamCreate(input: $input) {
            team { id key name } } }""", {"input": {"name": TEAM_NAME, "key": TEAM_KEY,
                                                    "description": "QA test planning demo (linear-python). "
                                                                   "make reset deletes this team."}})["teamCreate"]["team"]
        state.update(team_id=team["id"], team_key=team["key"])
        save_state(state)
        log(f"Created team {team['name']} ({team['key']}).")
    state["team_url"] = f"https://linear.app/{state['workspace']}/team/{TEAM_KEY}/all"
    return team["id"]


# -- 3. States -----------------------------------------------------------------

def team_states(admin: Linear, team_id: str) -> list[dict]:
    return admin.query("""query($id: String!) { team(id: $id) { states(first: 100) {
        nodes { id name type position } } } }""", {"id": team_id})["team"]["states"]["nodes"]


def ensure_states(admin: Linear, team_id: str) -> dict[str, str]:
    wanted = CONFIG["states"]
    names = {s["name"] for s in wanted}
    states = team_states(admin, team_id)
    for position, spec in enumerate(wanted):
        current = next((s for s in states if s["name"] == spec["name"]), None)
        if current is None:
            # Reuse one of Linear's default states of the same kind (Todo, In Progress, Done...).
            spare = next((s for s in states if s["type"] == spec["type"] and s["name"] not in names), None)
            if spare:
                admin.query("""mutation($id: String!, $input: WorkflowStateUpdateInput!) {
                    workflowStateUpdate(id: $id, input: $input) { success } }""",
                            {"id": spare["id"], "input": {"name": spec["name"], "color": spec["color"],
                                                          "position": float(position)}})
                log(f"Renamed state {spare['name']} to {spec['name']}.")
                spare["name"] = spec["name"]
            else:
                created = admin.query("""mutation($input: WorkflowStateCreateInput!) {
                    workflowStateCreate(input: $input) { workflowState { id name type position } } }""",
                                      {"input": {"teamId": team_id, "name": spec["name"], "type": spec["type"],
                                                 "color": spec["color"], "position": float(position)}})
                states.append(created["workflowStateCreate"]["workflowState"])
                log(f"Created state {spec['name']}.")
        elif current["type"] != spec["type"]:
            raise SystemExit(f"State {spec['name']} is a {current['type']} state; the demo needs {spec['type']}.")
    # Linear's other default states (except the canceled ones, which it keeps) would only confuse the demo.
    for extra in [s for s in states if s["name"] not in names and s["type"] not in ("canceled", "triage")]:
        try:
            admin.query("mutation($id: String!) { workflowStateArchive(id: $id) { success } }", {"id": extra["id"]})
            log(f"Archived the unused state {extra['name']}.")
        except LinearError as err:
            log(f"Left the unused state {extra['name']} in place ({err}).")
    return {s["name"]: s["id"] for s in team_states(admin, team_id)}


# -- 4. The agent's access -----------------------------------------------------

def check_agent_access(agent: Linear) -> None:
    found = agent.query("query($key: String!) { teams(filter: {key: {eq: $key}}) { nodes { id } } }",
                        {"key": TEAM_KEY})["teams"]["nodes"]
    if not found:
        raise SystemExit(f"The agent's app can't see team {TEAM_KEY}. Check the app is installed in this workspace "
                         f"with read and write access (README.md, \"The agent's Linear app\").")
    log("The agent's app can see the team.")


# -- 5. Webhook ----------------------------------------------------------------

def tunnel_url(timeout=90) -> str:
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
    raise LinearError("the tunnel didn't report a public address. Check `make logs`.")


def wait_until_reachable(base: str, timeout=90) -> None:
    """Wait until the tunnel's new public address answers. A quick tunnel's hostname takes a
    few seconds to resolve; Linear's deliveries to it fail until then, and after
    `make demo` on Nov 24, 2026 Linear had switched the webhook off (seed stories are
    created right after it), so nothing is registered until the address works."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{base}/health", timeout=5) as resp:
                if resp.status == 200:
                    return
        except OSError:
            pass
        time.sleep(2)
    raise LinearError(f"the tunnel's address {base} doesn't answer yet. Check `make logs`, then run make bootstrap.")


def ensure_webhook_still_on(admin: Linear, state: dict) -> None:
    """Linear can switch a webhook off when deliveries fail; turn it back on and say so."""
    hook = admin.query("query($id: String!) { webhook(id: $id) { enabled } }", {"id": state["webhook_id"]})["webhook"]
    if not hook["enabled"]:
        admin.query("""mutation($id: String!, $input: WebhookUpdateInput!) {
            webhookUpdate(id: $id, input: $input) { success } }""", {"id": state["webhook_id"], "input": {"enabled": True}})
        log("Linear had switched the webhook off (failed deliveries?); turned it back on.")


def webhook_secret() -> str:
    path = STATE_DIR / "webhook_secret"
    if not path.exists():
        path.write_text(secrets.token_urlsafe(32) + "\n")
    return path.read_text().strip()


def ensure_webhook(admin: Linear, state: dict, team_id: str) -> None:
    base = tunnel_url()
    wait_until_reachable(base)
    url = base + "/linear/webhook"
    secret = webhook_secret()
    hook_id = state.get("webhook_id")
    if hook_id:
        try:
            admin.query("""mutation($id: String!, $input: WebhookUpdateInput!) {
                webhookUpdate(id: $id, input: $input) { success } }""",
                        {"id": hook_id, "input": {"url": url, "enabled": True, "secret": secret,
                                                  "resourceTypes": ["Issue"]}})
            state["webhook_url"] = url
            log(f"Webhook points at {url}.")
            return
        except LinearError as err:
            log(f"The recorded webhook couldn't be updated ({err}); creating a new one.")
    hook = admin.query("""mutation($input: WebhookCreateInput!) { webhookCreate(input: $input) {
        webhook { id } } }""", {"input": {"url": url, "teamId": team_id, "resourceTypes": ["Issue"],
                                          "secret": secret, "enabled": True,
                                          "label": CONFIG["webhook_label"]}})["webhookCreate"]["webhook"]
    state.update(webhook_id=hook["id"], webhook_url=url)
    save_state(state)
    log(f"Registered the webhook at {url}.")


# -- 6. Seed stories -----------------------------------------------------------

def ensure_label(admin: Linear, team_id: str, name: str) -> str:
    found = admin.query("""query($team: ID!, $name: String!) { issueLabels(filter: {team: {id: {eq: $team}},
        name: {eq: $name}}) { nodes { id } } }""", {"team": team_id, "name": name})["issueLabels"]["nodes"]
    if found:
        return found[0]["id"]
    return admin.query("""mutation($input: IssueLabelCreateInput!) { issueLabelCreate(input: $input) {
        issueLabel { id } } }""", {"input": {"teamId": team_id, "name": name}})["issueLabelCreate"]["issueLabel"]["id"]


def create_story(admin: Linear, team_id: str, backlog_id: str, title: str, description: str,
                 labels: list[str] = ()) -> dict:
    return admin.query("""mutation($input: IssueCreateInput!) { issueCreate(input: $input) {
        issue { id identifier url } } }""", {"input": {
        "teamId": team_id, "title": title, "description": description, "stateId": backlog_id,
        "labelIds": [ensure_label(admin, team_id, name) for name in labels]}})["issueCreate"]["issue"]


def ensure_seed_stories(admin: Linear, team_id: str, states: dict) -> list[tuple[str, str]]:
    out = []
    for filename, label in SEED_STORIES:
        title, description = read_story(REPO / "stories" / "seed" / filename)
        found = admin.query("""query($team: ID!, $label: String!) { issues(first: 1, filter: {team: {id: {eq: $team}},
            labels: {name: {eq: $label}}}) { nodes { identifier } } }""",
                            {"team": team_id, "label": label})["issues"]["nodes"]
        if found:
            out.append((found[0]["identifier"], title))
            continue
        issue = create_story(admin, team_id, states["Backlog"], title, description, [label])
        log(f"Created seed story {issue['identifier']}: {title}")
        out.append((issue["identifier"], title))
    return out


def main():
    state = load_state()
    if state.get("team_key") not in (None, TEAM_KEY):
        raise SystemExit(f"This demo set up team {state['team_key']}, but LINEAR_TEAM_KEY is now {TEAM_KEY}. "
                         f"Run make reset first, or set it back.")
    admin, agent = Linear.admin(), Linear.agent()
    check_logins(admin, agent, state)
    save_state(state)
    team_id = ensure_team(admin, state)
    states = ensure_states(admin, team_id)
    state["state_ids"] = {s["name"]: states[s["name"]] for s in CONFIG["states"]}
    save_state(state)
    check_agent_access(agent)
    ensure_webhook(admin, state, team_id)
    stories = ensure_seed_stories(admin, team_id, states)
    time.sleep(3)    # the seed stories' deliveries
    ensure_webhook_still_on(admin, state)
    state["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    save_state(state)

    log("")
    log(f"Linear is ready: {state['team_url']}")
    for key, title in stories:
        log(f"  {key}  {title}  (Backlog: move it to Ready for Test Planning to start)")


if __name__ == "__main__":
    env("LINEAR_ADMIN_API_KEY")
    try:
        main()
    except LinearError as err:
        sys.exit(f"Linear request failed: {err}")
