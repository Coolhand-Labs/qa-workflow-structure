"""End to end, happy path: story -> plan v1 -> In Review -> Pass Review (`make smoke-happy`).

Works with the stub model (LLM_MODE=stub in .env, then make deploy: fast and free) or the
Foundry model (slower; a few cents of tokens). STORY_FILE picks the story.
"""

import os
import time

from kit import agent, check, fields, finish, new_story, plan_text, reviewer, sql, status

STORY_FILE = os.environ.get("STORY_FILE", "stories/01-cancel-visit.md")
TIMEOUT_S = float(os.environ.get("HAPPY_PATH_TIMEOUT", 900))
SECTIONS = ["## 1. Scope", "## 2. Preconditions", "## 3. Test actors and data", "## 4. Test scenarios", "## 5. Teardown"]


def main():
    key, ticket_id = new_story(STORY_FILE)
    clicked = time.time()
    check(reviewer.do(key, "Start Test Planning"), f"reviewer: Start Test Planning on {key}")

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
        # Polled once a second over the internet, so this is an upper bound.
        check(generating_at - clicked < 10, f"moved to Generating {generating_at - clicked:.1f}s after the click (target < 10s)")

    issue = agent.issue(key, "attachment,comment")["fields"]
    names = [a["filename"] for a in issue["attachment"]]
    check(names == [f"test-plan-{key}-v1.md"], f"plan version 1 attached {names}")
    check(any("version 1" in c["body"] for c in issue["comment"]["comments"]), "announcement comment posted")
    values = fields(key, "test_plan_version", "critic_blockers_unresolved")
    check(values["test_plan_version"] == 1.0, "test_plan_version field is 1")
    check(values["critic_blockers_unresolved"] in ("true", "false"), "critic_blockers_unresolved set")

    plan = plan_text(key)
    check(all(s in plan for s in SECTIONS), "plan has all five sections in template order")
    print("\n----- plan (first 40 lines) -----\n" + "\n".join(plan.splitlines()[:40]) + "\n-----\n")

    runs = sql(f"select outcome, claimed_by from runs where ticket_id = '{ticket_id}'")
    check(len(runs) == 1 and runs[0][0] in ("posted", "posted_with_blockers"), f"exactly one run, posted {runs}")
    check(sql(f"select released_at is not null from claims where ticket_id = '{ticket_id}'") == [["t"]], "claim released")

    check(reviewer.do(key, "Pass Review"), "reviewer: Pass Review")
    time.sleep(6)
    reviewed = sql(f"select version, review_outcome from plan_versions where ticket_id = '{ticket_id}'")
    check(reviewed == [["1", "pass"]], f"pass recorded on plan version 1 {reviewed}")
    trace = sql(f"select coalesce(coolhand_trace_id, '') from plan_versions where ticket_id = '{ticket_id}'")
    check(bool(trace and trace[0][0]), f"Foundry's request ID recorded for Coolhand feedback {trace}")
    finish(key)


if __name__ == "__main__":
    main()
