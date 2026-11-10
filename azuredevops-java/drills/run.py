"""Failure drills: each recovery path, scripted and repeatable (the same drills as jira-python/drills).

    make drill-<name>     one drill
    make drills           all of them, in order

Run after `make demo`. Needs python3 and the docker CLI on the host.

The drills restart the listener copies with the stub model and short timings, so they cost nothing and finish
in minutes: claims expire after 15 seconds, the poller runs every 5 seconds, and a ticket counts as stuck after
5 seconds. The normal settings are restored at the end, even if a drill fails.

To make a run hang or run slow, a drill adds "[drill:slow Ns]" to the story's description: the stub model then
takes N seconds to answer. A run re-reads the story when it starts, so removing the marker makes the next run
fast again.

Drills:
  duplicate      the same webhook delivered 11 times across both listener copies: one run; then one copy
                 stopped: nothing lost
  kill-run       the listener copy running a plan is killed: the claim expires, the poller records an
                 expired-claim failure and a new run finishes the plan
  late-finish    a run slowed past its claim expiry: a new run takes over and posts; the slow run's output is
                 discarded, with a timeout comment, an ops email and one failed attempt
  cutoff         runs that keep hanging: after more than 3 failed attempts no more runs start, and TechOps is
                 told once
  webhooks-off   the service hooks paused: the poller alone picks the ticket up within the state age plus one
                 poll interval
  db-down        the coordination database stopped: no run starts and the ticket waits; once it's back, the
                 poller recovers it
  no-feedback    Fail Review with no comments: the agent asks what to change, posts no new version
  self-check-cap a story the critic can't pass: the plan posts after 3 rounds with an Unresolved critic
                 blockers section
  policy-warning a story that conflicts with company policy: posted with the warning first
"""

import calendar
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.request

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests" / "smoke"))
from common import (COPIES, ado, agent_comments, attachment_text, attachments, check, env_value,  # noqa: E402
                    failed_attempts, failures, field, healthy, hostname, load_state, new_story, runs, set_fields,
                    set_state, sql, status, wait)

DRILL_ENV = {"LLM_MODE": "stub", "CLAIM_EXPIRY_SECONDS": "15", "TIME_BUDGET_SECONDS": "10",
             "POLL_INTERVAL_SECONDS": "5", "STATE_AGE_SECONDS": "5"}
MAIL = f"http://localhost:{env_value('MAIL_UI_PORT', '8125')}"


# -- Stack control ---------------------------------------------------------

def compose(*args, env=None, check_ok=True):
    result = subprocess.run(["docker", "compose", *args], cwd=REPO, capture_output=True, text=True, env=env)
    if check_ok and result.returncode != 0:
        raise SystemExit(f"docker compose {' '.join(args)} failed:\n{result.stderr}")
    return result


def listeners(drill_settings: bool):
    env = dict(os.environ)
    for name in DRILL_ENV:
        env.pop(name, None)
    if drill_settings:
        env.update(DRILL_ENV)
    compose("up", "-d", "--wait", "listener-app", env=env)
    mode = compose("exec", "-T", "listener-app", "printenv", "LLM_MODE", "CLAIM_EXPIRY_SECONDS").stdout.split()
    print(f"      listener copies: LLM_MODE={mode[0]}, claim expiry {mode[1]}s", flush=True)


# -- Stories, mail ---------------------------------------------------------

def story(file="stories/01-cancel-visit.md", slow=None, marker=None):
    key = new_story(file)
    if slow or marker:
        description = ado.work_item(key, ["System.Description"])["fields"]["System.Description"]
        set_fields(key, {"System.Description": description + f"<div><br></div><div>{marker or f'[drill:slow {slow}s]'}</div>"})
    print(f"      story {key}" + (f" (slowed to {slow}s per answer)" if slow else ""), flush=True)
    return key


def remove_slow_marker(key):
    description = ado.work_item(key, ["System.Description"])["fields"]["System.Description"]
    # Azure DevOps rewrites the HTML it stores (e.g. "<div>[drill:slow 30s] </div>"), so match loosely.
    set_fields(key, {"System.Description": re.sub(r"<div>\s*\[drill:slow \d+s\]\s*</div>", "", description)})


def emails(subject_part, since):
    with urllib.request.urlopen(f"{MAIL}/api/v1/messages?limit=200") as resp:
        messages = json.load(resp)["messages"]
    found = []
    for m in messages:
        created = calendar.timegm(time.strptime(m["Created"][:19], "%Y-%m-%dT%H:%M:%S"))   # Mailpit times are UTC
        if subject_part in m["Subject"] and created >= since - 5:
            with urllib.request.urlopen(f"{MAIL}/api/v1/message/{m['ID']}") as resp:
                found.append({"subject": m["Subject"], "to": [t["Address"] for t in m["To"]],
                              "text": json.load(resp)["Text"]})
    return found


