"""Decide what a webhook means and start work. Shared by the webhook path and the poller.

The webhook body is only a hint that a ticket changed: the ticket is
re-read from Linear before anything happens, so a stale, duplicate or
replayed delivery can't start the wrong work. Starting work always goes
through the atomic claim, so duplicates on any number of listener copies
start at most one run.
"""

import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from app import coord
from app.agent import improvement
from app.agent.feedback import review_rounds
from app.agent.run import mirror_failures, run_agent
from app.linear_client import LinearClient, LinearError
from app.linear_client.client import GENERATING, IN_REVIEW, PASSED, READY, REVISING  # noqa: F401

log = logging.getLogger("listener.dispatch")


@dataclass
class Context:
    settings: object
    llm: object
    executor: ThreadPoolExecutor
    _linear: object = None

    @property
    def linear(self):
        # Created on first use, so a listener started before bootstrap made the team still comes up.
        if self._linear is None:
            s = self.settings
            if not (s.linear_client_id and s.linear_client_secret):
                raise LinearError("LINEAR_AGENT_CLIENT_ID and LINEAR_AGENT_CLIENT_SECRET aren't set (see .env.example)")
            self._linear = LinearClient(s.linear_team_key, s.linear_client_id, s.linear_client_secret,
                                        api_url=s.linear_api_url)
        return self._linear

    def connect(self):
        return coord.connect(self.settings.coord_db_url)


def handle_change(ctx: Context, ticket_ref: str, status_change=None, trigger="webhook") -> str:
    """Returns what happened, for logging and tests.

    status_change (from the webhook body) is only logged. Whether Pass Review
    or Fail Review just happened is read from the ticket's status history, so
    any delivery for the ticket, or the poller, records it, in whatever order
    deliveries arrive. Each review is recorded once (see coord.record_review).
    """
    ticket = ctx.linear.get_ticket(ticket_ref)

    if ticket.status in (PASSED, REVISING):
        latest = ctx.linear.status_history(ticket.key)[-1]
        if latest.from_status == IN_REVIEW and latest.to_status == ticket.status:
            # Pass Review, or Fail Review (which then falls through to start the revise run).
            recorded = record_review(ctx, ticket, "pass" if ticket.status == PASSED else "fail", latest.at)
            if ticket.status == PASSED:
                return recorded
            if recorded == "recorded fail" and ticket.assignee is not None:
                # Jira's workflow unassigns on Fail Review; Linear has no such rule, so the listener
                # does it, once per review (record_review is once per status window).
                ctx.linear.assign(ticket.key, None)
                ticket = ctx.linear.get_ticket(ticket.key)

    if ticket.status in (READY, GENERATING, REVISING):
        return start_run(ctx, ticket, trigger)
    return "nothing to do"


def record_review(ctx: Context, ticket, outcome: str, window_start) -> str:
    with ctx.connect() as conn:
        version = coord.record_review(conn, ticket.id, outcome, window_start)
    if version is None:
        return f"{outcome} already recorded"
    log.info(f"review {outcome}", extra={"fields": {"ticket": ticket.key, "version": version}})
    if version is not None:
        # Reporting to Coolhand reads Linear and calls an outside service, so it
        # runs off the webhook's path.
        ctx.executor.submit(report_review, ctx, ticket, version, outcome)
    return f"recorded {outcome}"


def report_review(ctx: Context, ticket, version: int, outcome: str) -> None:
    """Send the review outcome, and for a fail the round's review comments, to Coolhand."""
    try:
        with ctx.connect() as conn:
            request_id = coord.plan_version_trace(conn, ticket.id, version)
        comments = []
        if outcome == "fail":
            current, _ = review_rounds(ctx.linear.status_history(ticket.key), ctx.linear.comments(ticket.key),
                                       ctx.linear.username())
            comments = current.comments if current else []
        improvement.report_review(request_id, outcome, ticket.key, version, comments)
    except Exception as err:   # the improvement layer must never break the review flow
        log.warning("couldn't report the review to Coolhand", extra={"fields": {"ticket": ticket.key, "error": str(err)}})


def assigned_to_a_person(ctx: Context, ticket) -> bool:
    """A person assigned to a Revising ticket means to work on it, so the agent leaves it alone.

    Fail Review unassigns the ticket (handle_change does it), so anyone
    assigned in Revising took it on after the review. Unassigning it hands
    it back: that change starts the revise run.
    """
    return ticket.status == REVISING and ticket.assignee not in (None, ctx.linear.username())


def start_run(ctx: Context, ticket, trigger) -> str:
    """Claim the ticket and start a generate run (Ready, Generating) or a revise run (Revising)."""
    settings = ctx.settings
    mode = "revise" if ticket.status == REVISING else "generate"
    if assigned_to_a_person(ctx, ticket):
        log.info("assigned to a person; not starting a run", extra={"fields": {
            "ticket": ticket.key, "assignee": ticket.assignee}})
        return "assigned to a person"
    with ctx.connect() as conn:
        entered = ctx.linear.status_entered_at(ticket.key)
        failures = coord.failures_since(conn, ticket.id, entered)
        if failures > settings.failed_attempt_limit:
            log.warning("failed-attempt cutoff reached; not starting a run", extra={"fields": {
                "ticket": ticket.key, "failures": failures}})
            return "cutoff"
        run_id = uuid.uuid4()
        claim = coord.claim(conn, ticket.id, ticket.key, run_id, settings.instance_id, settings.claim_expiry)
        if not claim.won:
            return "already claimed"
        # The ticket was read before the claim. If another run finished and
        # released its claim in between, the ticket may have moved on (for
        # example to In Review), so check again before doing any work.
        fresh = ctx.linear.get_ticket(ticket.key)
        if fresh.status != ticket.status or assigned_to_a_person(ctx, fresh):
            coord.release(conn, ticket.id, run_id)
            log.info("ticket changed before the run started; claim released", extra={"fields": {
                "ticket": ticket.key, "was": ticket.status, "now": fresh.status, "assignee": fresh.assignee}})
            return "ticket changed; not starting"
        ticket = fresh
        coord.start_run(conn, run_id, ticket.id, ticket.key, mode, trigger, entered, settings.instance_id)
        if claim.took_over_expired_run:
            mirror_failures(ctx, conn, ticket)

    log.info("claimed", extra={"fields": {"ticket": ticket.key, "run_id": str(run_id), "trigger": trigger, "mode": mode,
                                         "status": ticket.status, "took_over": str(claim.took_over_expired_run or "")}})
    if ticket.status == READY:
        # The listener makes this move itself (no Linear automation): about 3 seconds.
        ctx.linear.transition(ticket.key, "Begin Generation")
        ticket = ctx.linear.get_ticket(ticket.key)
    ctx.executor.submit(run_agent, ctx, ticket, run_id)
    return f"started {mode} run"
