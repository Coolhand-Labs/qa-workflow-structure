"""Smoke test for the Linear setup: `make smoke-linear`, after `make demo`.

Checks:
  - both logins work: you are a workspace admin, and the agent is its OAuth app (an app user)
  - the team has the workflow's six states, with the right types
  - the three seed stories exist, once each
  - the webhook is on, covers the team's issues, and its address reaches the listener
  - walking a throwaway story through every verb, as the right user: the agent can move
    it, mirror fields, upload and read back a file, comment and assign; the reviewer's
    comment is credited to the reviewer; the agent's client refuses a verb from the wrong state

Linear itself doesn't limit who may move an issue where: the verbs are our code's table
(TRANSITIONS), and Pass Review and Fail Review are yours by convention. See "Linear +
Python demo" in the plan.

The walk happens with the webhook paused and the listener copies stopped, so the agent
doesn't act on the story; both come back at the end, even if a check fails. Signed
deliveries reaching the listener are smoke-stack's job.
"""

import json

from kit import (COPIES, ROOT, TEAM_KEY, WALKTHROUGH_LABEL, LinearError, agent, check, compose, finish, healthy, http,
                 new_story, reviewer, set_webhook, state, status, wait, webhook)

CONFIG = json.loads((ROOT / "linear" / "linear.json").read_text())


def main():
    s = state()
    me = reviewer.query("query { viewer { id name admin app } }")["viewer"]
    check(me["admin"] and not me["app"], f"your API key works, as an admin ({me['name']})")
    app = agent.query("query { viewer { id name app } }")["viewer"]
    check(app["app"] and app["id"] == s["agent_user_id"], f"the agent's client credentials work, as an app user ({app['name']})")

    team = reviewer.query("""query($key: String!) { teams(filter: {key: {eq: $key}}) { nodes { id
        states(first: 100) { nodes { name type } } } } }""", {"key": TEAM_KEY})["teams"]["nodes"]
    check(len(team) == 1 and team[0]["id"] == s["team_id"], f"team {TEAM_KEY} exists, the one setup made")
    states = {st["name"]: st["type"] for st in team[0]["states"]["nodes"]} if team else {}
    for spec in CONFIG["states"]:
        check(states.get(spec["name"]) == spec["type"], f"state {spec['name']} ({spec['type']})")
    extra = sorted(set(states) - {spec["name"] for spec in CONFIG["states"]})
    check(set(extra) <= {"Canceled", "Duplicate"}, f"no other states but Linear's reserved ones {extra}")

    for _, label in CONFIG["seed_stories"]:
        found = reviewer.query("""query($key: String!, $label: String!) { issues(filter: {team: {key: {eq: $key}},
            labels: {name: {eq: $label}}}) { nodes { identifier } } }""", {"key": TEAM_KEY, "label": label})
        check(len(found["issues"]["nodes"]) == 1, f"seed story {label} exists once")
    check(bool(agent.search(["Backlog"], limit=5)), "the agent's app can read the team's issues")

    hook = webhook()
    check(hook["enabled"], "webhook enabled")
    check(hook["resourceTypes"] == ["Issue"] and (hook.get("team") or {}).get("key") == TEAM_KEY,
          f"webhook covers {TEAM_KEY}'s issues {hook['resourceTypes']}")
    health = http("GET", hook["url"].replace("/linear/webhook", "/health"))
    check(health[0] == 200, f"the webhook's address reaches the listener through the tunnel ({hook['url']})")

    set_webhook(False)
    compose("stop", "listener-app")
    try:
        walk(s)
    finally:
        compose("start", "listener-app")
        check(set_webhook(True), "webhook enabled again")
        wait(lambda: all(healthy(c) for c in COPIES), "listener copies back")
    finish()


def walk(s):
    key, _ = new_story(labels=("smoke-test", WALKTHROUGH_LABEL))
    note = b"# Smoke test\n\nAn uploaded file, read back by the agent (fictional).\n"

    def upload():
        attachment_id = agent.attach(key, "smoke-upload.md", note)
        return agent.attachment(attachment_id).encode() == note

    def agent_refuses():
        try:
            agent.transition(key, "Resubmit for Review")    # only from Revising
            return False
        except LinearError:
            return True

    steps = [
        lambda: check(reviewer.do(key, "Start Test Planning"), "reviewer: Start Test Planning"),
        lambda: check(move(key, "Begin Generation"), "agent: Begin Generation"),
        lambda: check(set_and_read(key), "agent mirrors fields onto the issue and reads them back"),
        lambda: check(upload(), "agent uploads a file and downloads it again"),
        lambda: check(assign_round_trip(key, s["agent_user_id"]), "agent assigns itself, then unassigns"),
        lambda: check(move(key, "Submit for Review"), "agent: Submit for Review"),
        lambda: check(agent_refuses(), "agent's client refuses Resubmit for Review from In Review"),
        lambda: check(comment_by(key, s["admin_user_id"]), "the reviewer's comment is credited to the reviewer"),
        lambda: check(reviewer.do(key, "Fail Review"), "reviewer: Fail Review"),
        lambda: check(agent_comment(key, s["agent_user_id"]), "the agent's comment is credited to the agent"),
        lambda: check(move(key, "Resubmit for Review"), "agent: Resubmit for Review"),
        lambda: check(reviewer.do(key, "Pass Review"), "reviewer: Pass Review"),
        lambda: check(status(key) == "Ready for Development", "story ends in Ready for Development"),
        lambda: check([c.to_status for c in agent.status_history(key)] == [
            "Backlog", "Ready for Test Planning", "Generating", "In Review", "Revising", "In Review",
            "Ready for Development"], "Linear's history has every move, in order"),
    ]
    for step in steps:
        if not step():
            break


def move(key, verb):
    try:
        agent.transition(key, verb)
        return True
    except LinearError as err:
        print(f"      {verb} refused: {err}", flush=True)
        return False


def set_and_read(key):
    agent.set_fields(key, {"test_plan_version": 1, "agent_run_id": "run-smoke"})
    agent.set_fields(key, {"critic_blockers_unresolved": "false"})    # merged with what is there
    values = agent.fields(key)
    return values.get("test_plan_version") == 1 and values.get("agent_run_id") == "run-smoke" \
        and values.get("critic_blockers_unresolved") == "false"


def assign_round_trip(key, agent_user_id):
    agent.assign(key, agent_user_id)
    mine = agent.get_ticket(key).assignee == agent_user_id
    agent.assign(key, None)
    return mine and agent.get_ticket(key).assignee is None


def comment_by(key, admin_user_id):
    reviewer.add_comment(key, "Please add an expired-license scenario. (Smoke test, fictional.)")
    return any("expired-license" in c.body and c.author == admin_user_id for c in agent.comments(key))


def agent_comment(key, agent_user_id):
    agent.add_comment(key, "Smoke test: the agent's comment. (Posted by the test plan agent.)")
    return any("the agent's comment" in c.body and c.author == agent_user_id for c in agent.comments(key))


if __name__ == "__main__":
    main()
