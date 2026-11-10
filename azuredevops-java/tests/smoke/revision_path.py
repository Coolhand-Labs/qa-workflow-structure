"""End-to-end revision loop: fail with comments, fail without, then pass.

Run with `make smoke-revise` after `make demo`. Works with the stub model (LLM_MODE=stub) or the real Claude API.

  1. Story -> plan v1 -> In Review.
  2. The reviewer adds two comments and assigns themselves, then Fail Review (State -> Revising): the process
     rule clears Assigned To, a revise run posts v2, and its announcement answers both comments. v1 is
     recorded as failed.
  3. Fail Review with no comments: the agent asks what to change, posts no new version, and sends the story
     back to In Review.
  4. Pass Review: recorded on v2.
"""

import os
import time

from common import (add_comment, agent_comments, attachments, check, field, finish, new_story, set_fields,
                    set_state, sql, wait_for_review)

STORY_FILE = os.environ.get("STORY_FILE", "stories/01-cancel-visit.md")
TIMEOUT_S = float(os.environ.get("REVISION_PATH_TIMEOUT", 900))
COMMENT_1 = "Please add a scenario where the patient's telehealth consent has expired before they cancel."
COMMENT_2 = "Also check that the cancellation email shows the patient's own time zone, not UTC."


def versions(key):
    return sql(f"select version, review_outcome from plan_versions where ticket_id = '{key}' order by version")


def main():
    key = new_story(STORY_FILE)
    check(set_state(key, "Ready for Test Planning"), f"reviewer: Start Test Planning on {key}")
    if not check(wait_for_review(key, TIMEOUT_S), "v1: in review"):
        finish(key)

    add_comment(key, COMMENT_1)
    add_comment(key, COMMENT_2)
    check(True, "reviewer: two review comments")
    # Assign the reviewer while it is in review, so Fail Review's rule has something to clear.
    set_fields(key, {"System.AssignedTo": field(key, "System.CreatedBy")["uniqueName"]})   # the token's owner
    check(field(key, "System.AssignedTo") is not None, "reviewer assigned while In Review")
    check(set_state(key, "Revising"), "reviewer: Fail Review")
    check(field(key, "System.AssignedTo") is None, "Fail Review cleared Assigned To (process rule), handing it to the agent")
    check(wait_for_review(key, TIMEOUT_S), "v2: back in review")
    check(attachments(key) == [f"test-plan-{key}-v1.md", f"test-plan-{key}-v2.md"], f"v1 kept and v2 attached {attachments(key)}")
    announcement = next((c for c in agent_comments(key) if "version 2" in c), "")
    check("revises version 1" in announcement, "v2 announcement says what it revises")
    check("telehealth consent has expired" in announcement and "own time zone" in announcement,
          "v2 announcement answers both review comments")
    print("\n----- v2 announcement -----\n" + announcement + "\n-----\n")
    check(versions(key) == [["1", "fail"], ["2", ""]], f"v1 recorded as failed, v2 awaiting review {versions(key)}")

    check(set_state(key, "Revising"), "reviewer: Fail Review with no comment")
    time.sleep(5)
    check(wait_for_review(key, TIMEOUT_S), "no feedback: back in review")
    check(attachments(key) == [f"test-plan-{key}-v1.md", f"test-plan-{key}-v2.md"], "no new version without feedback")
    check(any("no review comments" in c for c in agent_comments(key)), "agent asked the reviewer what to change")

    check(set_state(key, "Ready for Development"), "reviewer: Pass Review")
    time.sleep(10)
    check(versions(key) == [["1", "fail"], ["2", "pass"]], f"pass recorded on v2 {versions(key)}")
    runs = sql(f"select mode, outcome from runs where ticket_id = '{key}' order by claimed_at")
    posted = ("posted", "posted_with_blockers")
    check([r[0] for r in runs] == ["generate", "revise", "revise"] and runs[0][1] in posted and runs[1][1] in posted
          and runs[2][1] == "asked_for_feedback", f"three runs: generate, revise, ask for feedback {runs}")
    check(sql(f"select count(*) from failed_attempts where ticket_id = '{key}'") == [["0"]], "no failed attempts")
    finish(key)


if __name__ == "__main__":
    main()
