"""Smoke test for the running stack: `make smoke-stack`, after `make demo`.

Checks:
  - both listener copies are up and healthy behind the load balancer, each its own instance
  - the coordination database has its schema
  - unsigned, wrongly signed and stale (replayed) webhooks are rejected
  - the tunnel reaches the listener over HTTPS, and the webhook points at it
  - real Linear deliveries reach the listeners through the tunnel, verified, spread
    across both copies, and the webhook is still on afterwards
  - the mail catcher is up
"""

import hashlib
import hmac
import json
import time

from kit import (COPIES, LISTENER, MAIL, TEAM_KEY, check, compose, finish, healthy, http, logs, now_rfc3339, reviewer,
                 sql, state, webhook, webhook_secret)

TABLES = {"claims", "runs", "failed_attempts", "plan_versions", "schema_migrations"}


def main():
    check(all(healthy(c) for c in COPIES), f"two healthy listener copies {COPIES}")
    instances, status, body = set(), 0, {}
    for _ in range(8):
        status, body = http("GET", f"{LISTENER}/health")
        if status == 200:
            instances.add(body["instance"])
    check(status == 200 and body.get("database") == "ok" and "001_initial.sql" in body.get("migrations", []),
          f"health through the load balancer: database ok, schema applied ({body})")
    check(body.get("webhook_secret") == "present", "webhook secret present")
    check(len(instances) == 2, f"load balancer reaches both copies {sorted(instances)}")

    tables = {r[0] for r in sql("select tablename from pg_tables where schemaname = 'public'")}
    check(TABLES <= tables, f"coordination tables exist {sorted(tables & TABLES)}")

    since = now_rfc3339()
    stale = json.dumps({"type": "Issue", "action": "update", "data": {},
                        "webhookTimestamp": int((time.time() - 300) * 1000)}).encode()
    signature = hmac.new(webhook_secret(), stale, hashlib.sha256).hexdigest()
    check(http("POST", f"{LISTENER}/linear/webhook", {"type": "Issue"})[0] == 401, "unsigned webhook rejected (401)")
    check(http("POST", f"{LISTENER}/linear/webhook", {"type": "Issue"}, {"Linear-Signature": "0" * 64})[0] == 401,
          "wrongly signed webhook rejected (401)")
    check(http("POST", f"{LISTENER}/linear/webhook", stale, {"Linear-Signature": signature})[0] == 401,
          "correctly signed but 5-minute-old webhook rejected as a replay (401)")

    hook = webhook()
    tunnel = hook["url"].removesuffix("/linear/webhook")
    tunnel_now = compose("run", "--rm", "--no-deps", "-T", "tools", "python", "/repo/linear/tunnel.py",
                         check_ok=False).stdout.strip()
    check(tunnel == tunnel_now, f"the webhook points at the tunnel's current address ({tunnel})")
    check(http("GET", f"{tunnel}/health")[0] == 200, "the tunnel reaches the listener over HTTPS")
    check(hook["enabled"], "webhook enabled")

    # Real deliveries: a throwaway story, retitled a few times. No state changes, so nothing starts.
    s = state()
    issue = reviewer.query("""mutation($input: IssueCreateInput!) { issueCreate(input: $input) {
        issue { id identifier } } }""", {"input": {"teamId": s["team_id"], "stateId": s["state_ids"]["Backlog"],
                                                   "title": "Stack smoke test story (fictional)"}})["issueCreate"]["issue"]
    key = issue["identifier"]
    for n in range(5):
        time.sleep(1)
        reviewer.query("mutation($id: String!, $input: IssueUpdateInput!) { issueUpdate(id: $id, input: $input) { success } }",
                       {"id": key, "input": {"title": f"Stack smoke test story (fictional) edit {n}"}})
    mine, received = [], []
    for _ in range(20):
        time.sleep(2)
        received = logs(since)
        mine = [e for e in received if e.get("msg") == "webhook" and e.get("ticket") == key]
        if len(mine) >= 6:
            break
    check(len(mine) == 6, f"all 6 deliveries for {key} (a create and 5 edits) verified and logged (got {len(mine)})")
    check(len({e["instance"] for e in mine}) == 2, f"deliveries spread across both copies {sorted({e['instance'] for e in mine})}")
    check(all(e.get("action") is None for e in mine if e["event"] == "Issue:update"), "title edits start nothing")
    bad = [e for e in received if "invalid signature" in e.get("msg", "")]
    replays = [e for e in received if "stale webhook" in e.get("msg", "")]
    check(len(bad) == 2 and len(replays) == 1, f"the bad deliveries above were logged as rejected ({len(bad)} unsigned "
                                              f"or wrongly signed, {len(replays)} stale)")
    check(webhook()["enabled"], "webhook still enabled after the deliveries")
    reviewer.query("mutation($id: String!) { issueArchive(id: $id) { success } }", {"id": key})

    check(http("GET", f"{MAIL}/api/v1/messages")[0] == 200, "mail catcher is up")
    finish(TEAM_KEY)


if __name__ == "__main__":
    main()
