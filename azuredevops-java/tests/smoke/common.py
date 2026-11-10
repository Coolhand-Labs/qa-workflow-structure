"""Shared helpers for the Azure DevOps demo's smoke tests, drills and metrics (host side, standard library only).

Reads ADO_ORG_URL, ADO_PAT and ADO_PROJECT from .env and talks to Azure DevOps as the token's owner, who plays
the reviewer. People's comments are posted as HTML, like the web UI does; the agent's start with its marker.
"""

import json
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.request

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "ado"))


def env_value(name, default=""):
    env_file = REPO / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.startswith(f"{name}=") and line.split("=", 1)[1].strip():
                return line.split("=", 1)[1].strip()
    return os.environ.get(name, default)


for _name in ("ADO_ORG_URL", "ADO_PAT", "ADO_PROJECT"):
    os.environ.setdefault(_name, env_value(_name))
os.environ.setdefault("STATE_DIR", str(REPO / ".state"))

from ado_http import Ado, AdoError, load_state, settings  # noqa: E402

AGENT_MARKER = "QA test plan agent"
COPIES = ["qa-demo-ado-listener-app-1", "qa-demo-ado-listener-app-2"]
NETWORK = "qa-demo-ado_default"
COMMENTS_API = "api-version=7.1-preview.4"

failures = []


def check(ok, what):
    print(("PASS  " if ok else "FAIL  ") + what, flush=True)
    if not ok:
        failures.append(what)
    return ok


def finish(label=""):
    print(f"\n{len(failures)} failed" if failures else f"\nAll passed{f' ({label})' if label else ''}")
    sys.exit(1 if failures else 0)


def sql(query):
    out = subprocess.run(["docker", "compose", "exec", "-T", "coord-db", "psql", "-U", "coord", "-d", "coord",
                          "-AtF", "|", "-c", query], cwd=REPO, capture_output=True, text=True)
    return [line.split("|") for line in out.stdout.strip().splitlines() if line]


ado = Ado(*settings())


def new_story(file="stories/01-cancel-visit.md"):
    out = subprocess.run(["make", "-s", "story", f"FILE={file}"], cwd=REPO, capture_output=True, text=True)
    found = re.search(r"Created (\d+)", out.stdout)
    if not found:
        raise SystemExit(f"couldn't create a story from {file}:\n{out.stdout}{out.stderr}")
    return found.group(1)


def item(item_id):
    return ado.get(f"{ado.project_url}/_apis/wit/workitems/{item_id}?$expand=relations")


def status(item_id):
    return ado.work_item(item_id, ["System.State"])["fields"]["System.State"]


def set_state(item_id, state):
    """A person changes State: the Azure DevOps form of a transition (e.g. Fail Review = In Review -> Revising)."""
    try:
        ado.patch(f"{ado.project_url}/_apis/wit/workitems/{item_id}",
                  [{"op": "add", "path": "/fields/System.State", "value": state}],
                  content_type="application/json-patch+json")
        return True
    except AdoError as err:
        print(f"      {err}")
        return False


def set_fields(item_id, values):
    ado.patch(f"{ado.project_url}/_apis/wit/workitems/{item_id}",
              [{"op": "add", "path": f"/fields/{k}", "value": v} for k, v in values.items()],
              content_type="application/json-patch+json")


def field(item_id, ref):
    return ado.work_item(item_id)["fields"].get(ref)


def attachments(item_id):
    rels = item(item_id).get("relations") or []
    return sorted(r["attributes"]["name"] for r in rels if r["rel"] == "AttachedFile")


def attachment_text(item_id, name):
    rel = next(r for r in item(item_id).get("relations") or [] if r["rel"] == "AttachedFile"
               and r["attributes"]["name"] == name)
    return ado.get(rel["url"], raw=True).decode()


def comments(item_id):
    """[(by_agent, text)] oldest first, text with HTML entities decoded."""
    import html
    data = ado.get(f"{ado.project_url}/_apis/wit/workItems/{item_id}/comments?$top=200&{COMMENTS_API}")
    out = []
    for c in sorted(data.get("comments", []), key=lambda c: c["createdDate"]):
        text = html.unescape(c.get("text", ""))
        out.append((AGENT_MARKER in text.split("\n", 1)[0], text))
    return out


def agent_comments(item_id):
    return [text for by_agent, text in comments(item_id) if by_agent]


def add_comment(item_id, text):
    """A person's review comment, as HTML like the web form writes it."""
    import html
    ado.post(f"{ado.project_url}/_apis/wit/workItems/{item_id}/comments?{COMMENTS_API}",
             {"text": f"<div>{html.escape(text)}</div>"})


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


def wait_for_review(item_id, timeout):
    return wait(lambda: status(item_id) == "In Review", f"{item_id} in In Review", timeout=timeout)


def runs(ticket_id):
    return sql(f"select outcome, trigger, claimed_by, mode from runs where ticket_id = '{ticket_id}' order by claimed_at")


def failed_attempts(ticket_id):
    return [r[0] for r in sql(f"select kind from failed_attempts where ticket_id = '{ticket_id}' order by occurred_at")]


def docker(*args):
    return subprocess.run(["docker", *args], cwd=REPO, capture_output=True, text=True)


def hostname(container):
    return docker("inspect", "-f", "{{.Config.Hostname}}", container).stdout.strip()


def healthy(container):
    return docker("inspect", "-f", "{{.State.Health.Status}}", container).stdout.strip() == "healthy"


def http(method, url, body=None, headers=None):
    data = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            text = resp.read().decode()
            return resp.status, json.loads(text) if text.strip()[:1] in ("{", "[") else text
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode()[:300]
    except urllib.error.URLError as err:
        return 0, str(err)
