"""Turn a story into a checked test plan.

Stages (see "Agent design" in the plan):
  1. Gather context: the story, its acceptance criteria, and the generator
     material in generator/ (templates, compliance rules, criteria,
     examples, memory).
  2. Generate the sections in dependency order, or in revise mode, revise
     the current plan version from the review comments.
  3. Self-validate: deterministic structural checks, then a separate critic
     call. Blockers trigger a fix round that changes only flagged sections,
     bounded by an iteration cap and a time budget.
"""

import logging
import pathlib
import time
from dataclasses import dataclass, field

from app.agent import llm as llm_module
from app.agent.plan import GENERATION_ORDER, Finding, acceptance_criteria, structural_findings

log = logging.getLogger("agent.generate")

GENERATOR_DIR = pathlib.Path(__file__).resolve().parents[2] / "generator"
# A Flag never triggers a fix round (the story itself may ask for the
# conflict); it is shown at the very top of the plan for the reviewer.
CRITIC_SEVERITY = {"CR-1": "Blocker", "CR-2": "Blocker", "CR-3": "Blocker", "CR-4": "Minor", "CR-5": "Minor",
                   "CR-6": "Flag"}

SECTIONS_SCHEMA = {
    "type": "object",
    # Property order is the dependency order: each section feeds the next.
    "properties": {
        "scope": {"type": "string", "description": "Body of section 1, Scope (Markdown, no heading)."},
        "scenarios": {"type": "string", "description": "Body of section 4, Test scenarios: ### S<n> blocks."},
        "preconditions": {"type": "string", "description": "Body of section 2, Preconditions."},
        "actors": {"type": "string", "description": "Body of section 3: the actors table."},
        "teardown": {"type": "string", "description": "Body of section 5, Teardown: numbered steps."},
        "reviewer_notes": {"type": "string", "description": "Anything the reviewer should know, or 'None'."},
        "policy_conflicts": {
            "type": "array",
            "description": "Every place where the story, a review comment or this plan treats as allowed something "
                           "company policy (the compliance rules) forbids, for example prescribing a narcotic or a "
                           "patient seeing a provider not licensed in their current location state. One or two "
                           "sentences each, naming the rule. Empty if none. A scenario checking that DemoCare "
                           "refuses the forbidden thing is not a conflict.",
            "items": {"type": "string"},
        },
    },
    "required": ["scope", "scenarios", "preconditions", "actors", "teardown", "reviewer_notes", "policy_conflicts"],
    "additionalProperties": False,
}

REVISION_SCHEMA = {
    "type": "object",
    "properties": {
        **SECTIONS_SCHEMA["properties"],
        "responses": {
            "type": "array",
            "description": "One entry per review comment in this round.",
            "items": {
                "type": "object",
                "properties": {
                    "comment": {"type": "string", "description": "The comment's ID, e.g. R1."},
                    "response": {"type": "string", "description": "What changed for it, or why nothing did. One or two sentences."},
                },
                "required": ["comment", "response"],
                "additionalProperties": False,
            },
        },
    },
    "required": SECTIONS_SCHEMA["required"] + ["responses"],
    "additionalProperties": False,
}

CRITIC_SCHEMA = {
    "type": "object",
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "check": {"type": "string", "enum": list(CRITIC_SEVERITY)},
                    "section": {"type": "string", "enum": GENERATION_ORDER},
                    "finding": {"type": "string", "description": "What is wrong and what a fix needs, in one or two sentences."},
                },
                "required": ["check", "section", "finding"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["findings"],
    "additionalProperties": False,
}

GENERATOR_SYSTEM = """You write test plans for DemoCare, a fictional telemedicine platform. Each plan is for one Jira user story and will be read by a QA reviewer and run later by a tester.

Work from the reference material that follows: the test plan template, the test actor rules, the telemedicine compliance rules, the critic checklist your plan will be judged against, example plans that show what good looks like, and system knowledge about DemoCare. Facts about DemoCare come from that material and from the story and its review comments; if none of them describe something, it doesn't exist in DemoCare.

Values the story or a reviewer gives, such as an insurance carrier name or a member ID, go into the plan exactly as given. Never replace, rename or remove them. Keeping personal data out of tickets is the people's job, not yours.
Write the sections in this order, because each one feeds the next: Scope, then Scenarios, then Preconditions, then Test actors and data, then Teardown.
- Scope decides everything else. Name the compliance areas the story touches, and only those; a story that doesn't touch an area gets no scenarios for it.
- Scenarios cover every acceptance criterion by its number (AC1, AC2, ...) on a **Covers:** line, and every in-scope compliance rule by its ID. Include negative and edge paths. List the actors each scenario uses on an **Actors:** line, using exactly the names from the actors table, separated by commas.
- Preconditions name the environment and every DemoCare subsystem the scenarios need.
- Test actors and data contains only actors the scenarios use, with only the attributes they rely on. Values you make up yourself follow the fake-data conventions.
- Teardown removes every actor and everything the scenarios created, naming each actor.

The compliance rules are DemoCare company policy. If the story, a review comment or your own plan treats as allowed something they forbid (for example a narcotic prescription, or a patient booking a provider who isn't licensed in their current location state), still write the plan, and list each conflict in policy_conflicts so the reviewer sees at once that the plan may be invalid. Scenarios that check DemoCare refuses the forbidden thing are good testing, not conflicts.

Return each section's body as Markdown without its heading."""

