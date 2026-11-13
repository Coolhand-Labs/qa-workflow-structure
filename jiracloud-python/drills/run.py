"""Failure drills: each recovery path, scripted and repeatable, in AKS.

    make drill-<name>     one drill
    make drills           all of them, in order (about 15 minutes)

Run after `make demo`. They run in the tools container, like the smoke tests.

The drills switch the listener copies to the stub model and short timings (by patching
their ConfigMap and rolling them), so they cost nothing and finish in minutes: claims
expire after 15 seconds, the poller runs every 5 seconds, and a ticket counts as stuck
after 5 seconds. The previous settings are put back at the end, even if a drill fails.

To make a run hang or run slow, a drill adds "[drill:slow Ns]" to the story's
description: the stub model then takes N seconds to answer. A run re-reads the story
when it starts, so removing the marker makes the next run fast again.

Drills:
  duplicate      the same webhook delivered 11 times across both listener copies: one
                 run; then one copy gone: nothing lost (tests/smoke/redundancy.py)
  kill-run       the pod running a plan is force-deleted: the claim expires, the poller
                 records an expired-claim failure and a new run finishes the plan
  late-finish    a run slowed past its claim expiry: a new run takes over and posts; the
                 slow run's output is discarded, with a timeout comment, an ops email and
                 one failed attempt
  cutoff         runs that keep hanging: after more than 3 failed attempts no more runs
                 start, and TechOps is told once
  webhooks-off   the Jira webhook disabled: the poller alone picks the ticket up
  db-down        a NetworkPolicy cuts the copies off from the database: no run starts and
                 the ticket waits; once it's lifted, the poller recovers it
  no-feedback    Fail Review with no comments: the agent asks what to change, no new version
  self-check-cap a story the critic can't pass: the plan posts after 3 rounds with an
                 Unresolved critic blockers section
  policy-warning a story that conflicts with company policy: the plan leads with a warning
"""

import json
import os
import pathlib
import socket
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tests" / "smoke"))
from kit import (add_marker, agent_comments, attachments, check, comments, emails, failed_attempts,  # noqa: E402
                 fields, kubectl, new_story, plan_text, pods, remove_marker, reviewer, runs, set_settings,
                 set_webhook, settings, sql, status, wait, wait_for_copies, failures)

DRILL_ENV = {"LLM_MODE": "stub", "CLAIM_EXPIRY_SECONDS": "15", "TIME_BUDGET_SECONDS": "10",
             "POLL_INTERVAL_SECONDS": "5", "STATE_AGE_SECONDS": "5"}
SMOKE = pathlib.Path(__file__).resolve().parents[1] / "tests" / "smoke"


def drill_duplicate():
    result = subprocess.run([sys.executable, str(SMOKE / "redundancy.py")])
    check(result.returncode == 0, "redundancy checks (tests/smoke/redundancy.py) passed")


def drill_kill_run():
    began = time.time()
    key, ticket_id = new_story(marker="[drill:slow 600s]")
    check(reviewer.do(key, "Start Test Planning"), f"Start Test Planning on {key}")
    wait(lambda: runs(ticket_id), "a run claimed the ticket")
    holder = runs(ticket_id)[0][2]
    check(kubectl("delete", "pod", holder, "--grace-period=0", "--force", check_ok=False).returncode == 0,
          f"force-deleted {holder}, which was running the plan")
    remove_marker(key)
    check(wait(lambda: status(key) == "In Review", "plan posted by a new run", timeout=120), f"{key} reached In Review")
    check([r[0] for r in runs(ticket_id)] == ["expired", "posted"], f"first run expired, second posted {runs(ticket_id)}")
    check(failed_attempts(ticket_id) == ["expired_claim"], f"one expired-claim failure {failed_attempts(ticket_id)}")
    check(attachments(key) == [f"test-plan-{key}-v1.md"], f"exactly one plan {attachments(key)}")
    check(fields(key, "failed_attempt_count")["failed_attempt_count"] == 1, "failed_attempt_count shows 1 in Jira")
    alerts = emails("stuck ticket", began)
    check(any(key in a["text"] and "crashed or hung" in a["text"] for a in alerts), "TechOps alerted about the crash")
    wait_for_copies()


