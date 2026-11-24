"""What the smoke tests, drills and metrics share: Linear as each user, the stack, the database.

They run on the host with python3 (standard library only) and the docker CLI, after
`make demo`. Settings come from .env, which is read here; what setup made comes from
.state/linear.json.

  - Linear: `reviewer` is you (LINEAR_ADMIN_API_KEY), who plays the reviewer; `agent` is
    the agent's OAuth app (client credentials). Both are the app's own LinearClient, so
    attachments, the field mirror and comment authors work as in the agent.
  - Linear has no transitions: a verb is a change of state, allowed from the states in
    TRANSITIONS. reviewer.do(key, verb) makes the move a person makes on the board.
  - Status checks poll as the reviewer, so they don't spend the agent app's rate limit.
  - The coordination database is queried with psql in its container; the listener
    copies are containers qa-demo-lin-listener-app-1 and -2, whose hostnames are the
    instance IDs that runs record in claimed_by.
"""

import calendar
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[2]          # linear-python/
REPO = ROOT.parent


def _load_env():
    path = ROOT / ".env"
    if not path.exists():
        raise SystemExit("No .env: copy .env.example to .env, fill it in, and run make demo first.")
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            name, value = line.split("=", 1)
            os.environ.setdefault(name.strip(), value.strip())
    os.environ["STATE_DIR"] = str(ROOT / ".state")


_load_env()
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "linear"))

from app.linear_client.client import MIRROR_URL, TRANSITIONS, LinearClient, LinearError  # noqa: E402,F401
import linear_http  # noqa: E402
from bootstrap import create_story  # noqa: E402
from stories import read_story  # noqa: E402

TEAM_KEY = os.environ.get("LINEAR_TEAM_KEY", "QATP").strip().upper()
LISTENER = f"http://localhost:{os.environ.get('LISTENER_PORT', '8490')}"
MAIL = f"http://localhost:{os.environ.get('MAIL_UI_PORT', '8425')}"
COPIES = ["qa-demo-lin-listener-app-1", "qa-demo-lin-listener-app-2"]
NETWORK = "qa-demo-lin_default"
POSTED = ("posted", "posted_with_blockers")
# smoke-linear walks its story through the workflow by hand, with the listener off, so no
# run is meant to happen; metrics leaves stories with this label out.
WALKTHROUGH_LABEL = "smoke-linear-walkthrough"

failures = []


def check(ok, what):
    print(("PASS  " if ok else "FAIL  ") + what, flush=True)
    if not ok:
        failures.append(what)
    return bool(ok)


def finish(label=""):
    print(f"\n{len(failures)} failed" if failures else f"\nAll passed{f' ({label})' if label else ''}")
    sys.exit(1 if failures else 0)


def state():
    found = linear_http.load_state()
    if not found.get("team_id"):
        raise SystemExit("No demo team recorded in .state/linear.json: run make demo first.")
    return found


# -- Linear -------------------------------------------------------------------

class Reviewer(LinearClient):
    """You, with your personal API key (sent as it is, not as a Bearer token)."""

    def __init__(self):
        super().__init__(TEAM_KEY, token=os.environ["LINEAR_ADMIN_API_KEY"])
        self._http = linear_http.Linear(os.environ["LINEAR_ADMIN_API_KEY"], "reviewer")

    def query(self, document, variables=None, _retried=False):
        try:
            return self._http.query(document, variables)
        except linear_http.LinearError as err:
            raise LinearError(str(err)) from err

    def username(self):
        # LinearClient.comments() credits comments made by an app (botActor, no user) to
        # username(). Read as the reviewer, those are the agent's, so answer with its id.
        return agent_id()

    def do(self, key, verb):
        """Make the move a verb stands for, as a person would on the board. True when Linear accepted it."""
        try:
            self.transition(key, verb)
            return True
        except LinearError as err:
            print(f"      {verb} on {key} refused: {err}", flush=True)
            return False


reviewer = Reviewer()
agent = LinearClient(TEAM_KEY, os.environ.get("LINEAR_AGENT_CLIENT_ID", ""),
                     os.environ.get("LINEAR_AGENT_CLIENT_SECRET", ""))


def new_story(file="stories/01-cancel-visit.md", marker=None, labels=("smoke-test",)):
    """A story in Backlog, created by you as a person would. Returns (key, id)."""
    s = state()
    title, description = read_story(REPO / file)
    if marker:
        description += f"\n\n{marker}"
    issue = create_story(linear_http.Linear.admin(), s["team_id"], s["state_ids"]["Backlog"], title, description,
                         list(labels))
    print(f"      story {issue['identifier']}" + (f" ({marker})" if marker else ""), flush=True)
    return issue["identifier"], issue["id"]


def status(key):
    return reviewer.get_ticket(key).status


def _attachments(key):
    return reviewer.query("""query($id: String!) { issue(id: $id) { attachments(first: 50) {
        nodes { id title url } } } }""", {"id": key})["issue"]["attachments"]["nodes"]


def attachments(key):
    """The plan files attached to the issue (not the agent's field mirror), by name."""
    return sorted(a["title"] for a in _attachments(key) if a["title"].startswith("test-plan-"))


