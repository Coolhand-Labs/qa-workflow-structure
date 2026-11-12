"""Failure drills (Build stage 7): each recovery path, scripted and repeatable.

    make drill-<name>     one drill
    make drills           all of them, in order (about 10 minutes)

Run after `make demo`. Needs python3 and the docker CLI on the host.

The drills restart the listener copies with the stub model and short
timings, so they cost nothing and finish in minutes: claims expire after
15 seconds, the poller runs every 5 seconds, and a ticket counts as stuck
after 5 seconds. The normal settings are restored at the end, even if a
drill fails.

To make a run hang or run slow, a drill adds "[drill:slow Ns]" to the
story's description: the stub model then takes N seconds to answer. A run
re-reads the story when it starts, so removing the marker makes the next
run fast again.

Drills:
  duplicate      the same webhook delivered 11 times across both listener
                 copies: one run; then one copy stopped: nothing lost
  kill-run       the listener copy running a plan is killed: the claim
                 expires, the poller records an expired-claim failure and
                 a new run finishes the plan
  late-finish    a run slowed past its claim expiry: a new run takes over
                 and posts; the slow run's output is discarded, with a
                 timeout comment, an ops email and one failed attempt
  cutoff         runs that keep hanging: after more than 3 failed
                 attempts no more runs start, and TechOps is told once
  webhooks-off   Jira's webhook disabled: the poller alone picks the
                 ticket up within the state age plus one poll interval
  db-down        the coordination database stopped: no run starts and the
                 ticket waits; once it's back, the poller recovers it
  no-feedback    Fail Review with no comments: the agent asks what to
                 change, posts no new version
  self-check-cap a story the critic can't pass: the plan posts after 3
                 rounds with an Unresolved critic blockers section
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
from happy_path import check, failures, sql  # noqa: E402
from jira_smoke import Client, env_value  # noqa: E402

DRILL_ENV = {"LLM_MODE": "stub", "CLAIM_EXPIRY_SECONDS": "15", "TIME_BUDGET_SECONDS": "10",
             "POLL_INTERVAL_SECONDS": "5", "STATE_AGE_SECONDS": "5"}
MAIL = f"http://localhost:{env_value('MAIL_UI_PORT', '8225')}"
COPIES = ["qa-demo-cs-listener-app-1", "qa-demo-cs-listener-app-2"]
START, PASS, FAIL = "11", "41", "51"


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


def hostname(container):
    return subprocess.run(["docker", "inspect", "-f", "{{.Config.Hostname}}", container], capture_output=True, text=True).stdout.strip()


def healthy(container):
    out = subprocess.run(["docker", "inspect", "-f", "{{.State.Health.Status}}", container], capture_output=True, text=True)
    return out.stdout.strip() == "healthy"


# -- Jira, database and mail ------------------------------------------------

agent = Client(token=(REPO / ".state" / "agent.token").read_text().strip())
reviewer = Client()


def login():
    reviewer.call("POST", "/rest/auth/1/session",
                  {"username": "reviewer", "password": env_value("JIRA_REVIEWER_PASSWORD", "reviewer-demo")})


def new_story(file="stories/01-cancel-visit.md", slow=None):
    out = subprocess.run(["make", "-s", "story", f"FILE={file}"], cwd=REPO, capture_output=True, text=True)
    key = re.search(r"Created (QA-\d+)", out.stdout).group(1)
    issue = agent.call("GET", f"/rest/api/2/issue/{key}?fields=description")[1]
    if slow:
        set_description(key, issue["fields"]["description"] + f"\n\n[drill:slow {slow}s]")
    print(f"      story {key}" + (f" (slowed to {slow}s per answer)" if slow else ""), flush=True)
    return key, issue["id"]


def set_description(key, text):
    agent.call("PUT", f"/rest/api/2/issue/{key}", {"fields": {"description": text}})


def remove_slow_marker(key):
    text = agent.call("GET", f"/rest/api/2/issue/{key}?fields=description")[1]["fields"]["description"]
    set_description(key, re.sub(r"\s*\[drill:slow \d+s\]", "", text))


def transition(key, transition_id, comment=None):
    body = {"transition": {"id": transition_id}}
    if comment:
        body["update"] = {"comment": [{"add": {"body": comment}}]}
    return reviewer.call("POST", f"/rest/api/2/issue/{key}/transitions", body)[0] == 204


def fields(key, *names):
    issue = agent.call("GET", f"/rest/api/2/issue/{key}?fields=*all")[1]["fields"]
    ids = {f["name"]: f["id"] for f in agent.call("GET", "/rest/api/2/field")[1] if f.get("custom")}
    return {n: issue.get(ids.get(n, n)) for n in names}


def status(key):
    return fields(key, "status")["status"]["name"]


def attachments(key):
    return sorted(a["filename"] for a in fields(key, "attachment")["attachment"])


def comments(key):
    return [c["body"] for c in agent.call("GET", f"/rest/api/2/issue/{key}/comment")[1]["comments"]]


def wait(condition, what, timeout=120, interval=1):
    started = time.time()
    while time.time() - started < timeout:
        try:
            if condition():
                print(f"      {what} after {time.time() - started:.0f}s", flush=True)
                return True
        except Exception:
            pass
        time.sleep(interval)
    print(f"      gave up waiting: {what} ({timeout}s)", flush=True)
    return False


def runs(ticket_id):
    return sql(f"select outcome, trigger, claimed_by from runs where ticket_id = '{ticket_id}' order by claimed_at")


def failed_attempts(ticket_id):
    return [r[0] for r in sql(f"select kind from failed_attempts where ticket_id = '{ticket_id}' order by occurred_at")]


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


# -- Drills ------------------------------------------------------------------

def drill_duplicate():
    result = subprocess.run([sys.executable, str(REPO / "tests" / "smoke" / "redundancy.py")], cwd=REPO)
    check(result.returncode == 0, "redundancy checks (tests/smoke/redundancy.py) passed")


def drill_kill_run():
    began = time.time()
    key, ticket_id = new_story(slow=600)
    check(transition(key, START), f"Start Test Planning on {key}")
    wait(lambda: runs(ticket_id), "a run claimed the ticket")
    holder = runs(ticket_id)[0][2]
    victim = next(c for c in COPIES if hostname(c) == holder)
    try:
        check(subprocess.run(["docker", "kill", victim], capture_output=True).returncode == 0,
              f"killed {victim}, which was running the plan")
        remove_slow_marker(key)
        check(wait(lambda: status(key) == "In Review", "plan posted by a new run", timeout=90), f"{key} reached In Review")
        check([r[0] for r in runs(ticket_id)] == ["expired", "posted"], f"first run expired, second posted {runs(ticket_id)}")
        check(failed_attempts(ticket_id) == ["expired_claim"], f"one expired-claim failure {failed_attempts(ticket_id)}")
        check(attachments(key) == [f"test-plan-{key}-v1.md"], f"exactly one plan {attachments(key)}")
        check(fields(key, "failed_attempt_count")["failed_attempt_count"] == 1, "failed_attempt_count shows 1 in Jira")
        alerts = emails("stuck ticket", began)
        check(any(key in a["text"] and "crashed or hung" in a["text"] for a in alerts), "TechOps alerted about the crash")
    finally:
        subprocess.run(["docker", "start", victim], capture_output=True)
        wait(lambda: healthy(victim), f"{victim} healthy again", timeout=120, interval=2)


def drill_late_finish():
    began = time.time()
    key, ticket_id = new_story(slow=30)    # the claim expires after 15s
    check(transition(key, START), f"Start Test Planning on {key}")
    wait(lambda: runs(ticket_id), "the slow run claimed the ticket")
    remove_slow_marker(key)                 # so the run that takes over is fast
    check(wait(lambda: status(key) == "In Review", "a new run took over and posted", timeout=60), f"{key} reached In Review")
    check(wait(lambda: "late_finish" in [r[0] for r in runs(ticket_id)], "the slow run finished late", timeout=60),
          "the slow run finished after its claim expired")
    check(sorted(r[0] for r in runs(ticket_id)) == ["late_finish", "posted"], f"runs {runs(ticket_id)}")
    check(failed_attempts(ticket_id) == ["late_finish"], f"one failed attempt, a late finish {failed_attempts(ticket_id)}")
    check(attachments(key) == [f"test-plan-{key}-v1.md"], f"the late output was discarded {attachments(key)}")
    check(any("after its claim had expired" in c for c in comments(key)), "timeout comment on the ticket")
    mail = emails(f"Late finish on {key}", began)
    check(bool(mail) and mail[0]["to"] == ["ops@example.com"], "ops emailed about the late finish")


def drill_cutoff():
    began = time.time()
    key, ticket_id = new_story(slow=600)    # every run hangs
    try:
        check(transition(key, START), f"Start Test Planning on {key}")
        check(wait(lambda: sql(f"select 1 from cutoff_alerts where ticket_id = '{ticket_id}'"),
                   "the poller reached the cutoff", timeout=180, interval=2), "cutoff reached")
        time.sleep(20)                      # more than a claim expiry plus a poll: nothing more may start
        check(failed_attempts(ticket_id) == ["expired_claim"] * 4, f"4 failed attempts {failed_attempts(ticket_id)}")
        check(len(runs(ticket_id)) == 5, f"5 runs, then no more {[r[0] for r in runs(ticket_id)]}")
        check(status(key) == "Generating", "the ticket waits in Generating for a person")
        check(fields(key, "failed_attempt_count")["failed_attempt_count"] == 4, "failed_attempt_count shows 4 in Jira")
        alerts = [a for a in emails("stuck ticket", began) if "manual attention" in a["text"] and key in a["text"]]
        check(len(alerts) == 1 and alerts[0]["to"] == ["techops@example.com"], f"TechOps told once ({len(alerts)})")
    finally:
        compose("restart", "listener-app")   # ends the hanging runs
        wait(lambda: all(healthy(c) for c in COPIES), "listener copies restarted", timeout=120, interval=2)


def webhook(active=None):
    admin = Client()
    admin.call("POST", "/rest/auth/1/session",
               {"username": "admin", "password": env_value("JIRA_ADMIN_PASSWORD", "admin-demo")})
    hook = next(w for w in admin.call("GET", "/rest/jira-webhook/1.0/webhooks")[1] if "listener" in w["url"])
    if active is not None:
        body = {k: hook[k] for k in ("name", "url", "events", "configuration")}
        admin.call("PUT", f"/rest/jira-webhook/1.0/webhooks/{hook['id']}", dict(body, active=active))
        hook = admin.call("GET", f"/rest/jira-webhook/1.0/webhooks/{hook['id']}")[1]
    return hook["active"]


def drill_webhooks_off():
    check(webhook(active=False) is False, "Jira's webhook to the listener disabled")
    try:
        key, ticket_id = new_story()
        clicked = time.time()
        check(transition(key, START), f"Start Test Planning on {key}")
        time.sleep(3)
        check(status(key) == "Ready for Test Planning", "no webhook: the ticket is still waiting after 3s")
        check(wait(lambda: status(key) != "Ready for Test Planning", "the poller picked it up", timeout=60),
              "picked up without a webhook")
        took = time.time() - clicked
        check(took <= 5 + 5 + 5, f"within the state age plus one poll interval, plus slack ({took:.0f}s, limit 15s)")
        check(wait(lambda: status(key) == "In Review", "plan posted", timeout=60), f"{key} reached In Review")
        check([r[:2] for r in runs(ticket_id)] == [["posted", "poller"]], f"one run, started by the poller {runs(ticket_id)}")
    finally:
        check(webhook(active=True) is True, "webhook enabled again")


def drill_db_down():
    key, ticket_id = new_story()
    compose("stop", "coord-db")
    try:
        check(transition(key, START), f"Start Test Planning on {key} with the coordination database stopped")
        time.sleep(15)
        check(status(key) == "Ready for Test Planning", "no claim possible: the ticket waits instead of running unclaimed")
    finally:
        compose("start", "coord-db")
    wait(lambda: compose("exec", "-T", "coord-db", "pg_isready", check_ok=False).returncode == 0,
         "database back", timeout=60)
    check(wait(lambda: status(key) == "In Review", "recovered and posted", timeout=90), f"{key} reached In Review")
    check([r[:2] for r in runs(ticket_id)] == [["posted", "poller"]], f"one run, started by the poller {runs(ticket_id)}")


def drill_no_feedback():
    key, ticket_id = new_story()
    check(transition(key, START), f"Start Test Planning on {key}")
    check(wait(lambda: status(key) == "In Review", "plan v1 posted"), "v1 in review")
    check(transition(key, FAIL), "Fail Review with no comment")
    check(wait(lambda: status(key) == "In Review" and len(runs(ticket_id)) == 2, "back in review"), "back in In Review")
    check(attachments(key) == [f"test-plan-{key}-v1.md"], f"no new version {attachments(key)}")
    check(any("no review comments" in c for c in comments(key)), "the agent asked what to change")
    check(runs(ticket_id)[-1][0] == "asked_for_feedback" and not failed_attempts(ticket_id),
          "recorded as asked_for_feedback, not a failure")


def drill_self_check_cap():
    key, ticket_id = new_story("stories/12-pharmacist-review.md")
    check(transition(key, START), f"Start Test Planning on {key}")
    check(wait(lambda: status(key) == "In Review", "plan posted"), "posted despite the blocker")
    check(runs(ticket_id)[0][0] == "posted_with_blockers", f"outcome posted_with_blockers {runs(ticket_id)}")
    check(fields(key, "critic_blockers_unresolved")["critic_blockers_unresolved"] == "true",
          "critic_blockers_unresolved is true")
    url = fields(key, "attachment")["attachment"][0]["content"]
    plan = urllib.request.urlopen(urllib.request.Request(url, headers={"Authorization": f"Bearer {agent.token}"})).read().decode()
    check("## Unresolved critic blockers" in plan and "pharmacist" in plan.lower(), "plan lists the unresolved blocker")
    check(any("3 rounds" in c and "unresolved blocker" in c for c in comments(key)), "announcement says the cap was hit")


def drill_policy_warning():
    key, ticket_id = new_story("stories/13-narcotic-prescription.md")
    issue = agent.call("GET", f"/rest/api/2/issue/{key}?fields=description")[1]
    set_description(key, issue["fields"]["description"] + "\n\n[drill:policy]")
    check(transition(key, START), f"Start Test Planning on {key}")
    check(wait(lambda: status(key) == "In Review", "plan posted"), "plan posted despite the conflict")
    check(runs(ticket_id)[0][0] == "posted", f"posted without a fix round {runs(ticket_id)}")
    url = fields(key, "attachment")["attachment"][0]["content"]
    plan = urllib.request.urlopen(urllib.request.Request(url, headers={"Authorization": f"Bearer {agent.token}"})).read().decode()
    warning = plan.find("## WARNING: possible company policy conflicts")
    check(-1 < warning < plan.find("## 1. Scope"), "warning comes before the plan's first section")
    check(plan.count("RX-4") >= 2, "warning lists the writer's and the critic's conflicts")
    check(any(c.startswith("*WARNING: this plan may be invalid.*") for c in comments(key)),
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
    login()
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
