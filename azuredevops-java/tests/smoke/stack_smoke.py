"""Smoke test for the running stack: `make smoke-stack` after `make demo`.

Checks:
  - both listener copies are up and healthy behind the load balancer, and the schema is applied
  - webhooks without the shared secret, or with a wrong one, are rejected (also through the tunnel)
  - real Azure DevOps service hooks reach the listeners through the tunnel and are spread across both copies
  - the mail catcher is up
"""

import json
import subprocess
import time

from common import REPO, check, env_value, finish, http, load_state, new_story, set_fields

LISTENER = f"http://localhost:{env_value('LISTENER_PORT', '8190')}"
MAIL = f"http://localhost:{env_value('MAIL_UI_PORT', '8125')}"
TABLES = {"claims", "runs", "failed_attempts", "plan_versions", "schema_migrations"}


def compose(*args):
    return subprocess.run(["docker", "compose", *args], cwd=REPO, capture_output=True, text=True)


def main():
    replicas = [c for c in compose("ps", "--format", "{{.Name}} {{.Health}}", "listener-app").stdout.split("\n") if c]
    check(len(replicas) == 2 and all(r.endswith(" healthy") for r in replicas), f"two healthy listener copies {replicas}")

    instances, status, body = set(), 0, {}
    for _ in range(8):
        status, body = http("GET", f"{LISTENER}/health")
        if status == 200:
            instances.add(body["instance"])
    check(status == 200 and body.get("database") == "ok" and "001_initial.sql" in body.get("migrations", []),
          "health through the load balancer: database ok, schema applied")
    check(body.get("runtime") == "java", "the listener is the Java runtime")
    check(len(instances) == 2, f"load balancer reaches both copies {sorted(instances)}")

    tables = compose("exec", "-T", "coord-db", "psql", "-U", "coord", "-d", "coord", "-Atc",
                     "select tablename from pg_tables where schemaname = 'public'").stdout.split()
    check(TABLES <= set(tables), f"coordination tables exist {sorted(set(tables) & TABLES)}")

    tunnel = load_state().get("tunnel_url", "")
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    check(http("POST", f"{LISTENER}/ado/webhook", {"eventType": "workitem.updated"})[0] == 401,
          "webhook without the secret rejected (401)")
    check(http("POST", f"{tunnel}/ado/webhook", {"eventType": "x"}, {"X-QA-Demo-Secret": "wrong"})[0] == 401,
          f"webhook with a wrong secret rejected through the tunnel (401) {tunnel}")

    # Real deliveries: a new story, edited a few times. Only edits, no state changes, so nothing starts.
    key = new_story("stories/01-cancel-visit.md")
    for n in range(5):
        set_fields(key, {"System.Title": f"Stack smoke test story (fictional) edit {n}"})
    mine = []
    for _ in range(30):
        time.sleep(2)
        logs = compose("logs", "--no-log-prefix", "--since", since, "listener-app").stdout
        received = [json.loads(line) for line in logs.splitlines() if line.startswith("{")]
        mine = [e for e in received if e.get("msg") == "webhook" and e.get("ticket") == key]
        if len(mine) >= 6:
            break
    check(len(mine) == 6, f"all 6 service hook deliveries for story {key} arrived and were logged (got {len(mine)})")
    check(len({e["instance"] for e in mine}) == 2, "deliveries spread across both listener copies")
    rejected = [e for e in received if "wrong secret" in e.get("msg", "")]
    check(len(rejected) == 2, f"the two bad deliveries above were logged as rejected (got {len(rejected)})")
    check(http("GET", f"{MAIL}/api/v1/messages")[0] == 200, "mail catcher is up")
    finish()


if __name__ == "__main__":
    main()
