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
from app.agent.run import run_generate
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
        with ctx.connect() as conn:
            version = coord.record_review(conn, ticket.id, "pass")
        log.info("review passed", extra={"fields": {"ticket": ticket.key, "version": version}})
        return "recorded pass"

    if ticket.status in (READY, GENERATING):
        return start_generate(ctx, ticket, trigger)
    if ticket.status == REVISING:
        return "revising: handled in stage 5"   # Build stage 5: revise runs
    return "nothing to do"


def start_generate(ctx: Context, ticket, trigger) -> str:
    settings = ctx.settings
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
        coord.start_run(conn, run_id, ticket.id, ticket.key, "generate", trigger, entered, settings.instance_id)

    log.info("claimed", extra={"fields": {"ticket": ticket.key, "run_id": str(run_id), "trigger": trigger,
                                         "status": ticket.status, "took_over": str(claim.took_over_expired_run or "")}})
    if ticket.status == READY:
        # The listener makes this move itself (no Jira Automation): about 3 seconds.
        ctx.jira.transition(ticket.key, "Begin Generation")
        ticket = ctx.jira.get_ticket(ticket.key)
    ctx.executor.submit(run_generate, ctx, ticket, run_id)
    return "started generate run"
