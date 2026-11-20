"""Which Linear comments count as review feedback. See "Feedback source" in the plan.

A comment counts if it was written during the latest In Review window
(from entering In Review to Fail Review) and not by the agent's service
account. Earlier windows' comments, and the agent's answers to them, are
passed to a revise run as history only.

Everything here is computed from Linear's status history and comments, so it
stays correct when someone moves a ticket by hand.
"""

from dataclasses import dataclass, field
from datetime import timedelta

IN_REVIEW, REVISING = "In Review", "Revising"

# A comment typed on the Fail Review screen is saved with the transition, so
# its timestamp can land a moment after the status change.
SCREEN_COMMENT_SLACK = timedelta(seconds=10)


@dataclass
class Round:
    comments: list = field(default_factory=list)    # human review comments in this In Review window
    responses: list = field(default_factory=list)   # the agent's comments while revising for this round


def review_rounds(history, comments, agent_username) -> tuple[Round | None, list[Round]]:
    """Return (current round, earlier rounds).

    The current round is the In Review window that the latest Fail Review
    closed; it is None when the ticket's latest status change isn't
    In Review -> Revising (for example, someone moved it to Revising by hand).
    """
    windows = []   # (entered In Review, entered Revising, left Revising or None)
    entered_review = None
    for change in history:
        if change.to_status == IN_REVIEW:
            entered_review = change.at
            if windows and windows[-1][2] is None:
                windows[-1] = (*windows[-1][:2], change.at)
        elif change.from_status == IN_REVIEW and change.to_status == REVISING and entered_review is not None:
            windows.append((entered_review, change.at, None))
            entered_review = None

    rounds = []
    for start, failed_at, revised_until in windows:
        end = failed_at + SCREEN_COMMENT_SLACK
        round_ = Round(
            comments=[c for c in comments if c.author != agent_username and start <= c.created <= end],
            responses=[c for c in comments if c.author == agent_username and failed_at <= c.created
                       and (revised_until is None or c.created <= revised_until)],
        )
        rounds.append(round_)

    latest = history[-1] if history else None
    closed_by_fail = latest is not None and latest.from_status == IN_REVIEW and latest.to_status == REVISING
    if not closed_by_fail or not rounds:
        return None, rounds
    return rounds[-1], rounds[:-1]
