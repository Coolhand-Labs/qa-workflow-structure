"""End-to-end revision loop (Build stage 5): fail with comments, fail without, then pass.

Run with `make smoke-revise` after `make demo`. Works with the stub model
(LLM_MODE=stub) or the real Claude API (three plan calls plus critics).
Needs python3 and the docker CLI on the host.

  1. Story -> plan v1 -> In Review.
  2. The reviewer comments, then uses Fail Review with a comment on the
     screen: a revise run posts v2, and its announcement answers both
     comments. v1 is recorded as failed.
  3. Fail Review with no comments: the agent asks what to change, posts no
     new version, and sends the ticket back to In Review.
  4. Pass Review: recorded on v2.
"""

import os
import pathlib
import re
import subprocess
import sys
import time

REPO = pathlib.Path(__file__).resolve().parents[2]
STORY_FILE = os.environ.get("STORY_FILE", "stories/01-cancel-visit.md")
TIMEOUT_S = float(os.environ.get("REVISION_PATH_TIMEOUT", 900))

sys.path.insert(0, str(REPO / "tests" / "smoke"))
from happy_path import check, failures, sql  # noqa: E402
from jira_smoke import Client, env_value  # noqa: E402

COMMENT_BEFORE = "Please add a scenario where the patient's telehealth consent has expired before they cancel."
COMMENT_ON_SCREEN = "Also check that the cancellation email shows the patient's own time zone, not UTC."


def main():
    agent = Client(token=(REPO / ".state" / "agent.token").read_text().strip())
    reviewer = Client()
    reviewer.call("POST", "/rest/auth/1/session",
                  {"username": "reviewer", "password": env_value("JIRA_REVIEWER_PASSWORD", "reviewer-demo")})

    out = subprocess.run(["make", "-s", "story", f"FILE={STORY_FILE}"], cwd=REPO, capture_output=True, text=True)
    key = re.search(r"Created (QA-\d+)", out.stdout)
    if not check(bool(key), f"created a story from {STORY_FILE}"):
        print(out.stdout, out.stderr)
        sys.exit(1)
    key = key.group(1)

    def issue():
        return agent.call("GET", f"/rest/api/2/issue/{key}?fields=status,attachment,comment")[1]["fields"]

    def transition(transition_id, comment=None):
        body = {"transition": {"id": transition_id}}
        if comment:
            body["update"] = {"comment": [{"add": {"body": comment}}]}
        return reviewer.call("POST", f"/rest/api/2/issue/{key}/transitions", body)[0] == 204

    def wait_for_review(label):
        started = time.time()
        while time.time() - started < TIMEOUT_S:
            if issue()["status"]["name"] == "In Review":
                print(f"      {label}: In Review after {time.time() - started:.0f}s", flush=True)
                return check(True, f"{label}: back in In Review")
            time.sleep(1)
        return check(False, f"{label}: back in In Review within {TIMEOUT_S:.0f}s (status {issue()['status']['name']})")

    def attachments():
        return sorted(a["filename"] for a in issue()["attachment"])

    def agent_comments():
        return [c["body"] for c in issue()["comment"]["comments"] if c["author"]["name"] == "qa-agent"]

    # 1. Version 1.
    check(transition("11"), f"reviewer: Start Test Planning on {key}")
    if not wait_for_review("v1"):
        sys.exit(1)
    ticket_id = agent.call("GET", f"/rest/api/2/issue/{key}?fields=summary")[1]["id"]

    # 2. Fail with a comment before the transition and one on the Fail Review screen.
    check(reviewer.call("POST", f"/rest/api/2/issue/{key}/comment", {"body": COMMENT_BEFORE})[0] == 201,
          "reviewer: review comment")
    check(transition("51", COMMENT_ON_SCREEN), "reviewer: Fail Review with a comment on the screen")
    wait_for_review("v2")
    check(attachments() == [f"test-plan-{key}-v1.md", f"test-plan-{key}-v2.md"], f"v1 kept and v2 attached {attachments()}")
    announcement = next((c for c in agent_comments() if "version 2" in c), "")
    check("revises version 1" in announcement, "v2 announcement says what it revises")
    check("telehealth consent has expired" in announcement and "own time zone" in announcement,
          "v2 announcement answers both review comments")
    print("\n----- v2 announcement -----\n" + announcement + "\n-----\n")
    check(sql(f"select version, review_outcome from plan_versions where ticket_id = '{ticket_id}' order by version")
          == [["1", "fail"], ["2", ""]], "v1 recorded as failed, v2 awaiting review")

    # 3. Fail with no comments: ask, don't guess.
    check(transition("51"), "reviewer: Fail Review with no comment")
    wait_for_review("no feedback")
    check(attachments() == [f"test-plan-{key}-v1.md", f"test-plan-{key}-v2.md"], "no new version without feedback")
    check(any("no review comments" in c for c in agent_comments()), "agent asked the reviewer what to change")

    # 4. Pass.
    check(transition("41"), "reviewer: Pass Review")
    time.sleep(4)
    check(sql(f"select version, review_outcome from plan_versions where ticket_id = '{ticket_id}' order by version")
          == [["1", "fail"], ["2", "pass"]], "pass recorded on v2")
    runs = sql(f"select mode, outcome from runs where ticket_id = '{ticket_id}' order by claimed_at")
    posted = ("posted", "posted_with_blockers")
    check([r[0] for r in runs] == ["generate", "revise", "revise"] and runs[0][1] in posted and runs[1][1] in posted
          and runs[2][1] == "asked_for_feedback", f"three runs: generate, revise, ask for feedback {runs}")
    check(sql(f"select count(*) from failed_attempts where ticket_id = '{ticket_id}'") == [["0"]], "no failed attempts")

    print(f"\n{len(failures)} failed" if failures else f"\nAll passed ({key})")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
