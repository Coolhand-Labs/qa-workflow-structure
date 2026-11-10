"""Success criteria, computed from what actually happened (`make metrics`).

Reads Jira's status history and the coordination database, the two
sources the plan names ("Success criteria"); no separate analytics
system. Run after `make demo` and some use; needs python3 and the docker
CLI on the host.

Must pass (exit status 1 if any fails):
  - every entry into Ready for Test Planning or Revising got a run (unless
    a person took a Revising ticket by assigning it, which keeps the agent off)
  - webhook pickups: p95 under 10 seconds from status change to claim
  - no duplicate work: at most one posted run per ticket per status window
  - runs finish within the time budget: p95 under 10 minutes

Reported, not pass/fail: poller pickups, failed attempts, and plan
quality (first-pass review rate, rounds to pass, plans posted with
unresolved blockers).
"""

import json
import math
import pathlib
import subprocess
import sys
from datetime import datetime, timedelta, timezone

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests" / "smoke"))
from jira_smoke import Client  # noqa: E402

WATCHED = ("Ready for Test Planning", "Revising")
POSTED = ("posted", "posted_with_blockers", "asked_for_feedback")
SLACK = timedelta(seconds=2)


def parse(value):
    if "T" in value and value[-5] in "+-" and value[-3] != ":":   # Jira: 2026-10-21T14:31:09.552+0000
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%f%z")
    return datetime.fromisoformat(value)