def drill_late_finish():
    began = time.time()
    key, ticket_id = new_story(marker="[drill:slow 30s]")    # the claim expires after 15s
    check(reviewer.do(key, "Start Test Planning"), f"Start Test Planning on {key}")
    wait(lambda: runs(ticket_id), "the slow run claimed the ticket")
    remove_marker(key)                                       # so the run that takes over is fast
    check(wait(lambda: status(key) == "In Review", "a new run took over and posted", timeout=90), f"{key} reached In Review")
    check(wait(lambda: "late_finish" in [r[0] for r in runs(ticket_id)], "the slow run finished late", timeout=60),
          "the slow run finished after its claim expired")
    check(sorted(r[0] for r in runs(ticket_id)) == ["late_finish", "posted"], f"runs {runs(ticket_id)}")
    check(failed_attempts(ticket_id) == ["late_finish"], f"one failed attempt, a late finish {failed_attempts(ticket_id)}")
    check(attachments(key) == [f"test-plan-{key}-v1.md"], f"the late output was discarded {attachments(key)}")
    check(any("after its claim had expired" in c.body for c in comments(key)), "timeout comment on the ticket")
    mail = emails(f"Late finish on {key}", began)
    check(bool(mail) and mail[0]["to"] == ["ops@example.com"], "ops emailed about the late finish")


def drill_cutoff():
    began = time.time()
    key, ticket_id = new_story(marker="[drill:slow 600s]")   # every run hangs
    try:
        check(reviewer.do(key, "Start Test Planning"), f"Start Test Planning on {key}")
        check(wait(lambda: sql(f"select 1 from cutoff_alerts where ticket_id = '{ticket_id}'"),
                   "the poller reached the cutoff", timeout=240, interval=3), "cutoff reached")
        time.sleep(20)                                       # more than a claim expiry plus a poll
        check(failed_attempts(ticket_id) == ["expired_claim"] * 4, f"4 failed attempts {failed_attempts(ticket_id)}")
        check(len(runs(ticket_id)) == 5, f"5 runs, then no more {[r[0] for r in runs(ticket_id)]}")
        check(status(key) == "Generating", "the ticket waits in Generating for a person")
        check(fields(key, "failed_attempt_count")["failed_attempt_count"] == 4, "failed_attempt_count shows 4 in Jira")
        alerts = [a for a in emails("stuck ticket", began) if "manual attention" in a["text"] and key in a["text"]]
        check(len(alerts) == 1 and alerts[0]["to"] == ["techops@example.com"], f"TechOps told once ({len(alerts)})")
    finally:
        kubectl("rollout", "restart", "deployment/listener-app")    # ends the hanging runs
        kubectl("rollout", "status", "deployment/listener-app", "--timeout=300s")
        wait_for_copies()


def drill_webhooks_off():
    check(set_webhook(False) is False, "the Jira webhook disabled")
    try:
        key, ticket_id = new_story()
        clicked = time.time()
        check(reviewer.do(key, "Start Test Planning"), f"Start Test Planning on {key}")
        time.sleep(3)
        check(status(key) == "Ready for Test Planning", "no webhook: the ticket is still waiting after 3s")
        check(wait(lambda: status(key) != "Ready for Test Planning", "the poller picked it up", timeout=90),
              "picked up without a webhook")
        took = time.time() - clicked
        # State age plus one poll interval, plus slack for Jira Cloud's search index, which lags writes.
        check(took <= 5 + 5 + 20, f"within the state age plus one poll interval, plus slack ({took:.0f}s, limit 30s)")
        check(wait(lambda: status(key) == "In Review", "plan posted", timeout=60), f"{key} reached In Review")
        check([r[:2] for r in runs(ticket_id)] == [["posted", "poller"]], f"one run, started by the poller {runs(ticket_id)}")
    finally:
        check(set_webhook(True) is True, "webhook enabled again")


def db_block_policy():
    """Egress from the listener copies to anywhere but the database server. Cilium applies
    CIDR rules only to traffic leaving the cluster, so in-cluster traffic (DNS) is allowed
    separately."""
    host = settings(["COORD_DB_URL"])["COORD_DB_URL"].split("host=")[1].split()[0]
    ip = socket.gethostbyname(host)
    return {
        "apiVersion": "networking.k8s.io/v1", "kind": "NetworkPolicy",
        "metadata": {"name": "drill-db-down"},
        "spec": {"podSelector": {"matchLabels": {"app": "listener-app"}}, "policyTypes": ["Egress"],
                 "egress": [{"to": [{"namespaceSelector": {}}]},
                            {"to": [{"ipBlock": {"cidr": "0.0.0.0/0", "except": [f"{ip}/32"]}}]}]},
    }, ip


