"""Redundancy (Build stage 6): two listener copies, one run per ticket, no lost webhooks.

Run with `make smoke-redundancy` after `make demo`. Needs python3 and the
docker CLI on the host. Each part generates one plan, so use the stub
model (LLM_MODE=stub) unless you want to pay for two real plans.

  1. Duplicate delivery across copies: the real Start Test Planning webhook
     plus 10 signed copies of it, 5 sent straight to each listener copy at
     once. Exactly one run starts; every other delivery is skipped.
  2. One copy down: stop listener copy 1, then use Start Test Planning.
     The load balancer sends the webhook to copy 2, which runs the plan.
     Copy 1 is started again afterwards and must come back healthy.
"""

import json
import pathlib
import re
import subprocess
import sys
import time

REPO = pathlib.Path(__file__).resolve().parents[2]
COPIES = ["qa-demo-cs-listener-app-1", "qa-demo-cs-listener-app-2"]
TIMEOUT_S = 600

sys.path.insert(0, str(REPO / "tests" / "smoke"))
from happy_path import check, failures, sql  # noqa: E402
from jira_smoke import Client, env_value  # noqa: E402

# Runs in a throwaway container on the demo's network, so it works whichever
# runtime the listener copies run: sends the same signed body N times at once
# straight to one copy (argv: N, the copy's container name).
REPLAY = r'''
import hashlib, hmac, sys, urllib.request
from concurrent.futures import ThreadPoolExecutor
body = sys.stdin.buffer.read()
secret = open("/state/webhook_secret").read().strip().encode()
signature = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
def send(_):
    req = urllib.request.Request(f"http://{sys.argv[2]}:8000/jira/webhook", data=body, method="POST",
                                 headers={"Content-Type": "application/json", "X-Hub-Signature": signature})
    return urllib.request.urlopen(req, timeout=30).status
with ThreadPoolExecutor(int(sys.argv[1])) as pool:
    print(sorted(pool.map(send, range(int(sys.argv[1])))))
'''


def docker(*args, **kwargs):
    return subprocess.run(["docker", *args], cwd=REPO, capture_output=True, text=True, **kwargs)


def hostname(container):
    return docker("inspect", "-f", "{{.Config.Hostname}}", container).stdout.strip()


def healthy(container):
    return docker("inspect", "-f", "{{.State.Health.Status}}", container).stdout.strip() == "healthy"


def main():
    agent = Client(token=(REPO / ".state" / "agent.token").read_text().strip())
    reviewer = Client()
    reviewer.call("POST", "/rest/auth/1/session",
                  {"username": "reviewer", "password": env_value("JIRA_REVIEWER_PASSWORD", "reviewer-demo")})

    def new_story():
        out = subprocess.run(["make", "-s", "story", "FILE=stories/01-cancel-visit.md"], cwd=REPO,
                             capture_output=True, text=True)
        key = re.search(r"Created (QA-\d+)", out.stdout).group(1)
        return key, agent.call("GET", f"/rest/api/2/issue/{key}?fields=summary")[1]["id"]

    def status(key):
        return agent.call("GET", f"/rest/api/2/issue/{key}?fields=status")[1]["fields"]["status"]["name"]

    def wait_for_review(key):
        started = time.time()
        while time.time() - started < TIMEOUT_S:
            if status(key) == "In Review":
                return True
            time.sleep(1)
        return False

    check(all(healthy(c) for c in COPIES), "both listener copies are healthy")
    names = {c: hostname(c) for c in COPIES}
    check(len(set(names.values())) == 2, f"the copies have different instance IDs {list(names.values())}")

    # 1. Duplicate delivery across copies.
    key, ticket_id = new_story()
    body = json.dumps({
        "webhookEvent": "jira:issue_updated",
        "issue": {"id": ticket_id, "key": key, "fields": {"status": {"name": "Ready for Test Planning"}}},
        "changelog": {"items": [{"field": "status", "fromString": "Backlog", "toString": "Ready for Test Planning"}]},
    })
    check(reviewer.call("POST", f"/rest/api/2/issue/{key}/transitions", {"transition": {"id": "11"}})[0] == 204,
          f"reviewer: Start Test Planning on {key}")
    replays = [subprocess.Popen(["docker", "run", "--rm", "-i", "--network", "qa-demo-cs_default", "-v", f"{REPO / '.state'}:/state:ro",
                                 "python:3.12-slim", "python", "-c", REPLAY, "5", c], cwd=REPO,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for c in COPIES]
    answers = [p.communicate(body)[0].strip() for p in replays]
    check(answers == ["[204, 204, 204, 204, 204]"] * 2, f"10 duplicate deliveries accepted, 5 per copy {answers}")
    check(wait_for_review(key), f"{key} reached In Review")
    runs = sql(f"select claimed_by, outcome from runs where ticket_id = '{ticket_id}'")
    check(len(runs) == 1, f"exactly one run from 11 deliveries {runs}")
    attachments = agent.call("GET", f"/rest/api/2/issue/{key}?fields=attachment")[1]["fields"]["attachment"]
    check(len(attachments) == 1, f"exactly one plan attached ({len(attachments)})")

    # 2. One copy down.
    down, up = COPIES
    check(docker("stop", down).returncode == 0, f"stopped {down}")
    # The first version of this test lost a webhook sent 8 seconds after the
    # stop, when Docker's DNS stopped answering for the shared name. Wait out
    # that window before clicking.
    time.sleep(8)
    try:
        key, ticket_id = new_story()
        clicked = time.time()
        check(reviewer.call("POST", f"/rest/api/2/issue/{key}/transitions", {"transition": {"id": "11"}})[0] == 204,
              f"reviewer: Start Test Planning on {key} with one copy down")
        while status(key) == "Ready for Test Planning" and time.time() - clicked < 30:
            time.sleep(0.5)
        check(status(key) != "Ready for Test Planning", f"webhook still delivered: left Ready for Test Planning in "
                                                        f"{time.time() - clicked:.1f}s")
        check(wait_for_review(key), f"{key} reached In Review")
        runs = sql(f"select claimed_by, outcome from runs where ticket_id = '{ticket_id}'")
        check(runs == [[names[up], "posted"]], f"one run, on the surviving copy {runs}")
    finally:
        docker("start", down)
    started = time.time()
    while not healthy(down) and time.time() - started < 120:
        time.sleep(2)
    check(healthy(down), f"{down} healthy again after restart")

    print(f"\n{len(failures)} failed" if failures else "\nAll passed")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