def query(sql):
    out = subprocess.run(["docker", "compose", "exec", "-T", "coord-db", "psql", "-U", "coord", "-d", "coord", "-At",
                          "-c", f"SELECT coalesce(json_agg(t), '[]') FROM ({sql}) t"],
                         cwd=REPO, capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def p95(values):
    values = sorted(values)
    return values[max(0, math.ceil(0.95 * len(values)) - 1)] if values else None


def status_entries(agent):
    """From Jira's history, oldest first:
    ticket_id -> [(at, to_status, left_at)], and ticket_id -> [times a person assigned someone]."""
    body = {"jql": "project = QA ORDER BY created ASC", "fields": ["status", "created"],
            "expand": ["changelog"], "maxResults": 1000}
    agent_name = agent.call("GET", "/rest/api/2/myself")[1]["name"]
    entries, assigned_by_people = {}, {}
    for issue in agent.call("POST", "/rest/api/2/search", body)[1]["issues"]:
        histories = issue["changelog"]["histories"]
        changes = [(parse(h["created"]), item["toString"])
                   for h in histories for item in h["items"] if item["field"] == "status"]
        changes.sort()
        entries[issue["id"]] = [(at, to, changes[i + 1][0] if i + 1 < len(changes) else None)
                                for i, (at, to) in enumerate(changes)]
        assigned_by_people[issue["id"]] = [parse(h["created"]) for h in histories for item in h["items"]
                                           if item["field"] == "assignee" and item.get("to")
                                           and h["author"]["name"] != agent_name]
    return entries, assigned_by_people


def main():
    agent = Client(token=(REPO / ".state" / "agent.token").read_text().strip())
    entries, assigned_by_people = status_entries(agent)
    runs = query("SELECT run_id, ticket_id, ticket_key, mode, trigger, status_entered_at, claimed_at, finished_at, "
                 "outcome FROM runs ORDER BY claimed_at")
    for run in runs:
        for name in ("status_entered_at", "claimed_at", "finished_at"):
            run[name] = parse(run[name]) if run[name] else None
    versions = query("SELECT ticket_id, version, review_outcome FROM plan_versions ORDER BY ticket_id, version")
    failures = query("SELECT kind, count(*) AS n FROM failed_attempts GROUP BY kind ORDER BY kind")
    now = datetime.now(timezone.utc)
    results = []

    def must(ok, what, detail):
        results.append(ok)
        print(f"{'PASS' if ok else 'FAIL'}  {what}: {detail}")

    # 1. Every entry into a watched status got a run (one claimed while the ticket was in it).
    total, stranded, waiting, taken = 0, [], 0, 0
    for ticket_id, changes in entries.items():
        for at, to, left in changes:
            if to not in WATCHED:
                continue
            end = (left or now) + SLACK
            if any(r["ticket_id"] == ticket_id and at - SLACK <= r["claimed_at"] <= end for r in runs):
                total += 1
            elif to == "Revising" and any(at <= t <= end for t in assigned_by_people[ticket_id]):
                taken += 1              # a person took it; the agent stays off (see dispatch.assigned_to_a_person)
            elif left is None and now - at < timedelta(minutes=16):
                waiting += 1            # still inside the state age; the poller hasn't had its chance yet
            else:
                total += 1
                stranded.append(next(r["ticket_key"] for r in runs if r["ticket_id"] == ticket_id)
                                if any(r["ticket_id"] == ticket_id for r in runs) else ticket_id)
    must(not stranded, "every entry into Ready for Test Planning or Revising got a run",
         f"{total - len(stranded)} of {total}" + (f"; stranded: {stranded}" if stranded else "")
         + (f" ({waiting} still within the state age)" if waiting else "")
         + (f"; {taken} Revising entries taken by a person instead" if taken else ""))

    # 2. Webhook pickup time: status change to claim.
    # Runs record when their status window started, from the same Jira history, to the millisecond.
    # (Several status changes can share one second.)
    def ms(at):
        return at.replace(microsecond=at.microsecond // 1000 * 1000)
    window_status = {(ticket_id, ms(at)): to for ticket_id, changes in entries.items() for at, to, _ in changes}
    def window(run):
        return window_status.get((run["ticket_id"], ms(run["status_entered_at"])))
    first_in_window = {}
    for run in runs:
        first_in_window.setdefault((run["ticket_id"], run["status_entered_at"]), run)
    pickups = [r for r in first_in_window.values() if window(r) in WATCHED]
    webhook = [(r["claimed_at"] - r["status_entered_at"]).total_seconds() for r in pickups if r["trigger"] == "webhook"]
    must(webhook and p95(webhook) < 10, "webhook pickup p95 under 10s",
         f"p95 {p95(webhook):.1f}s over {len(webhook)} pickups" if webhook else "no webhook pickups yet")

    # 3. No duplicate work: at most one run per ticket and status window that posted or asked for feedback.
    posted = {}
    for run in runs:
        if run["outcome"] in POSTED:
            posted.setdefault((run["ticket_key"], run["status_entered_at"]), []).append(run)
    duplicates = [key for key, rs in posted.items() if len(rs) > 1]
    must(not duplicates, "no duplicate work", f"{len(posted)} status windows with posted work, "
         f"{len(duplicates)} with more than one run" + (f": {duplicates}" if duplicates else ""))

    # 4. Run duration.
    durations = [(r["finished_at"] - r["claimed_at"]).total_seconds() for r in runs
                 if r["finished_at"] and r["outcome"] in POSTED]
    must(durations and p95(durations) < 600, "runs finish within the time budget (p95 under 10 min)",
         f"p95 {p95(durations):.0f}s over {len(durations)} runs" if durations else "no finished runs yet")

    print()
    poller = [(r["claimed_at"] - r["status_entered_at"]).total_seconds() for r in pickups if r["trigger"] == "poller"]
    print(f"      poller pickups (missed webhooks, database outages): {len(poller)}"
          + (f", slowest {max(poller):.0f}s after the status change" if poller else ""))
    print(f"      failed attempts: {', '.join(f'{f['n']} {f['kind']}' for f in failures) or 'none'}")
    by_ticket = {}
    for v in versions:
        by_ticket.setdefault(v["ticket_id"], []).append(v)
    reviewed_v1 = [vs[0] for vs in by_ticket.values() if vs[0]["review_outcome"]]
    passed_first = [v for v in reviewed_v1 if v["review_outcome"] == "pass"]
    passed = [max(v["version"] for v in vs if v["review_outcome"] == "pass")
              for vs in by_ticket.values() if any(v["review_outcome"] == "pass" for v in vs)]
    posted_runs = [r for r in runs if r["outcome"] in ("posted", "posted_with_blockers")]
    print(f"      first-pass review rate: {len(passed_first)} of {len(reviewed_v1)} reviewed version 1 plans passed")
    print(f"      versions to pass: {sum(passed) / len(passed):.1f} on average over {len(passed)} passed tickets"
          if passed else "      versions to pass: no passes yet")
    print(f"      plans posted with unresolved critic blockers: "
          f"{sum(r['outcome'] == 'posted_with_blockers' for r in posted_runs)} of {len(posted_runs)}")
    print(f"\n{'All must-pass criteria met.' if all(results) else 'Some must-pass criteria failed.'}")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
