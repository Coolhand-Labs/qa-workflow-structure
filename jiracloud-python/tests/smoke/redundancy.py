"""Redundancy: two listener copies, one run per ticket, no lost webhooks (`make smoke-redundancy`).

Each part generates one plan, so use the stub model unless you want to pay for two real plans.

  1. Duplicate delivery across copies: the real Start Test Planning webhook plus 10 signed
     copies of it, 5 sent straight to each listener pod at once (port-forwarded, past the
     ingress). Exactly one run starts; every other delivery is skipped.
  2. One copy down: the deployment is scaled to one copy, then Start Test Planning. The
     webhook reaches the survivor, which runs the plan. Scaled back to two afterwards.
"""

import hashlib
import hmac
import json
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from kit import (Forward, attachments, check, finish, kubectl, new_story, pods, reviewer, sql, status,
                 wait_for_copies, wait_for_status, webhook_secret)

TIMEOUT_S = 600


def replay(pod, body, secret, n=5):
    signature = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
    with Forward(f"pod/{pod}", 8000) as fwd:
        def send(_):
            req = urllib.request.Request(f"{fwd.url}/jira/webhook", data=body, method="POST",
                                         headers={"Content-Type": "application/json", "X-Hub-Signature": signature})
            return urllib.request.urlopen(req, timeout=30).status
        with ThreadPoolExecutor(n) as pool:
            return sorted(pool.map(send, range(n)))


def main():
    copies = pods()
    check(len(copies) == 2 and all(copies.values()), f"both listener copies are ready {sorted(copies)}")
    secret = webhook_secret().encode()

    # 1. Duplicate delivery across copies.
    key, ticket_id = new_story()
    body = json.dumps({
        "webhookEvent": "jira:issue_updated",
        "issue": {"id": ticket_id, "key": key, "fields": {"status": {"name": "Ready for Test Planning"}}},
        "changelog": {"items": [{"field": "status", "fromString": "Backlog", "toString": "Ready for Test Planning"}]},
    }).encode()
    check(reviewer.do(key, "Start Test Planning"), f"reviewer: Start Test Planning on {key}")
    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(lambda pod: replay(pod, body, secret), sorted(copies)))
    check(answers == [[204] * 5] * 2, f"10 duplicate deliveries accepted, 5 per copy {answers}")
    check(wait_for_status(key, "In Review", TIMEOUT_S), f"{key} reached In Review")
    runs = sql(f"select claimed_by, outcome from runs where ticket_id = '{ticket_id}'")
    check(len(runs) == 1, f"exactly one run from 11 deliveries {runs}")
    check(len(attachments(key)) == 1, f"exactly one plan attached {attachments(key)}")

    # 2. One copy down.
    kubectl("scale", "deployment/listener-app", "--replicas=1")
    try:
        if not check(wait_for_copies(1, timeout=120) and len(pods()) == 1, f"scaled down to one copy {sorted(pods())}"):
            return
        survivor = next(iter(pods()))
        time.sleep(5)    # let the ingress drop the stopped copy's endpoint
        key, ticket_id = new_story()
        clicked = time.time()
        check(reviewer.do(key, "Start Test Planning"), f"reviewer: Start Test Planning on {key} with one copy down")
        while status(key) == "Ready for Test Planning" and time.time() - clicked < 30:
            time.sleep(0.5)
        check(status(key) != "Ready for Test Planning",
              f"webhook still delivered: left Ready for Test Planning in {time.time() - clicked:.1f}s")
        check(wait_for_status(key, "In Review", TIMEOUT_S), f"{key} reached In Review")
        runs = sql(f"select claimed_by, outcome from runs where ticket_id = '{ticket_id}'")
        check(len(runs) == 1 and runs[0][0] == survivor and runs[0][1] in ("posted", "posted_with_blockers"),
              f"one run, on the surviving copy {runs}")
    finally:
        kubectl("scale", "deployment/listener-app", "--replicas=2")
    check(wait_for_copies(2), "two copies ready again")
    finish()


if __name__ == "__main__":
    main()
