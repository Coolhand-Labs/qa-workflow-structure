"""Smoke test for the running stack in AKS: `make smoke-stack`, after `make demo`.

Checks:
  - two ready listener copies, each its own instance
  - /health over HTTPS through the ingress: a valid certificate, database ok, schema applied
  - the coordination database has its tables (queried as the agent's identity)
  - unsigned or wrongly signed webhooks are rejected at the listener
  - real Jira Cloud deliveries reach the listeners, signed, through the ingress
  - only /jira/webhook and /health are exposed
  - mailpit is up
"""

import json
import ssl
import time
import urllib.error
import urllib.request

from kit import INGRESS_HOST, PROJECT_KEY, Forward, check, finish, logs, pods, reviewer, sql

TABLES = {"claims", "runs", "failed_attempts", "plan_versions", "schema_migrations"}
BASE = f"https://{INGRESS_HOST}"


def http(method, url, body=None, headers=None):
    data = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=15, context=ssl.create_default_context()) as resp:
            text = resp.read().decode()
            return resp.status, json.loads(text) if text.strip()[:1] in ("{", "[") else text
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode()[:300]
    except urllib.error.URLError as err:
        return 0, str(err)


def main():
    copies = pods()
    check(len(copies) == 2 and all(copies.values()), f"two ready listener copies {copies}")

    instances, status, body = set(), 0, {}
    for _ in range(12):
        status, body = http("GET", f"{BASE}/health")
        if status == 200:
            instances.add(body["instance"])
    check(status == 200, f"health over HTTPS with a trusted certificate ({status})")
    check(status == 200 and body.get("database") == "ok" and "001_initial.sql" in body.get("migrations", []),
          f"database ok, schema applied ({body})")
    check(instances == set(copies), f"the ingress reaches both copies {sorted(instances)}")

    tables = {r[0] for r in sql("select tablename from pg_tables where schemaname = 'public'")}
    check(TABLES <= tables, f"coordination tables exist {sorted(tables & TABLES)}")

    check(http("POST", f"{BASE}/jira/webhook", {"webhookEvent": "jira:issue_updated"})[0] == 401,
          "unsigned webhook rejected (401)")
    check(http("POST", f"{BASE}/jira/webhook", {"webhookEvent": "x"}, {"X-Hub-Signature": "sha256=" + "0" * 64})[0] == 401,
          "wrongly signed webhook rejected (401)")
    check(http("GET", f"{BASE}/")[0] == 404 and http("GET", f"{BASE}/docs")[0] == 404,
          "nothing but /jira/webhook and /health is exposed")

    # Real deliveries: a throwaway story, edited a few times (no status changes, so nothing starts).
    started = time.time()
    status, issue = reviewer.call("POST", "/rest/api/2/issue", {"fields": {
        "project": {"key": PROJECT_KEY}, "issuetype": {"name": "Story"},
        "summary": "Stack smoke test story (fictional)", "labels": ["smoke-test"]}})
    check(status == 201, "created a throwaway story")
    key = issue["key"]
    for n in range(5):
        reviewer.call("PUT", f"/rest/api/2/issue/{key}", {"fields": {"summary": f"Stack smoke test story (fictional) edit {n}"}})
    mine = []
    for _ in range(30):            # Jira Cloud delivers within seconds, but not always in order
        time.sleep(2)
        received = logs(int(time.time() - started) + 10)
        mine = [e for e in received if e.get("msg") == "webhook" and e.get("ticket") == key]
        if len(mine) >= 6:
            break
    check(len(mine) == 6, f"all 6 deliveries for {key} verified and logged (got {len(mine)})")
    check(len({e["instance"] for e in mine}) == 2, f"deliveries spread across both copies {sorted({e['instance'] for e in mine})}")
    rejected = [e for e in received if "invalid signature" in e.get("msg", "")]
    check(len(rejected) >= 2, f"the two bad deliveries above were logged as rejected (got {len(rejected)})")

    with Forward("svc/mailpit", 8025) as mail:
        check(http("GET", f"{mail.url}/api/v1/messages")[0] == 200, "mailpit is up")

    finish()


if __name__ == "__main__":
    main()
