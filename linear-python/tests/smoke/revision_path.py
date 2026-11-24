"""End to end, the revision loop: fail with comments, fail without, then pass (`make smoke-revise`).

Uses whatever model the listener runs (three plan calls plus critics with the Claude API,
or free with the stub model).

Linear has no comment screen on a state change, so the reviewer comments first, then
moves the story to Revising (Fail Review), as a person would on the board.

  1. Story -> plan v1 -> In Review.
  2. Two review comments, then Fail Review: a revise run posts v2, whose announcement
     answers both comments. v1 is recorded as failed.
  3. Fail Review with no new comments: the agent asks what to change, posts no new
     version, and sends the story back to In Review.
  4. Pass Review: recorded on v2.
"""

import os
import sys
import time

from kit import POSTED, agent_comments, attachments, check, comment, finish, new_story, reviewer, sql, wait_for_status

STORY_FILE = os.environ.get("STORY_FILE", "stories/01-cancel-visit.md")
TIMEOUT_S = float(os.environ.get("REVISION_PATH_TIMEOUT", 600))
COMMENT_1 = "Please add a scenario where the patient's telehealth consent has expired before they cancel."
COMMENT_2 = "Also check that the cancellation email shows the patient's own time zone, not UTC."


def main():
    key, ticket_id = new_story(STORY_FILE)

    # 1. Version 1.
    check(reviewer.do(key, "Start Test Planning"), f"reviewer: Start Test Planning on {key}")
    if not check(wait_for_status(key, "In Review", TIMEOUT_S), "v1: in In Review"):
        finish(key)

    # 2. Fail with two review comments.
    comment(key, COMMENT_1)
    comment(key, COMMENT_2)
    time.sleep(1)
    check(reviewer.do(key, "Fail Review"), "reviewer: two review comments, then Fail Review")
    time.sleep(5)
    check(wait_for_status(key, "In Review", TIMEOUT_S), "v2: back in In Review")
    check(attachments(key) == [f"test-plan-{key}-v1.md", f"test-plan-{key}-v2.md"], f"v1 kept and v2 attached {attachments(key)}")
    announcement = next((c for c in agent_comments(key) if "version 2" in c), "")
    check("revises version 1" in announcement, "v2 announcement says what it revises")
    check("telehealth consent has expired" in announcement and "own time zone" in announcement,
          "v2 announcement answers both review comments")
    print("\n----- v2 announcement -----\n" + announcement + "\n-----\n")
    check(sql(f"select version, review_outcome from plan_versions where ticket_id = '{ticket_id}' order by version")
          == [["1", "fail"], ["2", ""]], "v1 recorded as failed, v2 awaiting review")

    # 3. Fail with no comments: ask, don't guess.
    check(reviewer.do(key, "Fail Review"), "reviewer: Fail Review with no new comment")
    time.sleep(5)
    check(wait_for_status(key, "In Review", TIMEOUT_S), "no feedback: back in In Review")
    check(attachments(key) == [f"test-plan-{key}-v1.md", f"test-plan-{key}-v2.md"], "no new version without feedback")
    check(any("no review comments" in c for c in agent_comments(key)), "agent asked the reviewer what to change")

    # 4. Pass.
    check(reviewer.do(key, "Pass Review"), "reviewer: Pass Review")
    time.sleep(6)
    check(sql(f"select version, review_outcome from plan_versions where ticket_id = '{ticket_id}' order by version")
          == [["1", "fail"], ["2", "pass"]], "pass recorded on v2")
    runs = sql(f"select mode, outcome from runs where ticket_id = '{ticket_id}' order by claimed_at")
    check([r[0] for r in runs] == ["generate", "revise", "revise"] and runs[0][1] in POSTED and runs[1][1] in POSTED
          and runs[2][1] == "asked_for_feedback", f"three runs: generate, revise, ask for feedback {runs}")
    check(sql(f"select count(*) from failed_attempts where ticket_id = '{ticket_id}'") == [["0"]], "no failed attempts")
    finish(key)


if __name__ == "__main__":
    sys.exit(main())
