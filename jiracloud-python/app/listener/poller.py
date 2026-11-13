"""The poller: the safety net behind the webhooks. See "Triggering and recovery" in the plan.

Every listener copy runs it on a schedule, but each poll first takes a
Postgres advisory lock, so only one copy sweeps at a time. A sweep looks
at every ticket in a working status (Ready for Test Planning, Generating,
Revising) and starts work, through the same dispatch and claim as the
webhook path, on any ticket that is:

  - unclaimed for longer than the state age (its webhook was missed, or
    webhooks are off), or
  - held by an expired claim (its run crashed or hung).

A Revising ticket assigned to a person is left out: they are working on it.

Each sweep that finds stuck tickets emails TechOps. A ticket over the
failed-attempt cutoff gets no more runs; it is reported once per status
window as needing manual attention.
"""

import logging
import os
import random
import threading
from datetime import datetime, timezone

import psycopg

from app import coord
from app.agent.run import send_email
from app.listener.dispatch import GENERATING, READY, REVISING, handle_change

log = logging.getLogger("listener.poller")

POLL_LOCK = 7_100_002   # advisory lock key; 7_100_001 is the migration lock
WORKING = (READY, GENERATING, REVISING)
# A Revising ticket assigned to a person is theirs to work on (see dispatch.assigned_to_a_person).
# The project key is QA unless JIRA_PROJECT_KEY says otherwise (a Cloud site may already have a QA project).
PROJECT = os.environ.get("JIRA_PROJECT_KEY", "QA")
JQL = (f"project = {PROJECT} AND "
       "status in ({}) AND NOT (status = \"{}\" AND assignee is not EMPTY AND assignee != currentUser()) "
       "ORDER BY updated ASC").format(", ".join(f'"{s}"' for s in WORKING), REVISING)


def poll_once(ctx) -> dict:
    """One sweep. Returns a summary for logging and tests."""
    settings = ctx.settings
    # The lock is held by this transaction and released when it ends, even if
    # this copy dies mid-sweep.
    with psycopg.connect(coord.conninfo(settings.coord_db_url), connect_timeout=5) as lock_conn:
        if not lock_conn.execute("SELECT pg_try_advisory_xact_lock(%s)", (POLL_LOCK,)).fetchone()[0]:
            return {"swept": False}
        picked_up, cut_off = [], []
        with ctx.connect() as conn:
            for issue in ctx.jira.search(JQL, fields=("status",)):
                ticket_id, key = issue["id"], issue["key"]
                state = coord.claim_state(conn, ticket_id)
                if state == "live":
                    continue   # a run is working on it
                entered = ctx.jira.status_entered_at(key)
                if state == "none" and coord.now() - entered < settings.state_age:
                    continue   # young enough that its webhook may still be handled
                action = handle_change(ctx, ticket_id, None, trigger="poller")
                if action.startswith("started"):
                    reason = ("its claim expired: the run crashed or hung" if state == "expired"
                              else f"no run had started after {age(entered)}: a missed webhook?")
                    picked_up.append(f"{key} ({issue['fields']['status']['name']}): {reason}. Started a new run.")
                elif action == "cutoff" and coord.record_cutoff_alert(conn, ticket_id, key, entered):
                    failures = coord.failures_since(conn, ticket_id, entered)
                    cut_off.append(f"{key} ({issue['fields']['status']['name']}): {failures} failed attempts "
                                   f"in this status. No more runs will start; it needs manual attention.")
    if picked_up or cut_off:
        alert(settings, picked_up, cut_off)
    summary = {"swept": True, "picked_up": len(picked_up), "cut_off": len(cut_off)}
    log.info("poll", extra={"fields": summary})
    return summary


def age(entered: datetime) -> str:
    seconds = int((datetime.now(timezone.utc) - entered).total_seconds())
    return f"{seconds // 60} min" if seconds >= 120 else f"{seconds} s"


def alert(settings, picked_up, cut_off) -> None:
    count = len(picked_up) + len(cut_off)
    lines = [f"The test planning poller found {count} stuck ticket(s).", ""]
    if picked_up:
        lines += ["Picked up again:"] + [f"- {line}" for line in picked_up] + [""]
    if cut_off:
        lines += ["Needs manual attention:"] + [f"- {line}" for line in cut_off] + [""]
    send_email(settings, settings.techops_email, f"Test planning: {count} stuck ticket(s)", "\n".join(lines))
    log.warning("stuck tickets", extra={"fields": {"picked_up": picked_up, "cut_off": cut_off}})


def start(ctx) -> threading.Thread:
    """Run the poller in the background for the life of the process."""
    def loop():
        # Copies started together would poll in lockstep; a random first
        # delay spreads them out (the lock keeps it safe either way).
        stop.wait(random.uniform(0.2, 1.0) * ctx.settings.poll_interval_s)
        while not stop.is_set():
            try:
                poll_once(ctx)
            except Exception as err:   # Jira or the database down: try again next interval
                log.warning("poll failed", extra={"fields": {"error": f"{err.__class__.__name__}: {err}"}})
            stop.wait(ctx.settings.poll_interval_s)

    stop = threading.Event()
    thread = threading.Thread(target=loop, name="poller", daemon=True)
    thread.stop = stop
    thread.start()
    return thread