def drill_db_down():
    key, ticket_id = new_story()
    policy, ip = db_block_policy()
    kubectl("apply", "-f", "-", input=json.dumps(policy))
    print(f"      database server {ip} cut off from the listener copies", flush=True)
    try:
        time.sleep(5)
        check(reviewer.do(key, "Start Test Planning"), f"Start Test Planning on {key} with the database unreachable")
        time.sleep(20)
        check(status(key) == "Ready for Test Planning", "no claim possible: the ticket waits instead of running unclaimed")
    finally:
        kubectl("delete", "networkpolicy", "drill-db-down", "--ignore-not-found")
    check(wait(lambda: status(key) == "In Review", "recovered and posted", timeout=120), f"{key} reached In Review")
    check([r[:2] for r in runs(ticket_id)] == [["posted", "poller"]], f"one run, started by the poller {runs(ticket_id)}")


def drill_no_feedback():
    key, ticket_id = new_story()
    check(reviewer.do(key, "Start Test Planning"), f"Start Test Planning on {key}")
    check(wait(lambda: status(key) == "In Review", "plan v1 posted"), "v1 in review")
    check(reviewer.do(key, "Fail Review"), "Fail Review with no comment")
    check(wait(lambda: status(key) == "In Review" and len(runs(ticket_id)) == 2, "back in review"), "back in In Review")
    check(attachments(key) == [f"test-plan-{key}-v1.md"], f"no new version {attachments(key)}")
    check(any("no review comments" in c for c in agent_comments(key)), "the agent asked what to change")
    check(runs(ticket_id)[-1][0] == "asked_for_feedback" and not failed_attempts(ticket_id),
          "recorded as asked_for_feedback, not a failure")


def drill_self_check_cap():
    key, ticket_id = new_story("stories/12-pharmacist-review.md")
    check(reviewer.do(key, "Start Test Planning"), f"Start Test Planning on {key}")
    check(wait(lambda: status(key) == "In Review", "plan posted"), "posted despite the blocker")
    check(runs(ticket_id)[0][0] == "posted_with_blockers", f"outcome posted_with_blockers {runs(ticket_id)}")
    check(fields(key, "critic_blockers_unresolved")["critic_blockers_unresolved"] == "true",
          "critic_blockers_unresolved is true")
    plan = plan_text(key)
    check("## Unresolved critic blockers" in plan and "pharmacist" in plan.lower(), "plan lists the unresolved blocker")
    check(any("3 rounds" in c and "unresolved blocker" in c for c in agent_comments(key)), "announcement says the cap was hit")


def drill_policy_warning():
    key, ticket_id = new_story("stories/13-narcotic-prescription.md")
    add_marker(key, "[drill:policy]")
    check(reviewer.do(key, "Start Test Planning"), f"Start Test Planning on {key}")
    check(wait(lambda: status(key) == "In Review", "plan posted"), "plan posted despite the conflict")
    check(runs(ticket_id)[0][0] == "posted", f"posted without a fix round {runs(ticket_id)}")
    plan = plan_text(key)
    warning = plan.find("## WARNING: possible company policy conflicts")
    check(-1 < warning < plan.find("## 1. Scope"), "warning comes before the plan's first section")
    check(plan.count("RX-4") >= 2, "warning lists the writer's and the critic's conflicts")
    check(any(c.startswith("*WARNING: this plan may be invalid.*") for c in agent_comments(key)),
          "announcement comment leads with the warning")


DRILLS = {
    "duplicate": drill_duplicate, "kill-run": drill_kill_run, "late-finish": drill_late_finish,
    "cutoff": drill_cutoff, "webhooks-off": drill_webhooks_off, "db-down": drill_db_down,
    "no-feedback": drill_no_feedback, "self-check-cap": drill_self_check_cap,
    "policy-warning": drill_policy_warning,
}


def main():
    names = list(DRILLS) if sys.argv[1:] == ["all"] else sys.argv[1:]
    unknown = [n for n in names if n not in DRILLS]
    if not names or unknown:
        sys.exit(f"Usage: drills/run.py all | {' | '.join(DRILLS)}")
    normal = settings(DRILL_ENV)
    print(f"Switching the listener copies to drill settings {DRILL_ENV}", flush=True)
    set_settings(DRILL_ENV)
    results = {}
    try:
        for name in names:
            print(f"\n=== drill-{name} ===", flush=True)
            before = len(failures)
            DRILLS[name]()
            results[name] = len(failures) == before
    finally:
        print(f"\nRestoring the listener settings {normal}", flush=True)
        kubectl("delete", "networkpolicy", "drill-db-down", "--ignore-not-found", check_ok=False)
        set_settings(normal)
    print("\n" + "\n".join(f"{'PASS' if ok else 'FAIL'}  drill-{name}" for name, ok in results.items()))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    main()
