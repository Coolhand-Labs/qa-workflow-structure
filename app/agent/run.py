"""One stateless agent run: claim already won, produce and post a plan, release.

Called by the listener (webhook path) and, from stage 7, by the poller.
Nothing stays resident when it ends. See "Triggering and recovery" in the plan.
"""

import logging
import smtplib
import traceback
import uuid
from datetime import datetime, timezone
from email.message import EmailMessage

from app import coord
from app.agent.generate import generate_plan
from app.agent.plan import assemble

log = logging.getLogger("agent.run")

MISSING_CRITERIA_COMMENT = (
    "This story has no acceptance criteria, so the test plan was written from the story text and the "
    "compliance rules alone. Adding acceptance criteria would make the next plan more specific. "
    "(Posted by the test plan agent; this is not review feedback.)"
)


def run_generate(ctx, ticket, run_id: uuid.UUID) -> str:
    """Generate and post plan version N for a ticket in Generating. Returns the run outcome."""
    jira, conn = ctx.jira, ctx.connect()
    started = datetime.now(timezone.utc)
    try:
        jira.set_fields(ticket.key, {"agent_run_id": str(run_id), "agent_started_at": started})
        result = generate_plan(ticket, ctx.llm, ctx.settings.max_iterations, ctx.settings.time_budget_s)

        # Late-finisher check: only the run that still holds the claim may write.
        if not coord.holds_claim(conn, ticket.id, run_id):
            return late_finish(ctx, conn, ticket, run_id)

        version = coord.next_plan_version(conn, ticket.id)
        generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        markdown = assemble(ticket.key, ticket.summary, version, generated_at,
                            result.sections, result.blockers, result.minors)
        filename = f"test-plan-{ticket.key}-v{version}.md"
        attachment_id = jira.attach(ticket.key, filename, markdown.encode())
        coord.record_plan_version(conn, ticket.id, ticket.key, version, run_id, attachment_id)

        announcement = f"Test plan version {version} is attached: [^{filename}]."
        if result.blockers:
            announcement += (f" The self-check stopped after {result.iterations} rounds with "
                             f"{len(result.blockers)} unresolved blocker(s), listed at the top of the plan.")
        jira.add_comment(ticket.key, announcement)
        if result.missing_criteria and version == 1:
            jira.add_comment(ticket.key, MISSING_CRITERIA_COMMENT)

        jira.set_fields(ticket.key, {
            "test_plan_version": version,
            "critic_blockers_unresolved": "true" if result.blockers else "false",
            "agent_finished_at": datetime.now(timezone.utc),
        })
        jira.transition(ticket.key, "Submit for Review")
        outcome = "posted_with_blockers" if result.blockers else "posted"
        coord.release(conn, ticket.id, run_id)
        coord.finish_run(conn, run_id, outcome)
        log.info("run finished", extra={"fields": {"ticket": ticket.key, "run_id": str(run_id), "outcome": outcome,
                                                  "version": version, "iterations": result.iterations,
                                                  "seconds": round((datetime.now(timezone.utc) - started).total_seconds())}})
        return outcome
    except Exception:
        # A crash leaves the claim in place on purpose: when it expires, the
        # next pickup records an expired-claim failure, which counts toward
        # the failed-attempt cutoff.
        log.error("run crashed", extra={"fields": {"ticket": ticket.key, "run_id": str(run_id),
                                                  "error": traceback.format_exc(limit=5)}})
        coord.finish_run(conn, run_id, "error")
        return "error"
    finally:
        conn.close()


def late_finish(ctx, conn, ticket, run_id) -> str:
    when = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    log.warning("late finish: claim lost, output discarded", extra={"fields": {"ticket": ticket.key, "run_id": str(run_id)}})
    coord.record_failure(conn, ticket.id, ticket.key, run_id, "late_finish")
    coord.finish_run(conn, run_id, "late_finish")
    ctx.jira.add_comment(ticket.key, f"An agent run ({run_id}) finished at {when} after its claim had expired, so its "
                                     "plan was discarded. Another run has taken over. (Posted by the test plan agent.)")
    send_ops_email(ctx.settings, f"Late finish on {ticket.key}",
                   f"Agent run {run_id} on {ticket.key} finished at {when} after its claim expired. Its output was discarded.")
    return "late_finish"


def send_ops_email(settings, subject, body) -> None:
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = "qa-agent@example.com", settings.ops_email, subject
    message.set_content(body)
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
            smtp.send_message(message)
    except OSError as err:
        log.error("couldn't send ops email", extra={"fields": {"subject": subject, "error": str(err)}})