def hooks(enabled):
    """Pause or resume the demo's service hooks, as `make down` and `make demo` do."""
    for sub_id in load_state()["subscriptions"].values():
        sub = ado.get(f"/_apis/hooks/subscriptions/{sub_id}")
        sub["status"] = "enabled" if enabled else "disabledByUser"
        ado.put(f"/_apis/hooks/subscriptions/{sub_id}", sub)
    return all(ado.get(f"/_apis/hooks/subscriptions/{s}")["status"] == ("enabled" if enabled else "disabledByUser")
               for s in load_state()["subscriptions"].values())


# -- Drills ------------------------------------------------------------------

def drill_duplicate():
    result = subprocess.run([sys.executable, str(REPO / "tests" / "smoke" / "redundancy.py")], cwd=REPO)
    check(result.returncode == 0, "redundancy checks (tests/smoke/redundancy.py) passed")


def drill_kill_run():
    began = time.time()
    key = story(slow=600)
    check(set_state(key, "Ready for Test Planning"), f"Start Test Planning on {key}")
    wait(lambda: runs(key), "a run claimed the ticket", timeout=60)
    holder = runs(key)[0][2]
    victim = next(c for c in COPIES if hostname(c) == holder)
    try:
        check(subprocess.run(["docker", "kill", victim], capture_output=True).returncode == 0,
              f"killed {victim}, which was running the plan")
        remove_slow_marker(key)
        check(wait(lambda: status(key) == "In Review", "plan posted by a new run", timeout=90), f"{key} reached In Review")
        check([r[0] for r in runs(key)] == ["expired", "posted"], f"first run expired, second posted {runs(key)}")
        check(failed_attempts(key) == ["expired_claim"], f"one expired-claim failure {failed_attempts(key)}")
        check(attachments(key) == [f"test-plan-{key}-v1.md"], f"exactly one plan {attachments(key)}")
        check(field(key, "Custom.FailedAttemptCount") == 1, "Failed Attempt Count shows 1 in Azure DevOps")
        alerts = emails("stuck ticket", began)
        check(any(key in a["text"] and "crashed or hung" in a["text"] for a in alerts), "TechOps alerted about the crash")
    finally:
        subprocess.run(["docker", "start", victim], capture_output=True)
        wait(lambda: healthy(victim), f"{victim} healthy again", timeout=120, interval=2)


def drill_late_finish():
    began = time.time()
    key = story(slow=30)    # the claim expires after 15s
    check(set_state(key, "Ready for Test Planning"), f"Start Test Planning on {key}")
    wait(lambda: runs(key), "the slow run claimed the ticket", timeout=60)
    remove_slow_marker(key)                 # so the run that takes over is fast
    check(wait(lambda: status(key) == "In Review", "a new run took over and posted", timeout=60), f"{key} reached In Review")
    check(wait(lambda: "late_finish" in [r[0] for r in runs(key)], "the slow run finished late", timeout=60),
          "the slow run finished after its claim expired")
    check(sorted(r[0] for r in runs(key)) == ["late_finish", "posted"], f"runs {runs(key)}")
    check(failed_attempts(key) == ["late_finish"], f"one failed attempt, a late finish {failed_attempts(key)}")
    check(attachments(key) == [f"test-plan-{key}-v1.md"], f"the late output was discarded {attachments(key)}")
    check(any("after its claim had expired" in c for c in agent_comments(key)), "timeout comment on the story")
    mail = emails(f"Late finish on {key}", began)
    check(bool(mail) and mail[0]["to"] == ["ops@example.com"], "ops emailed about the late finish")


def drill_cutoff():
    began = time.time()
    key = story(slow=600)    # every run hangs
    try:
        check(set_state(key, "Ready for Test Planning"), f"Start Test Planning on {key}")
        check(wait(lambda: sql(f"select 1 from cutoff_alerts where ticket_id = '{key}'"),
                   "the poller reached the cutoff", timeout=240, interval=2), "cutoff reached")
        time.sleep(20)                      # more than a claim expiry plus a poll: nothing more may start
        check(failed_attempts(key) == ["expired_claim"] * 4, f"4 failed attempts {failed_attempts(key)}")
        check(len(runs(key)) == 5, f"5 runs, then no more {[r[0] for r in runs(key)]}")
        check(status(key) == "Generating", "the story waits in Generating for a person")
        check(field(key, "Custom.FailedAttemptCount") == 4, "Failed Attempt Count shows 4 in Azure DevOps")
        alerts = [a for a in emails("stuck ticket", began) if "manual attention" in a["text"] and key in a["text"]]
        check(len(alerts) == 1 and alerts[0]["to"] == ["techops@example.com"], f"TechOps told once ({len(alerts)})")
    finally:
        compose("restart", "listener-app")   # ends the hanging runs
        wait(lambda: all(healthy(c) for c in COPIES), "listener copies restarted", timeout=120, interval=2)
        set_state(key, "Closed")             # out of the workflow, so later polls leave it alone


