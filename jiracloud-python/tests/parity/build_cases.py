"""A copy of jira-python/tests/parity/build_cases.py, which builds shared/parity/cases.json.

Here it only feeds tests/unit/test_parity.py: this demo never writes the
cases. The original's docstring follows.

Build tests/parity/cases.json: inputs and the Python runtime's outputs for every piece of agent logic.

The two runtimes (jira-python/app/ in Python, azuredevops-java/app/ in Java) must behave the same.
These cases are the contract: tests/unit/test_parity.py checks that the
Python code still produces every output here, and azuredevops-java's ParityTest
checks the Java code produces the same. They cover what reaches Claude
(every prompt, schema and label, through full stub-model runs), what
reaches Jira (plans, comments, the poller's JQL) and what reaches Coolhand
(review feedback), plus webhook parsing and the review-round rules.

Regenerate after an intended behaviour change, then make the other
runtime match:  make parity-cases
"""

import hashlib
import hmac
import json
import pathlib
import sys
from datetime import datetime, timedelta, timezone

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "jira" / "bootstrap"))

from stories import read_story  # noqa: E402

from app.agent import generate, improvement, llm, plan, run  # noqa: E402
from app.agent.feedback import Round, review_rounds  # noqa: E402
from app.jira_client import Comment, StatusChange, Ticket  # noqa: E402
from app.jira_client.cloud import format_jira_time, parse_jira_time  # noqa: E402
from app.listener import poller  # noqa: E402
from app.listener.webhook import parse_event, signature_valid  # noqa: E402

T0 = datetime(2026, 10, 21, 12, 0, tzinfo=timezone.utc)
AGENT = "qa-agent"


def at(minutes, seconds=0):
    return T0 + timedelta(minutes=minutes, seconds=seconds)


def finding(f):
    return {"check": f.check, "severity": f.severity, "section": f.section, "finding": f.finding}


def comment_json(c):
    return {"author": c.author, "created": c.created.isoformat(), "body": c.body}


def round_json(r):
    return {"comments": [comment_json(c) for c in r.comments], "responses": [comment_json(c) for c in r.responses]}


def ticket_json(t):
    return {"id": t.id, "key": t.key, "summary": t.summary, "description": t.description, "status": t.status,
            "labels": t.labels, "assignee": t.assignee}


def story_ticket(n, path, status="Generating"):
    summary, description = read_story(ROOT / path)
    return Ticket(id=str(10000 + n), key=f"QA-{n}", summary=summary, description=description, status=status)


class Recorder:
    """The stub model, recording every request it is sent, as the real model would receive it."""

    def __init__(self):
        self.stub, self.requests = llm.StubLLM(), []

    def complete(self, request):
        self.requests.append({"purpose": request.purpose, "system": request.system,
                              "reference_sha256": hashlib.sha256(request.reference.encode()).hexdigest(),
                              "task": request.task, "schema": llm.with_metadata(request.schema)})
        answer = self.stub.complete(request)
        answer["_request_id"] = f"req_stub_{len(self.requests)}"
        return answer


def result_json(r):
    return {"sections": r.sections, "blockers": [finding(f) for f in r.blockers], "minors": [finding(f) for f in r.minors],
            "iterations": r.iterations, "missing_criteria": r.missing_criteria, "responses": r.responses,
            "request_id": r.request_id, "policy_conflicts": r.policy_conflicts}


def revision_json(rev):
    return {"sections": rev.sections, "version": rev.version, "comments": [comment_json(c) for c in rev.comments],
            "earlier_rounds": [round_json(r) for r in rev.earlier_rounds]}


# -- Review rounds ---------------------------------------------------------

def history(*changes):
    out = [StatusChange(T0, None, "Backlog")]
    out += [StatusChange(at(m), frm, to) for m, frm, to in changes]
    return out


