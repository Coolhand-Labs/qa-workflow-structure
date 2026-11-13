"""What the smoke tests, drills and metrics share: Jira Cloud as each user, the cluster, the database.

They run in the tools container (`make smoke-*`, `make drills`, `make metrics` go through
`scripts/cloud.sh run`), which has signed in to the cluster and exported NAMESPACE,
INGRESS_HOST and KEY_VAULT_NAME. Jira settings come from .env.

  - Jira: `reviewer` is you (JIRA_ADMIN_EMAIL, on the site URL), who plays the reviewer;
    `agent` is the service account, through Atlassian's API gateway. Both are the app's
    own CloudJira client, so attachments, pagination and accountIds work as in the agent.
  - The coordination database runs in the cluster and is reachable only there, with its
    password in the pods' Key Vault mount, so queries run inside a listener pod, as the agent.
  - The listener copies are the pods of deployment/listener-app; a pod's name is its
    instance ID (INSTANCE_ID), which runs record in claimed_by.
"""

import calendar
import json
import os
import pathlib
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[2]          # jiracloud-python/
REPO = ROOT.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "jira" / "bootstrap"))

from app.jira_client.cloud import CloudJira, gateway_url  # noqa: E402
import cloud_http  # noqa: E402
from stories import read_story  # noqa: E402

NAMESPACE = os.environ.get("NAMESPACE", "qa-demo")
INGRESS_HOST = os.environ.get("INGRESS_HOST", "")
PROJECT_KEY = os.environ.get("JIRA_PROJECT_KEY", "QA")
POSTED = ("posted", "posted_with_blockers")

failures = []


def check(ok, what):
    print(("PASS  " if ok else "FAIL  ") + what, flush=True)
    if not ok:
        failures.append(what)
    return ok


def finish(label=""):
    print(f"\n{len(failures)} failed" if failures else f"\nAll passed{f' ({label})' if label else ''}")
    sys.exit(1 if failures else 0)


# -- Jira -------------------------------------------------------------------

class Jira(CloudJira):
    """CloudJira plus raw calls for the checks: call() returns (status, body) and never raises."""

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Authorization": self.auth, "Accept": "application/json", "Content-Type": "application/json"}
        req = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                text = resp.read().decode()
                return resp.status, json.loads(text) if text.strip()[:1] in ("{", "[") else text
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode("utf-8", "replace")[:400]

    def issue(self, key, fields="*all"):
        return self.call("GET", f"/rest/api/2/issue/{key}?fields={fields}")[1]

    def do(self, key, transition, comment=None):
        """Use a transition by name; True when Jira accepted it."""
        available = {t["name"]: t["id"] for t in self.call("GET", f"/rest/api/2/issue/{key}/transitions")[1]["transitions"]}
        if transition not in available:
            return False
        body = {"transition": {"id": available[transition]}}
        if comment:
            body["update"] = {"comment": [{"add": {"body": comment}}]}
        return self.call("POST", f"/rest/api/2/issue/{key}/transitions", body)[0] == 204

    def available(self, key):
        return {t["name"] for t in self.call("GET", f"/rest/api/2/issue/{key}/transitions")[1]["transitions"]}


def _env(name):
    return cloud_http.env(name)


reviewer = Jira(cloud_http.site_url(), _env("JIRA_ADMIN_EMAIL"), _env("JIRA_ADMIN_TOKEN"), timeout=60)
agent = Jira(gateway_url(cloud_http.cloud_id()), _env("JIRA_AGENT_EMAIL"), _env("JIRA_AGENT_TOKEN"), timeout=60)


# smoke-jira walks its story through the workflow by hand, with the listener off, so no run
# is meant to happen; metrics leaves stories with this label out.
WALKTHROUGH_LABEL = "smoke-jira-walkthrough"


