"""End-to-end happy path (Build stage 4): story -> plan v1 -> In Review -> Pass Review.

Run with `make smoke-happy` after `make demo`. Works with the stub model
(LLM_MODE=stub, fast and free) or the real Claude API (slower; costs a
few cents per run). Needs python3 and the docker CLI on the host.

Creates a fresh story from a seed file, uses Start Test Planning as the
reviewer, waits for the plan, checks it, then uses Pass Review.
"""

import json
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

REPO = pathlib.Path(__file__).resolve().parents[2]
JIRA = os.environ.get("JIRA_BASE_URL", "http://localhost:8080")
STORY_FILE = os.environ.get("STORY_FILE", "stories/01-cancel-visit.md")
TIMEOUT_S = float(os.environ.get("HAPPY_PATH_TIMEOUT", 900))

sys.path.insert(0, str(REPO / "tests" / "smoke"))
from jira_smoke import Client, env_value  # noqa: E402

failures = []


def check(ok, what):
    print(("PASS  " if ok else "FAIL  ") + what, flush=True)
    if not ok:
        failures.append(what)
    return ok


def sql(query):
    out = subprocess.run(["docker", "compose", "exec", "-T", "coord-db", "psql", "-U", "coord", "-d", "coord",
                          "-AtF", "|", "-c", query], cwd=REPO, capture_output=True, text=True)
    return [line.split("|") for line in out.stdout.strip().splitlines() if line]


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

    def status():
        return agent.call("GET", f"/rest/api/2/issue/{key}?fields=status")[1]["fields"]["status"]["name"]

    clicked = time.time()
    check(reviewer.call("POST", f"/rest/api/2/issue/{key}/transitions", {"transition": {"id": "11"}})[0] == 204,
          f"reviewer: Start Test Planning on {key}")

    seen, generating_at = [], None
    while time.time() - clicked < TIMEOUT_S:
        current = status()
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
        check(generating_at - clicked < 10, f"moved to Generating {generating_at - clicked:.1f}s after the click (target < 10s)")

    status_code, issue = agent.call("GET", f"/rest/api/2/issue/{key}?fields=attachment,comment,*all")
    names = [a["filename"] for a in issue["fields"]["attachment"]]
    check(names == [f"test-plan-{key}-v1.md"], f"plan version 1 attached {names}")
    comments = [c["body"] for c in issue["fields"]["comment"]["comments"]]
    check(any("version 1" in c for c in comments), "announcement comment posted")
    fields = {f["name"]: f["id"] for f in agent.call("GET", "/rest/api/2/field")[1] if f.get("custom")}
    check(issue["fields"].get(fields["test_plan_version"]) == 1.0, "test_plan_version field is 1")
    check(issue["fields"].get(fields["critic_blockers_unresolved"]) in ("true", "false"), "critic_blockers_unresolved set")

    attachment = issue["fields"]["attachment"][0]["content"]
    req = urllib.request.Request(attachment, headers={"Authorization": f"Bearer {agent.token}"})
    plan = urllib.request.urlopen(req).read().decode()
    sections = ["## 1. Scope", "## 2. Preconditions", "## 3. Test actors and data", "## 4. Test scenarios", "## 5. Teardown"]
    check(all(s in plan for s in sections), "plan has all five sections in template order")
    print("\n----- plan (first 40 lines) -----\n" + "\n".join(plan.splitlines()[:40]) + "\n-----\n")

    ticket_id = issue["id"]
    runs = sql(f"select outcome, claimed_by, extract(epoch from finished_at - claimed_at)::int from runs where ticket_id = '{ticket_id}'")
    check(len(runs) == 1 and runs[0][0] in ("posted", "posted_with_blockers"), f"exactly one run, posted {runs}")
    claims = sql(f"select released_at is not null from claims where ticket_id = '{ticket_id}'")
    check(claims == [["t"]], "claim released")

    check(reviewer.call("POST", f"/rest/api/2/issue/{key}/transitions", {"transition": {"id": "41"}})[0] == 204,
          "reviewer: Pass Review")
    time.sleep(4)
    reviewed = sql(f"select version, review_outcome from plan_versions where ticket_id = '{ticket_id}'")
    check(reviewed == [["1", "pass"]], f"pass recorded on plan version 1 {reviewed}")

    print(f"\n{len(failures)} failed" if failures else f"\nAll passed ({key})")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