START = [(1, "Backlog", "Ready for Test Planning"), (1, "Ready for Test Planning", "Generating"), (3, "Generating", "In Review")]
ROUND_CASES = [
    ("first fail", history(*START, (10, "In Review", "Revising")),
     [Comment("reviewer", at(0), "before planning started"), Comment(AGENT, at(3), "Test plan version 1 is attached."),
      Comment("reviewer", at(5), "Add an expired-consent scenario."), Comment("dev", at(6), "Developer view: also check TX."),
      Comment("reviewer", at(10, 1), "From the Fail Review screen."), Comment("reviewer", at(10, 11), "Too late for the screen.")]),
    ("second fail", history(*START, (10, "In Review", "Revising"), (12, "Revising", "In Review"), (20, "In Review", "Revising")),
     [Comment("reviewer", at(5), "Round one comment."), Comment(AGENT, at(11), "Version 2 attached. R1: added."),
      Comment(AGENT, at(12, 30), "After resubmit, not a response."), Comment("reviewer", at(15), "Round two comment.")]),
    ("moved to revising by hand", history(*START, (10, "In Review", "Ready for Test Planning"), (11, "Ready for Test Planning", "Revising")),
     [Comment("reviewer", at(5), "A comment.")]),
    ("passed", history(*START, (10, "In Review", "Ready for Development")), [Comment("reviewer", at(5), "Looks good.")]),
    ("no history", [], []),
]


def round_cases():
    out = []
    for name, hist, comments in ROUND_CASES:
        current, earlier = review_rounds(hist, comments, AGENT)
        out.append({"name": name, "agent": AGENT,
                    "history": [{"at": h.at.isoformat(), "from": h.from_status, "to": h.to_status} for h in hist],
                    "comments": [comment_json(c) for c in comments],
                    "current": round_json(current) if current else None, "earlier": [round_json(r) for r in earlier]})
    return out


# -- Plans -----------------------------------------------------------------

STUB = llm.StubLLM().complete(llm.Request("generate", "", "", "AC1: a\nAC2: b", generate.SECTIONS_SCHEMA))
GOOD = {k: STUB[k] for k in plan.GENERATION_ORDER + ["reviewer_notes"]}
BROKEN = dict(GOOD, scenarios="### S1. One\n\n- **Covers:** AC1 and AC3\n- **Actors:** Test Patient Alpha, Dr. Nobody and Test Ops Bot.",
              actors="| Actor | Role | Attributes |\n| --- | --- | --- |\n| **Test Patient Alpha** | Patient | TX |\n| Test Spare | Provider | - |",
              teardown="1. Delete Test Patient Alpha.", preconditions="  ")
STRUCTURAL = [
    ("passing plan", GOOD, ["a", "b"]),
    ("broken plan", BROKEN, ["a", "b", "c"]),
    ("actors none", dict(GOOD, scenarios="### S1\n\n- **Covers:** AC1\n- **Actors:** None"), ["a"]),
]
CRITERIA = [
    "Acceptance criteria:\n* One\n* Two\n\nMore text.",
    "**Acceptance Criteria**:\n1. First\n2) Second\n- Third\n• Fourth\nNot a bullet ends it.\n* Not counted",
    "No criteria here.\n* a bullet",
    "  acceptance criteria  \n\n\n- After blank lines\n",
    "Acceptance criteria: inline text doesn't count\n* x",
]


def plan_cases():
    sections = {k: GOOD[k] for k in plan.GENERATION_ORDER}
    blockers = [plan.Finding("CR-1", "Blocker", "scenarios", "S2 misses the expired path.")]
    minors = [plan.Finding("CR-4", "Minor", "preconditions", "Name the flag.")]
    assembled = [
        {"ticket_key": "QA-7", "summary": "Patient cancels a visit", "version": 1, "generated_at": "2026-10-21 12:00 UTC",
         "sections": dict(sections, reviewer_notes="None"), "blockers": [], "minors": [], "policy_conflicts": []},
        {"ticket_key": "QA-8", "summary": "Narcotics", "version": 3, "generated_at": "2026-10-21 12:30 UTC",
         "sections": dict(sections, reviewer_notes="  Check the TX rule.  "), "blockers": blockers, "minors": minors,
         "policy_conflicts": ["RX-4 forbids narcotics (found by the plan writer)"]},
    ]
    for case in assembled:
        case["markdown"] = plan.assemble(case["ticket_key"], case["summary"], case["version"], case["generated_at"],
                                         case["sections"], case["blockers"], case["minors"], case["policy_conflicts"])
        case["parsed"] = plan.parse_plan(case["markdown"])
        case["blockers"], case["minors"] = [finding(f) for f in case["blockers"]], [finding(f) for f in case["minors"]]
    return {
        "acceptance_criteria": [{"description": d, "criteria": plan.acceptance_criteria(d)} for d in CRITERIA],
        "structural": [{"name": n, "sections": s, "criteria": c, "findings": [finding(f) for f in plan.structural_findings(s, c)]}
                       for n, s, c in STRUCTURAL],
        "assemble": assembled,
        "parse_plan_missing": {"markdown": "# Test plan\n\n## 1. Scope\n\nx\n", "error": "plan is missing sections: scenarios, preconditions, actors, teardown"},
        "actor_names": [{"section": s["actors"], "names": plan.actor_names(s["actors"])} for _, s, _ in STRUCTURAL],
    }


