"""Linear's GraphQL API for the setup tools, plus the state file they share.

Setup runs as you, with your personal API key (LINEAR_ADMIN_API_KEY): only
an admin can create webhooks and delete teams. The agent's own login (its
OAuth app, client-credentials grant) is checked here too, but the agent
itself uses app/linear_client/.

Standard library only, so the tools run in a plain python image.
"""

import json
import os
import pathlib
import time
import urllib.error
import urllib.parse
import urllib.request

API_URL = os.environ.get("LINEAR_API_URL", "https://api.linear.app/graphql")
TOKEN_URL = "https://api.linear.app/oauth/token"
STATE_DIR = pathlib.Path(os.environ.get("STATE_DIR", ".state"))
STATE_FILE = STATE_DIR / "linear.json"


class LinearError(Exception):
    pass


def env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"{name} isn't set in .env (see .env.example).")
    return value


def log(message: str) -> None:
    print(message, flush=True)


class Linear:
    def __init__(self, authorization: str, label: str):
        self.authorization, self.label = authorization, label

    @classmethod
    def admin(cls):
        # Personal API keys go in the Authorization header as they are (no "Bearer").
        return cls(env("LINEAR_ADMIN_API_KEY"), "admin")

    @classmethod
    def agent(cls):
        body = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": env("LINEAR_AGENT_CLIENT_ID"),
                                       "client_secret": env("LINEAR_AGENT_CLIENT_SECRET"),
                                       "scope": "read,write,app:assignable"}).encode()
        req = urllib.request.Request(TOKEN_URL, data=body, method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                token = json.load(resp)["access_token"]
        except urllib.error.HTTPError as err:
            raise LinearError(f"the agent app's client-credentials login failed ({err.code}): "
                              f"{err.read().decode('utf-8', 'replace')[:300]}. Is client credentials turned on "
                              f"for the app, and are LINEAR_AGENT_CLIENT_ID and _SECRET right?") from err
        return cls(f"Bearer {token}", "agent")

    def query(self, document: str, variables: dict | None = None) -> dict:
        payload = json.dumps({"query": document, "variables": variables or {}}).encode()
        for attempt in range(4):
            req = urllib.request.Request(API_URL, data=payload, method="POST", headers={
                "Authorization": self.authorization, "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    data = json.load(resp)
                break
            except urllib.error.HTTPError as err:
                text = err.read().decode("utf-8", "replace")
                if err.code in (429, 500, 502, 503, 504) and attempt < 3:
                    time.sleep(min(float(err.headers.get("Retry-After") or 2 ** attempt), 30))
                    continue
                # GraphQL errors (bad input, no permission) come back as 400 with a JSON body.
                try:
                    data = json.loads(text)
                    break
                except ValueError:
                    raise LinearError(f"{self.label}: Linear API returned {err.code}: {text[:300]}") from err
            except (urllib.error.URLError, TimeoutError) as err:
                if attempt < 3:
                    time.sleep(2 ** attempt)
                    continue
                raise LinearError(f"{self.label}: Linear API: {err}") from err
        if data.get("errors"):
            raise LinearError(f"{self.label}: " + "; ".join(e.get("message", str(e)) for e in data["errors"]))
        return data["data"]


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except FileNotFoundError:
        return {}


def save_state(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
