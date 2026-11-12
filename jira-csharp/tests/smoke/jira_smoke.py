"""Smoke test for the Jira bootstrap (Build stage 1).

Run with `make smoke-jira` against a demo Jira that `make demo` has set up.
It needs python3 and the docker CLI on the host.

It starts a stub listener on the demo network under the `listener` name,
walks a throwaway story through every transition as the right users, and
checks:
  - the three seed stories exist, once each, in Backlog
  - the agent token can transition, set custom fields and comment
  - only the Reviewers role can use Pass Review and Fail Review
  - a Fail Review comment is saved
  - every status change sends a webhook, signed with the shared secret

The stub takes the `listener` name on the network, so don't run this while
the real listener is up (from stage 2 on, use the end-to-end tests).
"""

import base64
import hashlib
import hmac
import http.cookiejar
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.request

REPO = pathlib.Path(__file__).resolve().parents[2]
JIRA = os.environ.get("JIRA_BASE_URL", "http://localhost:8280")
NETWORK = "qa-demo-cs_default"
STUB_NAME = "qa-cs-smoke-listener"
STUB = r'''
import http.server, json, hmac, hashlib
secret = open("/state/webhook_secret").read().strip().encode()
class Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        expected = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
        signed = hmac.compare_digest(self.headers.get("X-Hub-Signature", ""), expected)
        event = json.loads(body)
        to = [i.get("toString") for i in (event.get("changelog") or {}).get("items", []) if i.get("field") == "status"]
        print(json.dumps({"key": event.get("issue", {}).get("key"), "signed": signed, "to": to}), flush=True)
        self.send_response(204)
        self.end_headers()
    def log_message(self, *args):
        pass
http.server.HTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
'''


def env_value(name, default):
    env_file = REPO / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.startswith(f"{name}=") and line.split("=", 1)[1].strip():
                return line.split("=", 1)[1].strip()
    return os.environ.get(name, default)


class Client:
    """Jira REST as one user: bearer token for the agent, session for people."""

    def __init__(self, token=None):
        self.token = token
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, method, path, body=None):
        headers = {"X-Atlassian-Token": "no-check", "Accept": "*/*", "Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(JIRA + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req) as resp:
                text = resp.read().decode()
                return resp.status, json.loads(text) if text.strip()[:1] in ("{", "[") else text
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode()[:300]


failures = []


def check(ok, what):
    print(("PASS  " if ok else "FAIL  ") + what, flush=True)
    if not ok:
        failures.append(what)
    return ok


def main():
    if subprocess.run(["docker", "ps", "-q", "--filter", "name=qa-demo-cs-listener"], capture_output=True, text=True).stdout.strip():
        sys.exit("The real listener is running; this smoke test would collide with it. Use the end-to-end tests.")

    agent = Client(token=(REPO / ".state" / "agent.token").read_text().strip())
    reviewer = Client()
    reviewer.call("POST", "/rest/auth/1/session",
                  {"username": "reviewer", "password": env_value("JIRA_REVIEWER_PASSWORD", "reviewer-demo")})

    subprocess.run(["docker", "rm", "-f", STUB_NAME], capture_output=True)
    subprocess.run(["docker", "run", "-d", "--name", STUB_NAME, "--network", NETWORK, "--network-alias", "listener",
                    "-v", f"{REPO / '.state'}:/state:ro", "python:3.12-slim", "python", "-u", "-c", STUB],
                   check=True, capture_output=True)
    # Jira skips a webhook for ~10s after repeated failures (for example while
    # no listener existed), so give any back-off time to clear.
    time.sleep(12)

    for label in ("demo-sample", "demo-seed-formulary", "demo-seed-on-demand"):
        status, found = agent.call("POST", "/rest/api/2/search",
                                   {"jql": f'project = QA AND labels = "{label}"', "fields": ["status"]})
        check(status == 200 and found["total"] == 1 and found["issues"][0]["fields"]["status"]["name"] == "Backlog",
              f"seed story {label} exists once and is in Backlog")

    status, issue = agent.call("POST", "/rest/api/2/issue", {"fields": {
        "project": {"key": "QA"}, "issuetype": {"name": "Story"},
        "summary": "Smoke test story (fictional)", "labels": ["smoke-test"]}})
    key = issue["key"]
    fields = {f["name"]: f["id"] for f in agent.call("GET", "/rest/api/2/field")[1] if f.get("custom")}

    def transition(who, transition_id, comment=None):
        body = {"transition": {"id": transition_id}}
        if comment:
            body["update"] = {"comment": [{"add": {"body": comment}}]}
        return who.call("POST", f"/rest/api/2/issue/{key}/transitions", body)[0] == 204

    def available(who):
        return {t["name"] for t in who.call("GET", f"/rest/api/2/issue/{key}/transitions")[1]["transitions"]}

    steps = [
        lambda: check(transition(reviewer, "11"), "reviewer: Start Test Planning"),
        lambda: check(transition(agent, "21"), "agent: Begin Generation"),
        lambda: check(agent.call("PUT", f"/rest/api/2/issue/{key}", {"fields": {
            fields["test_plan_version"]: 1, fields["agent_run_id"]: "run-smoke"}})[0] == 204,
            "agent sets custom fields"),
        lambda: check(transition(agent, "31"), "agent: Submit for Review"),
        lambda: check(available(agent) == set(), "agent can't use Pass Review or Fail Review"),
        lambda: check(available(reviewer) == {"Pass Review", "Fail Review"}, "reviewer sees Pass Review and Fail Review"),
        lambda: check(transition(reviewer, "51", comment="Please add an expired-license scenario."),
                      "reviewer: Fail Review with a comment"),
        lambda: check(any("expired-license" in c["body"] and c["author"]["name"] == "reviewer"
                          for c in agent.call("GET", f"/rest/api/2/issue/{key}/comment")[1]["comments"]),
                      "the Fail Review comment is saved"),
        lambda: check(transition(agent, "61"), "agent: Resubmit for Review"),
        lambda: check(transition(reviewer, "41"), "reviewer: Pass Review"),
        lambda: check(agent.call("GET", f"/rest/api/2/issue/{key}?fields=status")[1]["fields"]["status"]["name"]
                      == "Ready for Development", "story ends in Ready for Development"),
    ]
    for step in steps:
        if not step():
            break

    time.sleep(5)
    logs = subprocess.run(["docker", "logs", STUB_NAME], capture_output=True, text=True)
    events = [json.loads(line) for line in logs.stdout.splitlines() if line.startswith("{")]
    mine = [e for e in events if e["key"] == key]
    seen = [t for e in mine for t in e["to"]]
    check(seen == ["Ready for Test Planning", "Generating", "In Review", "Revising", "In Review", "Ready for Development"],
          f"a webhook for every status change {seen}")
    check(bool(mine) and all(e["signed"] for e in mine), f"all {len(mine)} webhooks signed with the shared secret")

    if failures:
        print(f"\n--- stub listener output ---\n{logs.stdout[-1500:]}{logs.stderr[-1500:]}")
    subprocess.run(["docker", "rm", "-f", STUB_NAME], capture_output=True)
    print(f"\n{len(failures)} failed" if failures else "\nAll passed")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
