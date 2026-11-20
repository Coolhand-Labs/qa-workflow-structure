"""One stateless agent run: claim already won, produce and post a plan, release.

Called by the listener (webhook path) and, from stage 7, by the poller.
Nothing stays resident when it ends. See "Triggering and recovery" in the plan.

Two modes, chosen by the ticket's status:
  generate  (Generating)  write a plan from the story; Submit for Review
  revise    (Revising)    revise the latest plan from the review comments;
                          Resubmit for Review
"""

import logging
import smtplib
import traceback
import uuid
from datetime import datetime, timezone
from email.message import EmailMessage

from app import coord
from app.agent.feedback import review_rounds
from app.agent.generate import Revision, comment_ids, generate_plan
from app.agent.plan import assemble, parse_plan

log = logging.getLogger("agent.run")

GENERATING, REVISING = "Generating", "Revising"
NEXT_TRANSITION = {GENERATING: "Submit for Review", REVISING: "Resubmit for Review"}

MISSING_CRITERIA_COMMENT = (
    "This story has no acceptance criteria, so the test plan was written from the story text and the "
    "compliance rules alone. Adding acceptance criteria would make the next plan more specific. "
    "(Posted by the test plan agent; this is not review feedback.)"
)

NO_FEEDBACK_COMMENT = (
    "Plan version {version} failed review, but there are no review comments from that review, so I can't "
    "tell what to change. Please add a comment saying what the plan needs, then use Fail Review again. "
    "Plan version {version} is unchanged. (Posted by the test plan agent.)"
)