def drill_webhooks_off():
    check(hooks(enabled=False), "the service hooks paused")
    try:
        key = story()
        changed = time.time()
        check(set_state(key, "Ready for Test Planning"), f"Start Test Planning on {key}")
        time.sleep(3)
        check(status(key) == "Ready for Test Planning", "no webhook: the story is still waiting after 3s")
        check(wait(lambda: status(key) != "Ready for Test Planning", "the poller picked it up", timeout=60),
              "picked up without a webhook")
        took = time.time() - changed
        check(took <= 5 + 5 + 10, f"within the state age plus one poll interval, plus slack ({took:.0f}s, limit 20s)")
        check(wait(lambda: status(key) == "In Review", "plan posted", timeout=60), f"{key} reached In Review")
        check([r[:2] for r in runs(key)] == [["posted", "poller"]], f"one run, started by the poller {runs(key)}")
    finally:
        check(hooks(enabled=True), "service hooks enabled again")


def drill_db_down():
    key = story()
    compose("stop", "coord-db")
    try:
        check(set_state(key, "Ready for Test Planning"), f"Start Test Planning on {key} with the coordination database stopped")
        time.sleep(15)
        check(status(key) == "Ready for Test Planning", "no claim possible: the story waits instead of running unclaimed")
    finally:
        compose("start", "coord-db")
    wait(lambda: compose("exec", "-T", "coord-db", "pg_isready", check_ok=False).returncode == 0,
         "database back", timeout=60)
    check(wait(lambda: status(key) == "In Review", "recovered and posted", timeout=90), f"{key} reached In Review")
    check([r[:2] for r in runs(key)] == [["posted", "poller"]], f"one run, started by the poller {runs(key)}")


def drill_no_feedback():
    key = story()
    check(set_state(key, "Ready for Test Planning"), f"Start Test Planning on {key}")
    check(wait(lambda: status(key) == "In Review", "plan v1 posted"), "v1 in review")
    check(set_state(key, "Revising"), "Fail Review with no comment")
    check(wait(lambda: status(key) == "In Review" and len(runs(key)) == 2, "back in review"), "back in In Review")
    check(attachments(key) == [f"test-plan-{key}-v1.md"], f"no new version {attachments(key)}")
    check(any("no review comments" in c for c in agent_comments(key)), "the agent asked what to change")
    check(runs(key)[-1][0] == "asked_for_feedback" and not failed_attempts(key),
          "recorded as asked_for_feedback, not a failure")


def drill_self_check_cap():
    key = story("stories/12-pharmacist-review.md")
    check(set_state(key, "Ready for Test Planning"), f"Start Test Planning on {key}")
    check(wait(lambda: status(key) == "In Review", "plan posted"), "posted despite the blocker")
    check(runs(key)[0][0] == "posted_with_blockers", f"outcome posted_with_blockers {runs(key)}")
    check(field(key, "Custom.CriticBlockersUnresolved") == "true", "Critic Blockers Unresolved is true")
    plan = attachment_text(key, f"test-plan-{key}-v1.md")
    check("## Unresolved critic blockers" in plan and "pharmacist" in plan.lower(), "plan lists the unresolved blocker")
    check(any("3 rounds" in c and "unresolved blocker" in c for c in agent_comments(key)), "announcement says the cap was hit")


def drill_policy_warning():
    key = story("stories/13-narcotic-prescription.md", marker="[drill:policy]")
    check(set_state(key, "Ready for Test Planning"), f"Start Test Planning on {key}")
    check(wait(lambda: status(key) == "In Review", "plan posted"), "plan posted despite the conflict")
    check(runs(key)[0][0] == "posted", f"posted without a fix round {runs(key)}")
    plan = attachment_text(key, f"test-plan-{key}-v1.md")
    warning = plan.find("## WARNING: possible company policy conflicts")
    check(-1 < warning < plan.find("## 1. Scope"), "warning comes before the plan's first section")
    check(plan.count("RX-4") >= 2, "warning lists the writer's and the critic's conflicts")
    check(any("**WARNING: this plan may be invalid.**" in c.split("\n\n", 2)[1] for c in agent_comments(key)
              if c.count("\n\n") >= 1), "announcement comment leads with the warning")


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
    listeners(drill_settings=True)
    results = {}
    try:
        for name in names:
            print(f"\n=== drill-{name} ===", flush=True)
            before = len(failures)
            DRILLS[name]()
            results[name] = len(failures) == before
    finally:
        print("\nRestoring the normal listener settings.", flush=True)
        listeners(drill_settings=False)
    print("\n" + "\n".join(f"{'PASS' if ok else 'FAIL'}  drill-{name}" for name, ok in results.items()))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