CRITIC_SYSTEM = """You review test plans for DemoCare, a fictional telemedicine platform, before a human reviewer sees them. You did not write the plan; judge it with fresh eyes.

Apply only the critic checks CR-1 to CR-6 from the critic checklist in the reference material. Structural completeness was already checked by code, so don't re-check it. Judge against the story, its acceptance criteria, its review comments, the compliance rules and DemoCare's system knowledge: an actor attribute, role or subsystem none of them describe doesn't exist.

Data values are not yours to judge. Never report a finding about a value the story or a reviewer gave, such as an insurance carrier name or a member ID, and never ask for one to be changed or removed.
Report only real problems, each tied to one check and the section that needs to change. If the plan is good, return no findings."""


@dataclass
class Revision:
    """Revise-mode input: the plan the reviewer read and what they said about it."""
    sections: dict
    version: int
    comments: list            # this round's review comments: the changes to make
    earlier_rounds: list = field(default_factory=list)   # feedback.Round objects, history only


@dataclass
class Result:
    sections: dict
    blockers: list[Finding] = field(default_factory=list)   # unresolved at the cap or time budget
    minors: list[Finding] = field(default_factory=list)
    iterations: int = 0
    missing_criteria: bool = False
    responses: list[dict] = field(default_factory=list)     # revise mode: {"comment": "R1", "response": ...}
    request_id: str | None = None   # the Claude call that last changed the sections; Coolhand feedback attaches here
    policy_conflicts: list[str] = field(default_factory=list)   # shown first in the plan and the Jira comment


def reference_material() -> str:
    """All of generator/, in a fixed order so the prompt cache stays valid."""
    parts = []
    for path in sorted(GENERATOR_DIR.rglob("*.md")):
        parts.append(f'<file path="generator/{path.relative_to(GENERATOR_DIR)}">\n{path.read_text().strip()}\n</file>')
    return "\n\n".join(parts)


REFERENCE_MATERIAL = reference_material()


def story_task(ticket, criteria) -> str:
    lines = [f"Story {ticket.key}: {ticket.summary}", "", ticket.description.strip() or "(no description)", ""]
    if criteria:
        lines += ["Acceptance criteria, numbered for your Covers lines:"] + [f"AC{n}: {c}" for n, c in enumerate(criteria, 1)]
    else:
        lines += ["This story has no acceptance criteria. Don't invent any: work from the story itself and the compliance rules."]
    return "\n".join(lines)


def plan_text(sections) -> str:
    return "\n\n".join(f'<section name="{name}">\n{sections[name]}\n</section>' for name in GENERATION_ORDER)


def comment_ids(comments) -> list[str]:
    return [f"R{n}" for n in range(1, len(comments) + 1)]


def revision_task(task, revision: Revision) -> str:
    lines = [task, "", f"You are revising plan version {revision.version}, which failed review. The current plan:", "",
             plan_text(revision.sections), "",
             "Review comments from this round. These are the changes to make:"]
    for cid, c in zip(comment_ids(revision.comments), revision.comments):
        lines.append(f'<comment id="{cid}" author="{c.author}">\n{c.body.strip()}\n</comment>')
    if revision.earlier_rounds:
        lines += ["", "Earlier review rounds, for history only. Don't undo a fix made for them; "
                      "where an earlier comment conflicts with a newer one, the newer one wins."]
        for n, round_ in enumerate(revision.earlier_rounds, 1):
            for c in round_.comments:
                lines.append(f'<earlier_comment round="{n}" author="{c.author}">\n{c.body.strip()}\n</earlier_comment>')
            for c in round_.responses:
                lines.append(f'<earlier_agent_reply round="{n}">\n{c.body.strip()}\n</earlier_agent_reply>')
    lines += ["", "Change what the comments require and anything that must change with it, so the sections stay "
                  "consistent. Return every other section exactly as it is. In responses, answer every comment "
                  "by its ID: what you changed, or why you didn't (for example, if it conflicts with a compliance rule)."]
    return "\n".join(lines)


