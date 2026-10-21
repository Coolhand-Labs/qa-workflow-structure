"""Turn a story into a checked test plan.

Stages (see "Agent design" in the plan):
  1. Gather context: the story, its acceptance criteria, and the generator
     material in generator/ (templates, compliance rules, criteria,
     examples, memory).
  2. Generate the sections in dependency order.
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
CRITIC_SEVERITY = {"CR-1": "Blocker", "CR-2": "Blocker", "CR-3": "Blocker", "CR-4": "Minor", "CR-5": "Minor"}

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
    },
    "required": ["scope", "scenarios", "preconditions", "actors", "teardown", "reviewer_notes"],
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

Work from the reference material that follows: the test plan template, the test actor rules, the telemedicine compliance rules, the critic checklist your plan will be judged against, example plans that show what good looks like, and system knowledge about DemoCare. Facts about DemoCare come only from that material; if something isn't described there, it doesn't exist in DemoCare.

Write the sections in this order, because each one feeds the next: Scope, then Scenarios, then Preconditions, then Test actors and data, then Teardown.
- Scope decides everything else. Name the compliance areas the story touches, and only those; a story that doesn't touch an area gets no scenarios for it.
- Scenarios cover every acceptance criterion by its number (AC1, AC2, ...) on a **Covers:** line, and every in-scope compliance rule by its ID. Include negative and edge paths. List the actors each scenario uses on an **Actors:** line, using exactly the names from the actors table, separated by commas.
- Preconditions name the environment and every DemoCare subsystem the scenarios need.
- Test actors and data contains only actors the scenarios use, with only the attributes they rely on, following the fake-data conventions exactly.
- Teardown removes every actor and everything the scenarios created, naming each actor.

Return each section's body as Markdown without its heading. All data is fictional; never use anything that looks like real personal data."""

CRITIC_SYSTEM = """You review test plans for DemoCare, a fictional telemedicine platform, before a human reviewer sees them. You did not write the plan; judge it with fresh eyes.

Apply only the critic checks CR-1 to CR-5 from the critic checklist in the reference material. Structural completeness was already checked by code, so don't re-check it. Judge against the story, its acceptance criteria, the compliance rules and DemoCare's system knowledge: an actor attribute, role or subsystem not described there doesn't exist.

Report only real problems, each tied to one check and the section that needs to change. If the plan is good, return no findings."""


@dataclass
class Result:
    sections: dict
    blockers: list[Finding] = field(default_factory=list)   # unresolved at the cap or time budget
    minors: list[Finding] = field(default_factory=list)
    iterations: int = 0
    missing_criteria: bool = False


def reference_material() -> str:
    """All of generator/, in a fixed order so the prompt cache stays valid."""
    parts = []
    for path in sorted(GENERATOR_DIR.rglob("*.md")):
        parts.append(f'<file path="generator/{path.relative_to(GENERATOR_DIR)}">\n{path.read_text().strip()}\n</file>')
    return "\n\n".join(parts)


def story_task(ticket, criteria) -> str:
    lines = [f"Story {ticket.key}: {ticket.summary}", "", ticket.description.strip() or "(no description)", ""]
    if criteria:
        lines += ["Acceptance criteria, numbered for your Covers lines:"] + [f"AC{n}: {c}" for n, c in enumerate(criteria, 1)]
    else:
        lines += ["This story has no acceptance criteria. Don't invent any: work from the story itself and the compliance rules."]
    return "\n".join(lines)


def plan_text(sections) -> str:
    return "\n\n".join(f'<section name="{name}">\n{sections[name]}\n</section>' for name in GENERATION_ORDER)


def generate_plan(ticket, model, max_iterations=3, time_budget_s=600, clock=time.monotonic) -> Result:
    started = clock()
    reference = reference_material()
    criteria = acceptance_criteria(ticket.description)
    task = story_task(ticket, criteria)

    sections = model.complete(llm_module.Request("generate", GENERATOR_SYSTEM, reference, task, SECTIONS_SCHEMA))
    minors: list[Finding] = []
    for iteration in range(1, max_iterations + 1):
        blockers = structural_findings(sections, criteria)
        if not blockers:
            critic = model.complete(llm_module.Request(
                "critic", CRITIC_SYSTEM, reference, f"{task}\n\nThe plan to review:\n\n{plan_text(sections)}", CRITIC_SCHEMA))
            found = [Finding(f["check"], CRITIC_SEVERITY[f["check"]], f["section"], f["finding"]) for f in critic["findings"]]
            blockers = [f for f in found if f.severity == "Blocker"]
            minors = [f for f in found if f.severity == "Minor"]
        log.info("self-check", extra={"fields": {"ticket": ticket.key, "iteration": iteration,
                                                 "blockers": len(blockers), "minors": len(minors)}})
        if not blockers:
            return Result(sections, [], minors, iteration, not criteria)
        out_of_time = clock() - started > time_budget_s
        if iteration == max_iterations or out_of_time:
            log.warning("self-check limit reached with blockers", extra={"fields": {
                "ticket": ticket.key, "iteration": iteration, "out_of_time": out_of_time}})
            return Result(sections, blockers, minors, iteration, not criteria)
        sections = fix_round(model, reference, task, sections, blockers)
    raise AssertionError("unreachable")


def fix_round(model, reference, task, sections, blockers) -> dict:
    """Ask for fixes, then keep every section nobody flagged exactly as it was."""
    flagged = {f.section for f in blockers}
    issues = "\n".join(f"- {f.check} in {f.section}: {f.finding}" for f in blockers)
    request = (f"{task}\n\nYour current plan:\n\n{plan_text(sections)}\n\n"
               f"These problems must be fixed:\n{issues}\n\n"
               f"Change only these sections: {', '.join(sorted(flagged))}. Return every section; "
               f"return the others exactly as they are.")
    fixed = model.complete(llm_module.Request("fix", GENERATOR_SYSTEM, reference, request, SECTIONS_SCHEMA))
    return {name: (fixed[name] if name in flagged else sections[name]) for name in sections}