def plan_text(key, version=None):
    found = [a for a in _attachments(key) if a["title"].startswith("test-plan-")
             and (version is None or a["title"].endswith(f"-v{version}.md"))]
    found.sort(key=lambda a: a["title"])
    return agent.attachment(found[-1]["id"]) if found else ""


def fields(key):
    """The values the agent mirrors onto the issue (its "Test planning agent" attachment's metadata)."""
    return reviewer.fields(key)


def comments(key):
    return reviewer.comments(key)


def agent_comments(key):
    me = agent_id()
    return [c.body for c in reviewer.comments(key) if c.author == me]


def agent_id():
    return state()["agent_user_id"]


def comment(key, body):
    reviewer.add_comment(key, body)


def set_description(key, text):
    reviewer.query("mutation($id: String!, $input: IssueUpdateInput!) { issueUpdate(id: $id, input: $input) { success } }",
                   {"id": key, "input": {"description": text}})


def add_marker(key, marker):
    set_description(key, f"{reviewer.get_ticket(key).description}\n\n{marker}")


def remove_marker(key, pattern=r"\s*\\?\[drill:slow \d+s\\?\]"):    # Linear escapes the brackets
    set_description(key, re.sub(pattern, "", reviewer.get_ticket(key).description))


def webhook():
    return reviewer.query("""query($id: String!) { webhook(id: $id) {
        enabled url resourceTypes team { key } } }""", {"id": state()["webhook_id"]})["webhook"]


def set_webhook(enabled: bool) -> bool:
    """Turn the demo's Linear webhook on or off; returns whether it is on afterwards."""
    reviewer.query("""mutation($id: String!, $input: WebhookUpdateInput!) {
        webhookUpdate(id: $id, input: $input) { success } }""", {"id": state()["webhook_id"], "input": {"enabled": enabled}})
    return webhook()["enabled"]


def webhook_secret() -> bytes:
    return (ROOT / ".state" / "webhook_secret").read_text().strip().encode()


def wait(condition, what, timeout=120, interval=2):
    started = time.time()
    while time.time() - started < timeout:
        try:
            if condition():
                print(f"      {what} after {time.time() - started:.0f}s", flush=True)
                return True
        except Exception:
            pass
        time.sleep(interval)
    print(f"      gave up waiting: {what} ({timeout}s)", flush=True)
    return False


def wait_for_status(key, wanted, timeout=900):
    return wait(lambda: status(key) == wanted, f"{key} in {wanted}", timeout=timeout)


# -- The stack ----------------------------------------------------------------

def compose(*args, env=None, check_ok=True, input=None):
    result = subprocess.run(["docker", "compose", *args], cwd=ROOT, capture_output=True, text=True, env=env, input=input)
    if check_ok and result.returncode != 0:
        raise SystemExit(f"docker compose {' '.join(args)} failed:\n{result.stderr}")
    return result


def docker(*args):
    return subprocess.run(["docker", *args], cwd=ROOT, capture_output=True, text=True)


def hostname(container):
    return docker("inspect", "-f", "{{.Config.Hostname}}", container).stdout.strip()


def healthy(container):
    return docker("inspect", "-f", "{{.State.Health.Status}}", container).stdout.strip() == "healthy"


def wait_for_copies(timeout=120):
    return wait(lambda: all(healthy(c) for c in COPIES), "both listener copies healthy", timeout=timeout)


def sql(query):
    """Rows as lists of strings, like `psql -At` (t/f for booleans, "" for null)."""
    out = compose("exec", "-T", "coord-db", "psql", "-U", "coord", "-d", "coord", "-AtF", "|", "-c", query, check_ok=False)
    return [line.split("|") for line in out.stdout.strip().splitlines() if line]


def runs(ticket_id):
    return sql(f"select outcome, trigger, claimed_by from runs where ticket_id = '{ticket_id}' order by claimed_at")


def failed_attempts(ticket_id):
    return [r[0] for r in sql(f"select kind from failed_attempts where ticket_id = '{ticket_id}' order by occurred_at")]


def logs(since):
    """Every listener copy's JSON log lines since `since` (an RFC 3339 time)."""
    out = compose("logs", "--no-log-prefix", "--since", since, "listener-app", check_ok=False).stdout
    return [json.loads(line) for line in out.splitlines() if line.startswith("{")]


def now_rfc3339():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def emails(subject_part, since):
    """Messages in mailpit whose subject contains subject_part, received after `since` (epoch seconds)."""
    with urllib.request.urlopen(f"{MAIL}/api/v1/messages?limit=200") as resp:
        messages = json.load(resp)["messages"]
    found = []
    for m in messages:
        created = calendar.timegm(time.strptime(m["Created"][:19], "%Y-%m-%dT%H:%M:%S"))   # Mailpit times are UTC
        if subject_part in m["Subject"] and created >= since - 5:
            with urllib.request.urlopen(f"{MAIL}/api/v1/message/{m['ID']}") as resp:
                found.append({"subject": m["Subject"], "to": [t["Address"] for t in m["To"]],
                              "text": json.load(resp)["Text"]})
    return found


def http(method, url, body=None, headers=None, timeout=15):
    data = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode()
            return resp.status, json.loads(text) if text.strip()[:1] in ("{", "[") else text
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode()[:300]
    except (urllib.error.URLError, TimeoutError) as err:
        return 0, str(err)