def review_context(task, revision: Revision | None) -> str:
    """The story plus every review comment so far, for the critic and fix rounds in revise mode.

    Reviewers add requirements in comments (an insurer, a second patient), so
    a plan that follows them must not be judged against the story alone.
    """
    if revision is None:
        return task
    comments = [c for round_ in revision.earlier_rounds for c in round_.comments] + list(revision.comments)
    lines = [task, "", "Review comments on earlier versions of this plan. They are requirements just like the story:"]
    lines += [f'<review_comment author="{c.author}">\n{c.body.strip()}\n</review_comment>' for c in comments]
    return "\n".join(lines)


def ask(model, request) -> tuple[dict, str | None]:
    answer = model.complete(request)
    return answer, answer.pop("_request_id", None)


def generate_plan(ticket, model, max_iterations=3, time_budget_s=600, clock=time.monotonic,
                  revision: Revision | None = None) -> Result:
    started = clock()
    reference = REFERENCE_MATERIAL
    criteria = acceptance_criteria(ticket.description)
    task = story_task(ticket, criteria)

    responses = []
    if revision is None:
        sections, request_id = ask(model, llm_module.Request("generate", GENERATOR_SYSTEM, reference, task, SECTIONS_SCHEMA))
    else:
        answer, request_id = ask(model, llm_module.Request(
            "revise", GENERATOR_SYSTEM, reference, revision_task(task, revision), REVISION_SCHEMA))
        responses = answer.pop("responses")
        sections = answer
    check_task = review_context(task, revision)
    minors: list[Finding] = []
    for iteration in range(1, max_iterations + 1):
        blockers = structural_findings(sections, criteria)
        flags: list[Finding] = []
        if not blockers:
            critic, _ = ask(model, llm_module.Request(
                "critic", CRITIC_SYSTEM, reference, f"{check_task}\n\nThe plan to review:\n\n{plan_text(sections)}", CRITIC_SCHEMA))
            found = [Finding(f["check"], CRITIC_SEVERITY[f["check"]], f["section"], f["finding"]) for f in critic["findings"]]
            blockers = [f for f in found if f.severity == "Blocker"]
            minors = [f for f in found if f.severity == "Minor"]
            flags = [f for f in found if f.severity == "Flag"]
        log.info("self-check", extra={"fields": {"ticket": ticket.key, "iteration": iteration,
                                                 "blockers": len(blockers), "minors": len(minors)}})
        if not blockers:
            return result(sections, [], minors, flags, iteration, not criteria, responses, request_id)
        out_of_time = clock() - started > time_budget_s
        if iteration == max_iterations or out_of_time:
            log.warning("self-check limit reached with blockers", extra={"fields": {
                "ticket": ticket.key, "iteration": iteration, "out_of_time": out_of_time}})
            return result(sections, blockers, minors, flags, iteration, not criteria, responses, request_id)
        sections, request_id = fix_round(model, reference, check_task, sections, blockers)
    raise AssertionError("unreachable")


def result(sections, blockers, minors, flags, iteration, missing_criteria, responses, request_id) -> Result:
    """Both sources of policy conflicts go to the top: the writer's own and the critic's CR-6 flags."""
    sections = dict(sections)
    conflicts = [f"{c.strip()} (found by the plan writer)" for c in sections.pop("policy_conflicts", []) if c.strip()]
    conflicts += [f"{f.finding} (found by the critic, {f.section})" for f in flags]
    return Result(sections, blockers, minors, iteration, missing_criteria, responses, request_id,
                  list(dict.fromkeys(conflicts)))


def fix_round(model, reference, task, sections, blockers) -> tuple[dict, str | None]:
    """Ask for fixes, then keep every section nobody flagged exactly as it was."""
    flagged = {f.section for f in blockers}
    issues = "\n".join(f"- {f.check} in {f.section}: {f.finding}" for f in blockers)
    request = (f"{task}\n\nYour current plan:\n\n{plan_text(sections)}\n\n"
               f"These problems must be fixed:\n{issues}\n\n"
               f"Change only these sections: {', '.join(sorted(flagged))}. Return every section; "
               f"return the others exactly as they are.")
    fixed, request_id = ask(model, llm_module.Request("fix", GENERATOR_SYSTEM, reference, request, SECTIONS_SCHEMA))
    # The writer re-declares policy conflicts for the whole plan on every call.
    kept = {name: (fixed[name] if name in flagged else sections[name]) for name in sections}
    return dict(kept, policy_conflicts=fixed.get("policy_conflicts", [])), request_id
