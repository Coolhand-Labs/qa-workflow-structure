"""Smoke test for the Jira Cloud setup: `make smoke-jira`, after `make demo`.

Walks a throwaway story through every transition as the right user, with the
listener copies scaled to zero so the agent doesn't act on it (they're scaled
back to two at the end, even if a check fails). Checks:
  - both logins work, and the agent is the service account (an accountId)
  - the three seed stories exist, once each
  - the agent can transition, set custom fields and comment
  - only the Reviewers role can use Pass Review and Fail Review
  - a Fail Review comment is saved
  - the webhook is on, points at the ingress, and has no JQL filter (the listener ignores other projects)
Signed deliveries reaching the listener are smoke-stack's job.
"""

from kit import (INGRESS_HOST, PROJECT_KEY, WALKTHROUGH_LABEL, agent, check, cloud_http, finish, kubectl, new_story, reviewer,
                 wait_for_copies)

SEEDS = ("demo-sample", "demo-seed-formulary", "demo-seed-on-demand")


def main():
    me = agent.call("GET", "/rest/api/2/myself")
    kind = me[1].get("accountType") if me[0] == 200 else me
    check(me[0] == 200 and kind == "app", f"agent token works, as a service account ({kind})")
    you = reviewer.call("GET", "/rest/api/2/myself")
    check(you[0] == 200 and you[1].get("accountType") == "atlassian", "admin token works")

    for label in SEEDS:
        status, found = agent.call("POST", "/rest/api/3/search/jql",
                                   {"jql": f'project = {PROJECT_KEY} AND labels = "{label}"', "fields": ["status"]})
        check(status == 200 and len(found.get("issues", [])) == 1, f"seed story {label} exists once")

    hook = cloud_http.Jira.admin().get(f"/rest/webhooks/1.0/webhook/{cloud_http.load_state()['webhook_id']}")
    check(hook.get("enabled") is True, "webhook enabled")
    check(hook.get("url") == f"https://{INGRESS_HOST}/jira/webhook", f"webhook points at the ingress ({hook.get('url')})")
    jql = (hook.get("filters") or {}).get("issue-related-events-section") or ""
    check(not jql, f"webhook has no JQL filter (Jira Cloud drops filtered events) ({jql!r})")

    kubectl("scale", "deployment/listener-app", "--replicas=0")
    try:
        walk()
    finally:
        kubectl("scale", "deployment/listener-app", "--replicas=2")
        wait_for_copies()
    finish()


def walk():
    key, _ = new_story(labels=("smoke-test", WALKTHROUGH_LABEL))
    steps = [
        lambda: check(reviewer.do(key, "Start Test Planning"), "reviewer: Start Test Planning"),
        lambda: check(agent.do(key, "Begin Generation"), "agent: Begin Generation"),
        lambda: check(agent.call("PUT", f"/rest/api/2/issue/{key}", {"fields": {
            agent._custom_field_ids()["test_plan_version"]: 1,
            agent._custom_field_ids()["agent_run_id"]: "run-smoke"}})[0] == 204, "agent sets custom fields"),
        lambda: check(agent.do(key, "Submit for Review"), "agent: Submit for Review"),
        lambda: check(not {"Pass Review", "Fail Review"} & agent.available(key),
                      f"agent can't use Pass Review or Fail Review {sorted(agent.available(key))}"),
        lambda: check({"Pass Review", "Fail Review"} <= reviewer.available(key), "reviewer sees Pass Review and Fail Review"),
        lambda: check(reviewer.do(key, "Fail Review", comment="Please add an expired-license scenario."),
                      "reviewer: Fail Review with a comment"),
        lambda: check(any("expired-license" in c.body and c.author != agent.username() for c in agent.comments(key)),
                      "the Fail Review comment is saved, by the reviewer"),
        lambda: check(agent.do(key, "Resubmit for Review"), "agent: Resubmit for Review"),
        lambda: check(reviewer.do(key, "Pass Review"), "reviewer: Pass Review"),
        lambda: check(agent.issue(key, "status")["fields"]["status"]["name"] == "Ready for Development",
                      "story ends in Ready for Development"),
    ]
    for step in steps:
        if not step():
            break


if __name__ == "__main__":
    main()
