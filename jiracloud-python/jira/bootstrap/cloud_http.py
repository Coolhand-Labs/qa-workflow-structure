"""A small Jira Cloud REST client for the setup tooling (standard library only).

Two identities:
  - the person running the demo (JIRA_ADMIN_EMAIL + JIRA_ADMIN_TOKEN): a site
    admin, who sets the project up and plays the reviewer, against the site's
    own URL (JIRA_SITE);
  - the agent (JIRA_AGENT_EMAIL + JIRA_AGENT_TOKEN): an Atlassian service
    account, whose scoped token works only through Atlassian's API gateway.

Also the demo's local state (.state/jira.json): what setup created, so that
`make reset` deletes exactly that and nothing else on the site.
"""

import base64
import json
import os
import pathlib
import time
import urllib.error
import urllib.request

STATE_DIR = pathlib.Path(os.environ.get("STATE_DIR", pathlib.Path(__file__).resolve().parents[2] / ".state"))
STATE_FILE = STATE_DIR / "jira.json"


class JiraError(Exception):
    def __init__(self, message, status=None, body=""):
        super().__init__(message)
        self.status = status
        self.body = body


def env(name, default=None):
    value = os.environ.get(name, default)
    if value in (None, ""):
        raise SystemExit(f"{name} isn't set; add it to .env (see .env.example).")
    return value


def site_url() -> str:
    return env("JIRA_SITE").rstrip("/")


def cloud_id(site: str | None = None) -> str:
    """The site's cloud ID, which the API gateway URL needs. Public; no auth."""
    with urllib.request.urlopen(f"{site or site_url()}/_edge/tenant_info", timeout=30) as resp:
        return json.load(resp)["cloudId"]


def gateway_url(cid: str) -> str:
    return f"https://api.atlassian.com/ex/jira/{cid}"


class Jira:
    def __init__(self, base_url: str, email: str, token: str, label: str):
        self.base_url = base_url.rstrip("/")
        self.auth = "Basic " + base64.b64encode(f"{email}:{token}".encode()).decode()
        self.label = label

    @classmethod
    def admin(cls):
        return cls(site_url(), env("JIRA_ADMIN_EMAIL"), env("JIRA_ADMIN_TOKEN"), "admin")

    @classmethod
    def agent(cls, cid: str):
        return cls(gateway_url(cid), env("JIRA_AGENT_EMAIL"), env("JIRA_AGENT_TOKEN"), "agent")

    def request(self, method, path, body=None, ok=(200, 201, 202, 204), retries=4):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Authorization": self.auth, "Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        for attempt in range(retries + 1):
            req = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    text, status = resp.read().decode(), resp.status
            except urllib.error.HTTPError as err:
                text, status = err.read().decode("utf-8", "replace"), err.code
            except (urllib.error.URLError, TimeoutError) as err:
                if attempt < retries:
                    time.sleep(2 ** attempt)
                    continue
                raise JiraError(f"{self.label}: {method} {path}: {err}") from err
            if status in (429, 502, 503, 504) and attempt < retries:
                time.sleep(2 ** attempt)
                continue
            if status not in ok:
                raise JiraError(f"{self.label}: {method} {path} returned {status}: {text[:600]}", status, text)
            return json.loads(text) if text.strip() else None
        raise AssertionError("unreachable")

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.request("POST", path, body, **kw)

    def put(self, path, body=None, **kw):
        return self.request("PUT", path, body, **kw)

    def delete(self, path, **kw):
        return self.request("DELETE", path, **kw)

    def wait_for_task(self, location_or_id: str, what: str, timeout=180):
        """Follow one of Jira's asynchronous tasks (/rest/api/3/task/<id>) until it finishes."""
        task_id = location_or_id.rstrip("/").rsplit("/", 1)[-1]
        deadline = time.time() + timeout
        while time.time() < deadline:
            task = self.get(f"/rest/api/3/task/{task_id}")
            if task["status"] == "COMPLETE":
                return task
            if task["status"] in ("FAILED", "CANCELLED", "DEAD"):
                raise JiraError(f"{what} failed: {task.get('result') or task}")
            time.sleep(2)
        raise JiraError(f"{what} didn't finish in {timeout}s")


def load_state() -> dict:
    return json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}


def save_state(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")


def log(message: str) -> None:
    print(message, flush=True)