def new_story(file="stories/01-cancel-visit.md", marker=None, labels=("smoke-test",)):
    """A story in Backlog, created by you as a person would. Returns (key, id)."""
    summary, description = read_story(REPO / file)
    if marker:
        description += f"\n\n{marker}"
    status, issue = reviewer.call("POST", "/rest/api/2/issue", {"fields": {
        "project": {"key": PROJECT_KEY}, "issuetype": {"name": "Story"},
        "summary": summary, "description": description, "labels": list(labels)}})
    if status != 201:
        raise SystemExit(f"couldn't create a story: {status} {issue}")
    print(f"      story {issue['key']}" + (f" ({marker})" if marker else ""), flush=True)
    return issue["key"], issue["id"]


_field_ids = {}


def fields(key, *names):
    if not _field_ids:
        _field_ids.update({f["name"]: f["id"] for f in agent.call("GET", "/rest/api/2/field")[1] if f.get("custom")})
    values = agent.issue(key)["fields"]
    return {n: values.get(_field_ids.get(n, n)) for n in names}


def status(key):
    return agent.issue(key, "status")["fields"]["status"]["name"]


def attachments(key):
    return sorted(a["filename"] for a in agent.issue(key, "attachment")["fields"]["attachment"])


def plan_text(key, version=None):
    found = agent.issue(key, "attachment")["fields"]["attachment"]
    found = [a for a in found if version is None or a["filename"].endswith(f"-v{version}.md")]
    return agent.attachment(found[-1]["id"]) if found else ""


def comments(key):
    return agent.comments(key)


def agent_comments(key):
    me = agent.username()
    return [c.body for c in agent.comments(key) if c.author == me]


def wait(condition, what, timeout=120, interval=1):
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
    return wait(lambda: status(key) == wanted, f"{key} in {wanted}", timeout=timeout, interval=2)


# -- The cluster --------------------------------------------------------------

def kubectl(*args, check_ok=True, input=None, timeout=300):
    result = subprocess.run(["kubectl", "-n", NAMESPACE, *args], capture_output=True, text=True,
                            input=input, timeout=timeout)
    if check_ok and result.returncode != 0:
        raise SystemExit(f"kubectl {' '.join(args)} failed:\n{result.stderr}")
    return result


def pods():
    """{pod name: ready} for the listener copies that aren't shutting down."""
    out = json.loads(kubectl("get", "pods", "-l", "app=listener-app", "-o", "json").stdout)
    return {p["metadata"]["name"]: any(c["type"] == "Ready" and c["status"] == "True" for c in p["status"].get("conditions", []))
            for p in out["items"] if not p["metadata"].get("deletionTimestamp")}


def wait_for_copies(n=2, timeout=300):
    return wait(lambda: list(pods().values()).count(True) == n, f"{n} listener copies ready", timeout=timeout, interval=3)


def settings(names):
    """The listener's current settings (its ConfigMap), as {name: value}."""
    data = json.loads(kubectl("get", "configmap", "qa-demo-config", "-o", "json").stdout)["data"]
    return {n: data.get(n) for n in names}


def set_settings(values: dict):
    """Change listener settings and roll the copies; returns when both new copies are ready."""
    kubectl("patch", "configmap", "qa-demo-config", "--type", "merge", "-p", json.dumps({"data": values}))
    kubectl("rollout", "restart", "deployment/listener-app")
    kubectl("rollout", "status", "deployment/listener-app", "--timeout=300s")
    wait_for_copies()


SQL_IN_POD = r'''
import json, os, sys
from app import coord
with coord.connect(os.environ["COORD_DB_URL"]) as conn:
    rows = conn.execute(sys.stdin.read()).fetchall()
def cell(v):
    return "" if v is None else ("t" if v is True else "f" if v is False else str(v))
print(json.dumps([[cell(v) for v in row] for row in rows]))
'''