# -- Agent runs through the stub model ---------------------------------------

def fake_clock(step):
    ticks = iter(range(0, 10_000, step))
    return lambda: next(ticks)


def run_cases():
    cases = []
    for n, path, extra, max_iter, budget, step in [
        (1, "stories/01-cancel-visit.md", "", 3, 600, 1),
        (2, "stories/seed/sample-story.md", "", 3, 600, 1),
        (12, "stories/12-pharmacist-review.md", "", 3, 600, 1),
        (13, "stories/12-pharmacist-review.md", "", 3, 10, 100),       # out of time after the first round
        (14, "stories/13-narcotic-prescription.md", "\n\n[drill:policy]", 3, 600, 1),
    ]:
        ticket = story_ticket(n, path)
        ticket = Ticket(ticket.id, ticket.key, ticket.summary, ticket.description + extra, ticket.status)
        model = Recorder()
        result = generate.generate_plan(ticket, model, max_iter, budget, clock=fake_clock(step))
        cases.append({"ticket": ticket_json(ticket), "max_iterations": max_iter, "time_budget_s": budget, "clock_step": step,
                      "revision": None, "requests": model.requests, "result": result_json(result)})

    # Revise mode: second round, with history.
    ticket = story_ticket(3, "stories/03-consent-expiry.md", status="Revising")
    rev = generate.Revision(
        sections={k: GOOD[k] for k in plan.GENERATION_ORDER}, version=2,
        comments=[Comment("reviewer", at(15), "Add an expired-consent scenario.\nAnd check TX."), Comment("dev", at(16), "Also a second patient.")],
        earlier_rounds=[Round(comments=[Comment("reviewer", at(5), "Round one: add teardown detail.")],
                              responses=[Comment(AGENT, at(11), "Version 2 attached. R1: added.")])])
    model = Recorder()
    result = generate.generate_plan(ticket, model, 3, 600, clock=fake_clock(1), revision=rev)
    cases.append({"ticket": ticket_json(ticket), "max_iterations": 3, "time_budget_s": 600, "clock_step": 1,
                  "revision": revision_json(rev), "requests": model.requests, "result": result_json(result)})
    return cases


def announcement_cases():
    out = []
    for case in run_cases_cache:
        r = case["result"]
        result = generate.Result(r["sections"], [plan.Finding(**f) for f in r["blockers"]], [], r["iterations"],
                                 r["missing_criteria"], r["responses"], r["request_id"], r["policy_conflicts"])
        rev = None
        if case["revision"]:
            v = case["revision"]
            long_comment = Comment("reviewer", at(17), "word " * 40)
            rev = generate.Revision(v["sections"], v["version"],
                                    [Comment(c["author"], datetime.fromisoformat(c["created"]), c["body"]) for c in v["comments"]] + [long_comment])
            result.responses = r["responses"]   # R3 has no response: the default text is used
        version = 3 if rev else 1
        filename = f"test-plan-{case['ticket']['key']}-v{version}.md"
        out.append({"version": version, "filename": filename, "result": result_json(result),
                    "revision": None if rev is None else {"version": rev.version, "comments": [comment_json(c) for c in rev.comments]},
                    "text": run.announcement(version, filename, result, rev)})
    return out


# -- Webhooks ----------------------------------------------------------------

WEBHOOKS = [
    {"webhookEvent": "jira:issue_updated", "user": {"name": "reviewer"},
     "issue": {"id": "10001", "key": "QA-1", "fields": {"status": {"name": "Revising"}}},
     "changelog": {"items": [{"field": "assignee", "fromString": "reviewer", "toString": None},
                             {"field": "status", "fromString": "In Review", "toString": "Revising"}]}},
    {"webhookEvent": "jira:issue_created", "issue": {"id": "10002", "key": "QA-2", "fields": {"status": {"name": "Backlog"}}}},
    {"webhookEvent": "jira:issue_updated", "issue": {"id": "10003", "key": "QA-3", "fields": {}}, "changelog": None},
    {"timestamp": 1},
]


