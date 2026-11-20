from datetime import datetime, timedelta, timezone

from app.agent.feedback import review_rounds
from app.linear_client import Comment, StatusChange

T0 = datetime(2026, 10, 21, 12, 0, tzinfo=timezone.utc)
AGENT = "qa-agent"


def at(minutes, seconds=0):
    return T0 + timedelta(minutes=minutes, seconds=seconds)


def history(*changes):
    out = [StatusChange(T0, None, "Backlog")]
    for minutes, frm, to in changes:
        out.append(StatusChange(at(minutes), frm, to))
    return out


FIRST_FAIL = history((1, "Backlog", "Ready for Test Planning"), (1, "Ready for Test Planning", "Generating"),
                     (3, "Generating", "In Review"), (10, "In Review", "Revising"))


def comment(minutes, body, author="reviewer", seconds=0):
    return Comment(author, at(minutes, seconds), body)


def test_counts_human_comments_in_the_review_window_only():
    comments = [comment(0, "before planning started"), comment(3, "Test plan version 1 is attached.", AGENT),
                comment(5, "Add an expired-consent scenario."), comment(6, "Developer view: also check TX.", "dev"),
                comment(10, "From the Fail Review screen.", seconds=1)]
    current, earlier = review_rounds(FIRST_FAIL, comments, AGENT)
    assert [c.body for c in current.comments] == ["Add an expired-consent scenario.", "Developer view: also check TX.",
                                                   "From the Fail Review screen."]
    assert earlier == []


def test_no_comments_means_no_feedback():
    current, _ = review_rounds(FIRST_FAIL, [comment(3, "Test plan version 1 is attached.", AGENT)], AGENT)
    assert current is not None and current.comments == []


def test_moved_to_revising_by_hand_has_no_current_round():
    moved = history((1, "Backlog", "Revising"))
    current, earlier = review_rounds(moved, [comment(0, "hello")], AGENT)
    assert current is None and earlier == []


def test_second_round_keeps_the_first_as_history():
    second = history((1, "Backlog", "Ready for Test Planning"), (1, "Ready for Test Planning", "Generating"),
                     (3, "Generating", "In Review"), (10, "In Review", "Revising"),
                     (12, "Revising", "In Review"), (20, "In Review", "Revising"))
    comments = [comment(5, "Round one: add consent."), comment(11, "Version 2 revises version 1.", AGENT),
                comment(15, "Round two: remove the nurse actor.")]
    current, earlier = review_rounds(second, comments, AGENT)
    assert [c.body for c in current.comments] == ["Round two: remove the nurse actor."]
    assert [c.body for c in earlier[0].comments] == ["Round one: add consent."]
    assert [c.body for c in earlier[0].responses] == ["Version 2 revises version 1."]