def sql(query):
    """Rows as lists of strings, like `psql -At` (t/f for booleans, "" for null)."""
    result = kubectl("exec", "-i", "deploy/listener-app", "-c", "listener", "--", "python", "-c", SQL_IN_POD,
                     input=query, check_ok=False, timeout=60)
    if result.returncode != 0:
        raise RuntimeError(f"query failed: {result.stderr.strip()[-400:]}")
    return json.loads(result.stdout.strip().splitlines()[-1])


def runs(ticket_id):
    return sql(f"select outcome, trigger, claimed_by from runs where ticket_id = '{ticket_id}' order by claimed_at")


def failed_attempts(ticket_id):
    return [r[0] for r in sql(f"select kind from failed_attempts where ticket_id = '{ticket_id}' order by occurred_at")]


def logs(since_seconds):
    """Every listener copy's JSON log lines from the last N seconds."""
    lines = []
    for pod in pods():
        out = kubectl("logs", pod, "-c", "listener", f"--since={since_seconds}s", check_ok=False).stdout
        lines += [json.loads(line) for line in out.splitlines() if line.startswith("{")]
    return lines


class Forward:
    """kubectl port-forward to a pod or service, on a free local port, while in use."""

    def __init__(self, target, port):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.local = s.getsockname()[1]
        self.proc = subprocess.Popen(["kubectl", "-n", NAMESPACE, "port-forward", target, f"{self.local}:{port}"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", self.local), timeout=1).close()
                return
            except OSError:
                time.sleep(0.2)
        raise SystemExit(f"port-forward to {target} didn't start")

    @property
    def url(self):
        return f"http://127.0.0.1:{self.local}"

    def close(self):
        self.proc.terminate()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def webhook_secret():
    return subprocess.run(["az", "keyvault", "secret", "show", "--vault-name", os.environ["KEY_VAULT_NAME"],
                           "-n", "webhook-secret", "--query", "value", "-o", "tsv"],
                          capture_output=True, text=True, check=True).stdout.strip()


def set_webhook(enabled: bool) -> bool:
    """Turn the demo's Jira webhook on or off (with its secret, which a PUT must resend)."""
    admin = cloud_http.Jira.admin()
    hook_id = cloud_http.load_state()["webhook_id"]
    hook = admin.get(f"/rest/webhooks/1.0/webhook/{hook_id}")
    body = {k: hook[k] for k in ("name", "url", "events", "filters", "excludeBody") if k in hook}
    admin.put(f"/rest/webhooks/1.0/webhook/{hook_id}", dict(body, enabled=enabled, secret=webhook_secret()))
    return admin.get(f"/rest/webhooks/1.0/webhook/{hook_id}")["enabled"]


def emails(subject_part, since):
    """Messages in mailpit whose subject contains subject_part, received after `since` (epoch seconds)."""
    with Forward("svc/mailpit", 8025) as mail:
        with urllib.request.urlopen(f"{mail.url}/api/v1/messages?limit=200") as resp:
            messages = json.load(resp)["messages"]
        found = []
        for m in messages:
            created = calendar.timegm(time.strptime(m["Created"][:19], "%Y-%m-%dT%H:%M:%S"))
            if subject_part in m["Subject"] and created >= since - 5:
                with urllib.request.urlopen(f"{mail.url}/api/v1/message/{m['ID']}") as resp:
                    found.append({"subject": m["Subject"], "to": [t["Address"] for t in m["To"]],
                                  "text": json.load(resp)["Text"]})
        return found


def remove_marker(key, pattern=r"\s*\[drill:slow \d+s\]"):
    text = agent.issue(key, "description")["fields"]["description"] or ""
    agent.call("PUT", f"/rest/api/2/issue/{key}", {"fields": {"description": re.sub(pattern, "", text)}})


def add_marker(key, marker):
    text = agent.issue(key, "description")["fields"]["description"] or ""
    agent.call("PUT", f"/rest/api/2/issue/{key}", {"fields": {"description": f"{text}\n\n{marker}"}})
