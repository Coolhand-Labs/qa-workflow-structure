"""A small Azure DevOps Services REST client for the setup tooling (standard library only).

Authenticates with the personal access token in ADO_PAT. Everything the tooling creates is recorded in
.state/ado.json, so `make down`, `make demo` and `make reset` find it again.
"""

import base64
import html
import json
import os
import pathlib
import time
import urllib.error
import urllib.parse
import urllib.request

API = "api-version=7.1"
STATE_DIR = pathlib.Path(os.environ.get("STATE_DIR", pathlib.Path(__file__).resolve().parents[1] / ".state"))
STATE_FILE = STATE_DIR / "ado.json"
PROCESS = json.loads((pathlib.Path(__file__).parent / "process.json").read_text())


class AdoError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def log(message):
    print(f"[ado] {message}", flush=True)


def settings():
    org = os.environ.get("ADO_ORG_URL", "").rstrip("/")
    pat = os.environ.get("ADO_PAT", "")
    project = os.environ.get("ADO_PROJECT", "") or "QA-Test-Planning-Demo"
    if not org.startswith("https://") or not pat:
        raise SystemExit("Set ADO_ORG_URL (e.g. https://dev.azure.com/your-org) and ADO_PAT in .env.")
    return org, project, pat


class Ado:
    def __init__(self, org_url, project, pat):
        self.org = org_url.rstrip("/")
        self.project = project
        self.project_url = f"{self.org}/{urllib.parse.quote(project)}"
        self.auth = "Basic " + base64.b64encode(f":{pat}".encode()).decode()

    def call(self, method, url, body=None, content_type="application/json", raw=False, ok_missing=False):
        if not url.startswith("http"):
            url = self.org + url
        url += ("&" if "?" in url else "?") + API if "api-version=" not in url else ""
        data = body if isinstance(body, bytes) else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": self.auth, "Accept": "application/json", "Content-Type": content_type})
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    text = resp.read()
                    if raw:
                        return text
                    if text.strip().startswith(b"<"):
                        raise AdoError(f"{method} {url}: got a sign-in page, not JSON. Check ADO_PAT and its scopes.")
                    return json.loads(text) if text.strip() else None
            except urllib.error.HTTPError as err:
                detail = err.read().decode(errors="replace")[:500]
                if err.code == 404 and ok_missing:
                    return None
                if err.code in (429, 500, 502, 503) and attempt < 3:
                    time.sleep(2 * (attempt + 1))
                    continue
                if err.code in (401, 203):
                    raise AdoError(f"{method} {url}: the token was refused ({err.code}). Check ADO_PAT.", err.code)
                raise AdoError(f"{method} {url} returned {err.code}: {detail}", err.code)
            except urllib.error.URLError as err:
                if attempt < 3:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise AdoError(f"{method} {url}: {err.reason}")

    def get(self, url, **kw):
        return self.call("GET", url, **kw)

    def post(self, url, body, **kw):
        return self.call("POST", url, body, **kw)

    def put(self, url, body, **kw):
        return self.call("PUT", url, body, **kw)

    def patch(self, url, body, **kw):
        return self.call("PATCH", url, body, **kw)

    def delete(self, url, **kw):
        return self.call("DELETE", url, **kw)

    def wait_for_operation(self, operation, what, timeout=300):
        """Projects are created and deleted asynchronously; wait for the operation to finish."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            status = self.get(f"/_apis/operations/{operation['id']}")
            if status["status"] == "succeeded":
                return
            if status["status"] in ("failed", "cancelled"):
                raise AdoError(f"{what} {status['status']}: {status.get('detailedMessage') or status.get('resultMessage')}")
            time.sleep(3)
        raise AdoError(f"{what} didn't finish within {timeout}s")

    # -- Work items ----------------------------------------------------------

    def create_story(self, summary, description, tags=""):
        ops = [{"op": "add", "path": "/fields/System.Title", "value": summary},
               {"op": "add", "path": "/fields/System.Description", "value": story_html(description)}]
        if tags:
            ops.append({"op": "add", "path": "/fields/System.Tags", "value": tags})
        return self.post(f"{self.project_url}/_apis/wit/workitems/$User%20Story", ops,
                         content_type="application/json-patch+json")

    def wiql(self, query, top=200):
        result = self.post(f"{self.project_url}/_apis/wit/wiql?$top={top}", {"query": query})
        return [w["id"] for w in result.get("workItems", [])]

    def work_item(self, item_id, fields=None):
        query = f"?fields={','.join(fields)}" if fields else ""
        return self.get(f"{self.project_url}/_apis/wit/workitems/{item_id}{query}")

    def item_url(self, item_id):
        return f"{self.project_url}/_workitems/edit/{item_id}"


def story_html(description):
    """One <div> per line, so the agent reads the story back exactly as written (see AzureDevOps.Html)."""
    lines = description.splitlines()
    return "".join(f"<div>{html.escape(line)}</div>" if line.strip() else "<div><br></div>" for line in lines)


def load_state():
    return json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}


def save_state(state):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2) + "\n")
