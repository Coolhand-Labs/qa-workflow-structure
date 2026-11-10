"""Redundancy: two listener copies, one run per ticket, no lost webhooks. `make smoke-redundancy` after `make demo`.

Each part generates one plan, so use the stub model (LLM_MODE=stub) unless you want to pay for two real plans.

  1. Duplicate delivery across copies: the real Start Test Planning service hook plus 10 copies of it, 5 sent
     straight to each listener copy at once. Exactly one run starts; every other delivery is skipped.
  2. One copy down: stop listener copy 1, then Start Test Planning. The load balancer sends the webhook to
     copy 2, which runs the plan. Copy 1 is started again afterwards and must come back healthy.
"""

import json
import subprocess
import time

from common import (COPIES, NETWORK, REPO, attachments, check, docker, finish, healthy, hostname, new_story, set_state,
                    sql, status, wait_for_review)

TIMEOUT_S = 600

# Runs in a throwaway container on the demo's network: sends the same body N times at once straight to one
# copy, with the shared secret (argv: N, the copy's container name).
REPLAY = r'''
import sys, urllib.request
from concurrent.futures import ThreadPoolExecutor
body = sys.stdin.buffer.read()
secret = open("/state/webhook_secret").read().strip()
def send(_):
    req = urllib.request.Request(f"http://{sys.argv[2]}:8000/ado/webhook", data=body, method="POST",
                                 headers={"Content-Type": "application/json", "X-QA-Demo-Secret": secret})
    return urllib.request.urlopen(req, timeout=30).status
with ThreadPoolExecutor(int(sys.argv[1])) as pool:
    print(sorted(pool.map(send, range(int(sys.argv[1])))))
'''


def main():
    check(all(healthy(c) for c in COPIES), "both listener copies are healthy")
    names = {c: hostname(c) for c in COPIES}
    check(len(set(names.values())) == 2, f"the copies have different instance IDs {list(names.values())}")

    # 1. Duplicate delivery across copies.
    key = new_story()
    body = json.dumps({"eventType": "workitem.updated", "resource": {
        "workItemId": int(key), "fields": {"System.State": {"oldValue": "New", "newValue": "Ready for Test Planning"}},
        "revision": {"id": int(key), "fields": {"System.State": "Ready for Test Planning"}}}})
    check(set_state(key, "Ready for Test Planning"), f"reviewer: Start Test Planning on {key}")
    replays = [subprocess.Popen(["docker", "run", "--rm", "-i", "--network", NETWORK, "-v", f"{REPO / '.state'}:/state:ro",
                                 "python:3.12-slim", "python", "-c", REPLAY, "5", c], cwd=REPO,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for c in COPIES]
    answers = [p.communicate(body)[0].strip() for p in replays]
    check(answers == ["[204, 204, 204, 204, 204]"] * 2, f"10 duplicate deliveries accepted, 5 per copy {answers}")
    check(wait_for_review(key, TIMEOUT_S), f"{key} reached In Review")
    runs = sql(f"select claimed_by, outcome from runs where ticket_id = '{key}'")
    check(len(runs) == 1, f"exactly one run from 11 deliveries {runs}")
    check(len(attachments(key)) == 1, f"exactly one plan attached {attachments(key)}")

    # 2. One copy down.
    down, up = COPIES
    check(docker("stop", down).returncode == 0, f"stopped {down}")
    time.sleep(8)   # let Docker's DNS settle (see deploy/load-balancer/nginx.conf)
    try:
        key = new_story()
        changed = time.time()
        check(set_state(key, "Ready for Test Planning"), f"reviewer: Start Test Planning on {key} with one copy down")
        while status(key) == "Ready for Test Planning" and time.time() - changed < 60:
            time.sleep(0.5)
        check(status(key) != "Ready for Test Planning",
              f"webhook still delivered: left Ready for Test Planning in {time.time() - changed:.1f}s")
        check(wait_for_review(key, TIMEOUT_S), f"{key} reached In Review")
        runs = sql(f"select claimed_by, outcome from runs where ticket_id = '{key}'")
        check(runs == [[names[up], "posted"]], f"one run, on the surviving copy {runs}")
    finally:
        docker("start", down)
    started = time.time()
    while not healthy(down) and time.time() - started < 120:
        time.sleep(2)
    check(healthy(down), f"{down} healthy again after restart")
    finish()


if __name__ == "__main__":
    main()
