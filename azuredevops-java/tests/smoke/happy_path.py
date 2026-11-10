"""End-to-end happy path: story -> plan v1 -> In Review -> Pass Review.

Run with `make smoke-happy` after `make demo`. Works with the stub model (LLM_MODE=stub, fast and free) or the
real Claude API (slower; costs a few cents). Needs python3 and the docker CLI on the host.

Creates a fresh story from a story file, moves it to Ready for Test Planning (Start Test Planning) as the
reviewer, waits for the plan, checks it, then moves it to Ready for Development (Pass Review).
"""

import os
import time

from common import (attachment_text, attachments, agent_comments, check, field, finish, new_story, set_state, sql,
                    status)

STORY_FILE = os.environ.get("STORY_FILE", "stories/01-cancel-visit.md")
TIMEOUT_S = float(os.environ.get("HAPPY_PATH_TIMEOUT", 900))
SECTIONS = ["## 1. Scope", "## 2. Preconditions", "## 3. Test actors and data", "## 4. Test scenarios", "## 5. Teardown"]


def main():
    key = new_story(STORY_FILE)
    check(True, f"created story {key} from {STORY_FILE}")
    clicked = time.time()
    check(set_state(key, "Ready for Test Planning"), f"reviewer: Start Test Planning on {key}")

    seen, generating_at = [], None
    while time.time() - clicked < TIMEOUT_S:
        current = status(key)
        if not seen or seen[-1] != current:
            seen.append(current)
            print(f"      {int(time.time() - clicked):>4}s  {current}", flush=True)
            if current == "Generating":
                generating_at = time.time()
        if current == "In Review":
            break
        time.sleep(1)
    check(seen[-1] == "In Review", f"reached In Review (statuses seen: {seen})")
    if generating_at:
        # Includes Azure DevOps' service hook delay and the tunnel.
        check(generating_at - clicked < 15, f"moved to Generating {generating_at - clicked:.1f}s after the change (target < 15s)")

    names = attachments(key)
    check(names == [f"test-plan-{key}-v1.md"], f"plan version 1 attached {names}")
    check(any("version 1" in c for c in agent_comments(key)), "announcement comment posted")
    check(field(key, "Custom.TestPlanVersion") == 1, "Test Plan Version field is 1")
    check(field(key, "Custom.CriticBlockersUnresolved") in ("true", "false"), "Critic Blockers Unresolved set")
    check(field(key, "System.AssignedTo") is None, "the agent left the story unassigned")

    plan = attachment_text(key, f"test-plan-{key}-v1.md")
    check(all(s in plan for s in SECTIONS), "plan has all five sections in template order")
    print("\n----- plan (first 40 lines) -----\n" + "\n".join(plan.splitlines()[:40]) + "\n-----\n")

    runs = sql(f"select outcome from runs where ticket_id = '{key}'")
    check(len(runs) == 1 and runs[0][0] in ("posted", "posted_with_blockers"), f"exactly one run, posted {runs}")
    check(sql(f"select released_at is not null from claims where ticket_id = '{key}'") == [["t"]], "claim released")

    check(set_state(key, "Ready for Development"), "reviewer: Pass Review")
    time.sleep(10)   # the service hook takes a few seconds
    reviewed = sql(f"select version, review_outcome from plan_versions where ticket_id = '{key}'")
    check(reviewed == [["1", "pass"]], f"pass recorded on plan version 1 {reviewed}")
    finish(key)


if __name__ == "__main__":
    main()
