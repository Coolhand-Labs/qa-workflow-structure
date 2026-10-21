"""Decide what a webhook means and start work. Shared by the webhook path and the poller.

The webhook body is only a hint that a ticket changed: the ticket is
re-read from Jira before anything happens, so a stale, duplicate or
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
from app.jira_client import DataCenterJira

log = logging.getLogger("listener.dispatch")

READY, GENERATING, IN_REVIEW, REVISING, PASSED = (
    "Ready for Test Planning", "Generating", "In Review", "Revising", "Ready for Development")


@dataclass
class Context:
    settings: object
    llm: object
    executor: ThreadPoolExecutor
    _jira: object = None

    @property
    def jira(self):
        # Created on first use: on a first start the listener comes up before
        # bootstrap has created the agent's token.
        if self._jira is None:
            self._jira = DataCenterJira(self.settings.jira_url, self.settings.agent_token)
        return self._jira

    def connect(self):
        return coord.connect(self.settings.coord_db_url)


def handle_change(ctx: Context, ticket_ref: str, status_change, trigger="webhook") -> str:
    """Returns what happened, for logging and tests."""
    ticket = ctx.jira.get_ticket(ticket_ref)

    if status_change == (IN_REVIEW, PASSED) and ticket.status == PASSED:
        return record_review(ctx, ticket, "pass")
    if status_change == (IN_REVIEW, REVISING) and ticket.status == REVISING:
        # Fail Review: record the outcome, then fall through to start the revise run.
        record_review(ctx, ticket, "fail")

    if ticket.status in (READY, GENERATING, REVISING):
        return start_run(ctx, ticket, trigger)
    return "nothing to do"


def record_review(ctx: Context, ticket, outcome: str) -> str:
    with ctx.connect() as conn:
        version = coord.record_review(conn, ticket.id, outcome)
    log.info(f"review {outcome}", extra={"fields": {"ticket": ticket.key, "version": version}})
    if version is not None:
        # Reporting to Coolhand reads Jira and calls an outside service, so it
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
            current, _ = review_rounds(ctx.jira.status_history(ticket.key), ctx.jira.comments(ticket.key),
                                       ctx.jira.username())
            comments = current.comments if current else []
        improvement.report_review(request_id, outcome, ticket.key, version, comments)
    except Exception as err:   # the improvement layer must never break the review flow
        log.warning("couldn't report the review to Coolhand", extra={"fields": {"ticket": ticket.key, "error": str(err)}})


def start_run(ctx: Context, ticket, trigger) -> str:
    """Claim the ticket and start a generate run (Ready, Generating) or a revise run (Revising)."""
    settings = ctx.settings
    mode = "revise" if ticket.status == REVISING else "generate"
    with ctx.connect() as conn:
        entered = ctx.jira.status_entered_at(ticket.key)
        failures = coord.failures_since(conn, ticket.id, entered)
        if failures > settings.failed_attempt_limit:
            log.warning("failed-attempt cutoff reached; not starting a run", extra={"fields": {
                "ticket": ticket.key, "failures": failures}})
            return "cutoff"
        run_id = uuid.uuid4()
        claim = coord.claim(conn, ticket.id, ticket.key, run_id, settings.instance_id, settings.claim_expiry)
        if not claim.won:
            return "already claimed"
        coord.start_run(conn, run_id, ticket.id, ticket.key, mode, trigger, entered, settings.instance_id)
        if claim.took_over_expired_run:
            mirror_failures(ctx, conn, ticket)

    log.info("claimed", extra={"fields": {"ticket": ticket.key, "run_id": str(run_id), "trigger": trigger, "mode": mode,
                                         "status": ticket.status, "took_over": str(claim.took_over_expired_run or "")}})
    if ticket.status == READY:
        # The listener makes this move itself (no Jira Automation): about 3 seconds.
        ctx.jira.transition(ticket.key, "Begin Generation")
        ticket = ctx.jira.get_ticket(ticket.key)
    ctx.executor.submit(run_agent, ctx, ticket, run_id)
    return f"started {mode} run"
