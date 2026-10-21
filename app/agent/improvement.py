"""The improvement layer: what the agent tells Coolhand Labs. See "Improvement layer" in the plan.

Coolhand records every Claude API call by itself once it is loaded at
startup (app/listener/main.py). This module adds what it can't see on its
own:

  - which part of the agent made each call (a workload for the agent and a
    template per call type: generate, revise, fix, critic), and
  - how the human review of each plan version went: Pass Review is a
    "like", Fail Review a "dislike" with the review comments as the
    explanation. The feedback is matched to the Claude call that produced
    the plan through its Anthropic request ID, stored in plan_versions.

From traces, feedback and outcomes Coolhand finds recurring problems and
proposes changes to generator/ as pull requests. Without a
COOLHAND_API_KEY everything here does nothing.
"""

import contextlib
import logging
import os

log = logging.getLogger("agent.improvement")

REPORTER = "qa-test-planning-demo"
WORKLOAD = {
    "key": "qa-test-plan-agent",
    "name": "QA test plan agent",
    "description": "Writes and revises test plans for Jira user stories about DemoCare, a fictional telemedicine product.",
}


def _coolhand():
    if not os.environ.get("COOLHAND_API_KEY"):
        return None
    try:
        import coolhand
    except ImportError:
        return None
    return coolhand


def call_context(purpose: str):
    """Label the Claude call made inside this block with the agent's workload and the call type."""
    coolhand = _coolhand()
    if coolhand is None:
        return contextlib.nullcontext()
    return coolhand.with_context(reporter=REPORTER, workload=WORKLOAD,
                                 template={"key": f"{WORKLOAD['key']}/{purpose}", "name": purpose})


def report_review(request_id: str | None, outcome: str, ticket_key: str, version: int, comments=()) -> bool:
    """Send a review outcome to Coolhand as feedback on the call that wrote the plan. Never raises."""
    coolhand = _coolhand()
    if coolhand is None:
        return False
    if not request_id:
        log.warning("no Claude request ID for this plan version; review not reported",
                    extra={"fields": {"ticket": ticket_key, "version": version}})
        return False
    if outcome == "pass":
        explanation = f"Passed human review in Jira ({ticket_key}, plan version {version})."
    elif comments:
        explanation = (f"Failed human review in Jira ({ticket_key}, plan version {version}). Review comments:\n"
                       + "\n".join(f"- {c.author}: {' '.join(c.body.split())}" for c in comments))
    else:
        explanation = f"Failed human review in Jira ({ticket_key}, plan version {version}) with no comments."
    feedback = {
        "llm_provider_unique_id": request_id,
        "sentiment": "like" if outcome == "pass" else "dislike",
        "explanation": explanation,
        "creator_type": "human",
    }
    try:
        response = coolhand.create_feedback(feedback)
    except Exception as err:   # the improvement layer must never break the review flow
        log.warning("couldn't send review feedback to Coolhand", extra={"fields": {
            "ticket": ticket_key, "version": version, "error": f"{err.__class__.__name__}: {err}"}})
        return False
    # Coolhand fills llm_request_log_id when it matched the feedback to the traced call.
    log.info("review reported to Coolhand", extra={"fields": {
        "ticket": ticket_key, "version": version, "outcome": outcome, "comments": len(comments),
        "sent": response is not None, "matched_log": (response or {}).get("llm_request_log_id")}})
    return response is not None