def webhook_cases():
    secret = b"parity-secret"
    out = []
    for data in WEBHOOKS:
        body = json.dumps(data).encode()
        e = parse_event(body)
        out.append({"body": body.decode(), "event": {
            "event": e.event, "ticket_id": e.ticket_id, "ticket_key": e.ticket_key, "status": e.status,
            "status_change": list(e.status_change) if e.status_change else None,
            "assignee_changed": e.assignee_changed, "actor": e.actor}})
    body = WEBHOOKS[0] and json.dumps(WEBHOOKS[0]).encode()
    good = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
    signatures = [{"header": h, "valid": signature_valid(secret, body, h)} for h in [good, good[:-1] + "0", None, "", "sha1=abc"]]
    return {"events": out, "signature": {"secret": secret.decode(), "body": body.decode(), "headers": signatures}}


# -- Coolhand feedback and the poller ----------------------------------------

def feedback_cases():
    sent = []

    class Fake:
        @staticmethod
        def create_feedback(feedback):
            sent.append(feedback)
            return {"llm_request_log_id": None}

    original = improvement._coolhand
    improvement._coolhand = lambda: Fake
    try:
        comments = [Comment("reviewer", at(5), "Add an\n  expired-consent   scenario."), Comment("dev", at(6), "Check TX.")]
        out = []
        for request_id, outcome, cs in [("req_1", "pass", []), ("req_2", "fail", comments), ("req_3", "fail", []), (None, "pass", [])]:
            before = len(sent)
            returned = improvement.report_review(request_id, outcome, "QA-9", 2, cs)
            out.append({"request_id": request_id, "outcome": outcome, "ticket_key": "QA-9", "version": 2,
                        "comments": [comment_json(c) for c in cs], "returned": returned,
                        "feedback": sent[before] if len(sent) > before else None})
        return out
    finally:
        improvement._coolhand = original


def poller_cases():
    emails = []
    original = poller.send_email
    poller.send_email = lambda settings, to, subject, body: emails.append({"to": to, "subject": subject, "body": body})

    class Settings:
        techops_email = "techops@example.com"
    try:
        poller.alert(Settings, ["QA-1 (Generating): its claim expired: the run crashed or hung. Started a new run."],
                     ["QA-2 (Revising): 4 failed attempts in this status. No more runs will start; it needs manual attention."])
        poller.alert(Settings, ["QA-3 (Ready for Test Planning): no run had started after 16 min: a missed webhook? Started a new run."], [])
    finally:
        poller.send_email = original
    now = datetime.now(timezone.utc)
    return {"jql": poller.JQL, "alerts": emails,
            "ages": [{"seconds": s, "text": poller.age(now - timedelta(seconds=s))} for s in (5, 119, 120, 961)]}


def jira_time_cases():
    values = ["2026-10-21T14:31:09.552+0000", "2026-10-21T09:31:09.000-0500", "2026-01-02T03:04:05.006+0530"]
    return [{"text": v, "iso": parse_jira_time(v).isoformat(), "formatted": format_jira_time(parse_jira_time(v))} for v in values]


CASES_PATH = ROOT / "shared" / "parity" / "cases.json"


def build() -> dict:
    global run_cases_cache
    run_cases_cache = run_cases()
    reference = generate.reference_material()
    return {
        "_comment": "Generated by tests/parity/build_cases.py from the Python runtime. Don't edit by hand.",
        "reference_material": {"sha256": hashlib.sha256(reference.encode()).hexdigest(), "length": len(reference)},
        "metadata_block": llm.METADATA_BLOCK,
        "schemas": {"sections": llm.with_metadata(generate.SECTIONS_SCHEMA), "revision": llm.with_metadata(generate.REVISION_SCHEMA),
                    "critic": llm.with_metadata(generate.CRITIC_SCHEMA)},
        "review_rounds": round_cases(),
        "plan": plan_cases(),
        "runs": run_cases_cache,
        "announcements": announcement_cases(),
        "messages": {"missing_criteria": run.MISSING_CRITERIA_COMMENT, "no_feedback_v2": run.NO_FEEDBACK_COMMENT.format(version=2)},
        "webhooks": webhook_cases(),
        "feedback": feedback_cases(),
        "poller": poller_cases(),
        "jira_time": jira_time_cases(),
    }
