"""Redundancy: two listener copies, one run per ticket, no lost webhooks (`make smoke-redundancy`).

Each part generates one plan, so use the stub model unless you want to pay for two real
plans (`make drill-duplicate` runs these checks with the stub model).

  1. Duplicate delivery across copies: the real Start Test Planning webhook plus 10 signed
     copies of it, 5 sent straight to each listener copy at once. Exactly one run starts;
     every other delivery is skipped.
  2. One copy down: stop listener copy 1, then Start Test Planning. The load balancer sends
     the webhook to copy 2, which runs the plan. Copy 1 is started again afterwards.
"""

import json
import subprocess
import time

from kit import (COPIES, NETWORK, POSTED, ROOT, attachments, check, docker, finish, healthy, hostname, new_story,
                 reviewer, sql, state, status, wait, wait_for_status)

TIMEOUT_S = 600

# Runs in a throwaway container on the demo's network: sends the same signed body N times at
# once straight to one copy (argv: N, the copy's container name). Linear's deliveries carry a
# webhookTimestamp the listener checks for freshness, so the body is stamped just before sending.
REPLAY = r'''
import hashlib, hmac, json, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
payload = json.loads(sys.stdin.read())
payload["webhookTimestamp"] = int(time.time() * 1000)
body = json.dumps(payload).encode()
secret = open("/state/webhook_secret").read().strip().encode()
signature = hmac.new(secret, body, hashlib.sha256).hexdigest()
def send(_):
    req = urllib.request.Request(f"http://{sys.argv[2]}:8000/linear/webhook", data=body, method="POST",
                                 headers={"Content-Type": "application/json", "Linear-Signature": signature})
    return urllib.request.urlopen(req, timeout=30).status
with ThreadPoolExecutor(int(sys.argv[1])) as pool:
    print(sorted(pool.map(send, range(int(sys.argv[1])))))
'''


def main():
    check(all(healthy(c) for c in COPIES), "both listener copies are healthy")
    names = {c: hostname(c) for c in COPIES}
    check(len(set(names.values())) == 2, f"the copies have different instance IDs {list(names.values())}")
    s = state()

    # 1. Duplicate delivery across copies.
    key, ticket_id = new_story()
    payload = json.dumps({
        "type": "Issue", "action": "update", "actor": {"id": s["admin_user_id"]},
        "data": {"id": ticket_id, "identifier": key, "stateId": s["state_ids"]["Ready for Test Planning"],
                 "state": {"name": "Ready for Test Planning"}},
        "updatedFrom": {"stateId": s["state_ids"]["Backlog"]},
    })
    check(reviewer.do(key, "Start Test Planning"), f"reviewer: Start Test Planning on {key}")
    replays = [subprocess.Popen(["docker", "run", "--rm", "-i", "--network", NETWORK, "-v", f"{ROOT / '.state'}:/state:ro",
                                 "python:3.12-slim", "python", "-c", REPLAY, "5", c], cwd=ROOT,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for c in COPIES]
    answers = [p.communicate(payload)[0].strip() for p in replays]
    check(answers == ["[200, 200, 200, 200, 200]"] * 2, f"10 duplicate deliveries accepted, 5 per copy {answers}")
    check(wait_for_status(key, "In Review", TIMEOUT_S), f"{key} reached In Review")
    runs = sql(f"select claimed_by, outcome from runs where ticket_id = '{ticket_id}'")
    check(len(runs) == 1, f"exactly one run from 11 deliveries {runs}")
    check(len(attachments(key)) == 1, f"exactly one plan attached {attachments(key)}")

    # 2. One copy down.
    down, up = COPIES
    check(docker("stop", down).returncode == 0, f"stopped {down}")
    # When a copy stops, Docker's DNS can briefly stop answering for the other names too
    # (jira-python, stage 6). Wait out that window before the move.
    time.sleep(8)
    try:
        key, ticket_id = new_story()
        moved = time.time()
        check(reviewer.do(key, "Start Test Planning"), f"reviewer: Start Test Planning on {key} with one copy down")
        while status(key) == "Ready for Test Planning" and time.time() - moved < 30:
            time.sleep(0.5)
        check(status(key) != "Ready for Test Planning",
              f"webhook still delivered: left Ready for Test Planning in {time.time() - moved:.1f}s")
        check(wait_for_status(key, "In Review", TIMEOUT_S), f"{key} reached In Review")
        runs = sql(f"select claimed_by, outcome from runs where ticket_id = '{ticket_id}'")
        check(len(runs) == 1 and runs[0][0] == names[up] and runs[0][1] in POSTED, f"one run, on the surviving copy {runs}")
    finally:
        docker("start", down)
    check(wait(lambda: healthy(down), f"{down} healthy again", timeout=120), f"{down} healthy again after restart")
    finish()


if __name__ == "__main__":
    main()
