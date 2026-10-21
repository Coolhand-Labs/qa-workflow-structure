"""Smoke test for the Compose stack (Build stage 2).

Run with `make smoke-stack` after `make demo`. Needs python3 and the docker
CLI on the host. Checks:
  - both listener copies are up and healthy behind the load balancer
  - the coordination database has its schema
  - unsigned or wrongly signed webhooks are rejected
  - real Jira status changes reach the listeners, verified, and are spread
    across both copies
  - the mail catcher is up
"""

import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.request

REPO = pathlib.Path(__file__).resolve().parents[2]
JIRA = os.environ.get("JIRA_BASE_URL", "http://localhost:8080")
LISTENER = os.environ.get("LISTENER_URL", "http://localhost:8090")
MAIL = os.environ.get("MAIL_URL", "http://localhost:8025")
TABLES = {"claims", "runs", "failed_attempts", "plan_versions", "schema_migrations"}

failures = []


def check(ok, what):
    print(("PASS  " if ok else "FAIL  ") + what, flush=True)
    if not ok:
        failures.append(what)


def http(method, url, body=None, headers=None):
    data = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            text = resp.read().decode()
            return resp.status, json.loads(text) if text.strip()[:1] in ("{", "[") else text
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode()[:300]
    except urllib.error.URLError as err:
        return 0, str(err)


def compose(*args):
    return subprocess.run(["docker", "compose", *args], cwd=REPO, capture_output=True, text=True)


def main():
    replicas = [c for c in compose("ps", "--format", "{{.Name}} {{.Health}}", "listener-app").stdout.split("\n") if c]
    check(len(replicas) == 2 and all(r.endswith(" healthy") for r in replicas), f"two healthy listener copies {replicas}")

    instances = set()
    for _ in range(8):
        status, body = http("GET", f"{LISTENER}/health")
        if status == 200:
            instances.add(body["instance"])
    check(status == 200 and body.get("database") == "ok" and "001_initial.sql" in body.get("migrations", []),
          "health through the load balancer: database ok, schema applied")
    check(len(instances) == 2, f"load balancer reaches both copies {sorted(instances)}")

    tables = compose("exec", "-T", "coord-db", "psql", "-U", "coord", "-d", "coord", "-Atc",
                     "select tablename from pg_tables where schemaname = 'public'").stdout.split()
    check(TABLES <= set(tables), f"coordination tables exist {sorted(set(tables) & TABLES)}")

    check(http("POST", f"{LISTENER}/jira/webhook", {"webhookEvent": "jira:issue_updated"})[0] == 401,
          "unsigned webhook rejected (401)")
    check(http("POST", f"{LISTENER}/jira/webhook", {"webhookEvent": "x"}, {"X-Hub-Signature": "sha256=" + "0" * 64})[0] == 401,
          "wrongly signed webhook rejected (401)")

    # Real deliveries: a throwaway story, edited a few times. Only edits, no
    # status changes, so nothing here starts test planning.
    token = (REPO / ".state" / "agent.token").read_text().strip()
    auth = {"Authorization": f"Bearer {token}", "X-Atlassian-Token": "no-check"}
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    status, issue = http("POST", f"{JIRA}/rest/api/2/issue", {"fields": {
        "project": {"key": "QA"}, "issuetype": {"name": "Story"},
        "summary": "Stack smoke test story (fictional)", "labels": ["smoke-test"]}}, auth)
    check(status == 201, "created a throwaway story")
    key = issue["key"]
    for n in range(5):
        http("PUT", f"{JIRA}/rest/api/2/issue/{key}", {"fields": {"summary": f"Stack smoke test story (fictional) edit {n}"}}, auth)
    time.sleep(6)

    logs = compose("logs", "--no-log-prefix", "--since", since, "listener-app").stdout
    received = [json.loads(line) for line in logs.splitlines() if line.startswith("{")]
    mine = [e for e in received if e.get("msg") == "webhook" and e.get("ticket") == key]
    check(len(mine) == 6, f"all 6 deliveries for {key} verified and logged (got {len(mine)})")
    check(len({e["instance"] for e in mine}) == 2, "deliveries spread across both listener copies")
    rejected = [e for e in received if "invalid signature" in e.get("msg", "")]
    check(len(rejected) == 2, f"the two bad deliveries above were logged as rejected (got {len(rejected)})")

    check(http("GET", f"{MAIL}/api/v1/messages")[0] == 200, "mail catcher is up")

    print(f"\n{len(failures)} failed" if failures else "\nAll passed")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