def run_agent(ctx, ticket, run_id: uuid.UUID) -> str:
    """Run the agent for a ticket in Generating or Revising. Returns the run outcome."""
    linear, conn = ctx.linear, ctx.connect()
    started = datetime.now(timezone.utc)
    try:
        linear.set_fields(ticket.key, {"agent_run_id": str(run_id), "agent_started_at": started})
        take_assignment(linear, ticket)

        revision = None
        if ticket.status == REVISING:
            latest = coord.latest_plan_version(conn, ticket.id)
            # A ticket moved to Revising by hand before it ever had a plan gets
            # a first plan, written as a generate run would.
            if latest is not None:
                version, attachment_id = latest
                current, earlier = review_rounds(linear.status_history(ticket.key), linear.comments(ticket.key),
                                                 linear.username())
                if current is None or not current.comments:
                    return ask_for_feedback(ctx, conn, ticket, run_id, version)
                revision = Revision(parse_plan(linear.attachment(attachment_id)), version, current.comments, earlier)

        result = generate_plan(ticket, ctx.llm, ctx.settings.max_iterations, ctx.settings.time_budget_s,
                               revision=revision)

        # Late-finisher check: only the run that still holds the claim may write.
        if not coord.holds_claim(conn, ticket.id, run_id):
            return late_finish(ctx, conn, ticket, run_id)

        version = coord.next_plan_version(conn, ticket.id)
        generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        markdown = assemble(ticket.key, ticket.summary, version, generated_at,
                            result.sections, result.blockers, result.minors, result.policy_conflicts)
        filename = f"test-plan-{ticket.key}-v{version}.md"
        attachment_id = linear.attach(ticket.key, filename, markdown.encode())
        coord.record_plan_version(conn, ticket.id, ticket.key, version, run_id, attachment_id, result.request_id)

        linear.add_comment(ticket.key, announcement(version, filename, linear.attachment_link(attachment_id),
                                                    result, revision))
        if result.missing_criteria and version == 1:
            linear.add_comment(ticket.key, MISSING_CRITERIA_COMMENT)

        linear.set_fields(ticket.key, {
            "test_plan_version": version,
            "critic_blockers_unresolved": "true" if result.blockers else "false",
            "agent_finished_at": datetime.now(timezone.utc),
        })
        hand_back(linear, ticket.key)
        linear.transition(ticket.key, NEXT_TRANSITION[ticket.status])
        outcome = "posted_with_blockers" if result.blockers else "posted"
        coord.release(conn, ticket.id, run_id)
        coord.finish_run(conn, run_id, outcome)
        log.info("run finished", extra={"fields": {"ticket": ticket.key, "run_id": str(run_id), "outcome": outcome,
                                                  "mode": "revise" if revision else "generate", "version": version,
                                                  "iterations": result.iterations,
                                                  "policy_conflicts": len(result.policy_conflicts),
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


def take_assignment(linear, ticket) -> None:
    """Assign the agent to the ticket while it works, but only if nobody is assigned.

    A person assigned to the ticket stays assigned. A ticket already
    assigned to the agent (left by a run that crashed) stays as it is.
    Assignment is for people to see who is working; the claim in Postgres
    decides who may write, so this never stops a run.
    """
    if ticket.assignee is not None:
        return
    try:
        linear.assign(ticket.key, linear.username())
    except Exception as err:
        log.warning("couldn't assign the agent", extra={"fields": {"ticket": ticket.key, "error": str(err)}})


def hand_back(linear, key) -> None:
    """Unassign the ticket before it goes to In Review, if the agent is still the assignee.

    Read fresh: if a person assigned themselves during the run, they keep it.
    """
    try:
        if linear.get_ticket(key).assignee == linear.username():
            linear.assign(key, None)
    except Exception as err:
        log.warning("couldn't unassign the agent", extra={"fields": {"ticket": key, "error": str(err)}})


def announcement(version, filename, link, result, revision) -> str:
    """The comment that announces a plan version, in Markdown (Linear's comment format).

    The same content as jira-python's wiki-markup announcement (the parity
    test compares them), with the attachment as a Markdown link.
    """
    attached = f"Test plan version {version} is attached: [{filename}]({link})."
    text = attached
    if revision is not None:
        text = f"{attached} It revises version {revision.version}."
        answers = {r["comment"]: r["response"] for r in result.responses}
        lines = []
        for cid, comment in zip(comment_ids(revision.comments), revision.comments):
            excerpt = " ".join(comment.body.split())
            excerpt = excerpt if len(excerpt) <= 120 else excerpt[:117] + "..."
            lines.append(f"- **{comment.author_name or comment.author}:** \"{excerpt}\"\n"
                         f"  - {answers.get(cid, 'No response was given for this comment.')}")
        text += "\n\nReview comments and how this version handles them:\n" + "\n".join(lines)
    if result.policy_conflicts:
        warning = ("**WARNING: this plan may be invalid.** It may conflict with DemoCare company policy:\n"
                   + "\n".join(f"- {c}" for c in result.policy_conflicts)
                   + "\nThe same list is at the top of the plan.")
        text = f"{warning}\n\n{text}"
    if result.blockers:
        text += (f"\n\nThe self-check stopped after {result.iterations} rounds with "
                 f"{len(result.blockers)} unresolved blocker(s), listed at the top of the plan.")
    return text


def ask_for_feedback(ctx, conn, ticket, run_id, version) -> str:
    """Fail Review with no comments: don't guess. Ask, keep the version, send it back to review.

    Not a failed attempt: the run finished and did what the plan says.
    """
    if not coord.holds_claim(conn, ticket.id, run_id):
        return late_finish(ctx, conn, ticket, run_id)
    ctx.linear.add_comment(ticket.key, NO_FEEDBACK_COMMENT.format(version=version))
    ctx.linear.set_fields(ticket.key, {"agent_finished_at": datetime.now(timezone.utc)})
    hand_back(ctx.linear, ticket.key)
    ctx.linear.transition(ticket.key, NEXT_TRANSITION[REVISING])
    coord.release(conn, ticket.id, run_id)
    coord.finish_run(conn, run_id, "asked_for_feedback")
    log.info("run finished", extra={"fields": {"ticket": ticket.key, "run_id": str(run_id),
                                              "outcome": "asked_for_feedback", "version": version}})
    return "asked_for_feedback"


def late_finish(ctx, conn, ticket, run_id) -> str:
    when = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    log.warning("late finish: claim lost, output discarded", extra={"fields": {"ticket": ticket.key, "run_id": str(run_id)}})
    coord.record_failure(conn, ticket.id, ticket.key, run_id, "late_finish")
    coord.finish_run(conn, run_id, "late_finish")
    mirror_failures(ctx, conn, ticket)
    ctx.linear.add_comment(ticket.key, f"An agent run ({run_id}) finished at {when} after its claim had expired, so its "
                                     "plan was discarded. Another run has taken over. (Posted by the test plan agent.)")
    send_email(ctx.settings, ctx.settings.ops_email, f"Late finish on {ticket.key}",
                   f"Agent run {run_id} on {ticket.key} finished at {when} after its claim expired. Its output was discarded.")
    return "late_finish"


def mirror_failures(ctx, conn, ticket) -> None:
    """Copy the failed-attempt count for the ticket's current status window to Linear, for people to see."""
    try:
        count = coord.failures_since(conn, ticket.id, ctx.linear.status_entered_at(ticket.key))
        ctx.linear.set_fields(ticket.key, {"failed_attempt_count": count})
    except Exception as err:   # visibility only; never let it stop a run
        log.warning("couldn't update failed_attempt_count", extra={"fields": {"ticket": ticket.key, "error": str(err)}})


def send_email(settings, to, subject, body) -> None:
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = "qa-agent@example.com", to, subject
    message.set_content(body)
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
            smtp.send_message(message)
    except OSError as err:
        log.error("couldn't send email", extra={"fields": {"subject": subject, "error": str(err)}})
