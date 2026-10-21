"""Test plan structure, deterministic checks, and assembly.

The agent generates sections in dependency order (Scope, Scenarios,
Preconditions, Actors and data, Teardown) and outputs them in the
template's reading order. Structural checks are plain code, not a model
call: objective and cheap. See generator/criteria/critic-checklist.md.
"""

import re
from dataclasses import dataclass

GENERATION_ORDER = ["scope", "scenarios", "preconditions", "actors", "teardown"]
TEMPLATE_ORDER = [
    ("scope", "1. Scope"),
    ("preconditions", "2. Preconditions"),
    ("actors", "3. Test actors and data"),
    ("scenarios", "4. Test scenarios"),
    ("teardown", "5. Teardown"),
]

# Fake-data conventions (generator/templates/test-actors.md).
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"\b\d{3}-\d{4}\b")
SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
IDENTIFIER = re.compile(r"\b(?:[A-Z]+-)*(?:MBR|LIC|NPI|DEA|RX)(?:-[A-Z]+)*-\d{3,}\b")


@dataclass(frozen=True)
class Finding:
    check: str        # e.g. ST-2 or CR-1
    severity: str     # "Blocker" or "Minor"
    section: str      # one of GENERATION_ORDER
    finding: str


def acceptance_criteria(description: str) -> list[str]:
    """Bullets under an "Acceptance criteria" heading, in order (AC1, AC2, ...)."""
    lines = description.splitlines()
    start = next((i for i, line in enumerate(lines) if re.match(r"\s*\**acceptance criteria\**\s*:?\s*$", line, re.I)), None)
    if start is None:
        return []
    criteria = []
    for line in lines[start + 1:]:
        bullet = re.match(r"\s*(?:[*\-•]|\d+[.)])\s+(.*)", line)
        if bullet:
            criteria.append(bullet.group(1).strip())
        elif line.strip() and criteria:
            break
    return criteria


def actor_names(actors_section: str) -> list[str]:
    names = []
    for line in actors_section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 2 and cells[0] and cells[0].lower() != "actor" and not set(cells[0]) <= set("-: "):
            names.append(cells[0].strip("* "))
    return names


def scenario_actor_mentions(scenarios: str, names: list[str]) -> set[str]:
    actor_lines = " ".join(re.findall(r"\*\*Actors:\*\*(.*)", scenarios))
    return {n for n in names if n in actor_lines}


def structural_findings(sections: dict, criteria: list[str]) -> list[Finding]:
    findings = []
    for name in GENERATION_ORDER:
        if not (sections.get(name) or "").strip():
            findings.append(Finding("ST-1", "Blocker", name, f"The {name} section is empty."))

    covers = " ".join(re.findall(r"\*\*Covers:\*\*(.*)", sections.get("scenarios", "")))
    for n, text in enumerate(criteria, start=1):
        if not re.search(rf"\bAC{n}\b", covers):
            findings.append(Finding("ST-2", "Blocker", "scenarios",
                                    f"AC{n} ({text}) isn't in any scenario's Covers line."))

    names = actor_names(sections.get("actors", ""))
    used = scenario_actor_mentions(sections.get("scenarios", ""), names)
    actor_lines = re.findall(r"\*\*Actors:\*\*(.*)", sections.get("scenarios", ""))
    for line in actor_lines:
        for mention in [m.strip(" .") for m in re.split(r",| and ", line) if m.strip(" .")]:
            if mention.lower() not in ("none", "-") and not any(mention == n for n in names):
                findings.append(Finding("ST-3", "Blocker", "actors",
                                        f"Scenario actor {mention!r} isn't defined in Test actors and data."))
    for name in names:
        if name not in used:
            findings.append(Finding("ST-4", "Blocker", "actors", f"Actor {name!r} isn't used by any scenario."))
        if name not in sections.get("teardown", ""):
            findings.append(Finding("ST-5", "Blocker", "teardown", f"Actor {name!r} isn't removed in Teardown."))

    for name in GENERATION_ORDER:
        for problem in fake_data_problems(sections.get(name) or ""):
            findings.append(Finding("ST-6", "Blocker", name, problem))
    return _dedupe(findings)


def fake_data_problems(text: str) -> list[str]:
    problems = [f"Email {e} isn't on example.com." for e in EMAIL.findall(text) if not e.endswith("@example.com")]
    problems += [f"Phone {p} is outside 555-0100 to 555-0199." for p in PHONE.findall(text)
                 if not re.fullmatch(r"555-01\d\d", p)]
    problems += ["Something looks like a social security number."] if SSN.search(text) else []
    problems += [f"Identifier {i} needs the TEST- prefix." for i in IDENTIFIER.findall(text) if not i.startswith("TEST-")]
    return problems


def _dedupe(findings):
    seen, out = set(), []
    for f in findings:
        if (f.check, f.finding) not in seen:
            seen.add((f.check, f.finding))
            out.append(f)
    return out


def assemble(ticket_key, summary, version, generated_at, sections, blockers, minors) -> str:
    out = [f"# Test plan: {ticket_key} {summary}", "",
           f"**Story:** {ticket_key} · **Plan version:** {version} · **Generated:** {generated_at}", ""]
    if blockers:
        out += ["## Unresolved critic blockers", "",
                "The self-check reached its limit with these blockers remaining. The reviewer decides whether they matter.", ""]
        out += [f"- **{f.check}** ({f.section}): {f.finding}" for f in blockers] + [""]
    for key, heading in TEMPLATE_ORDER:
        out += [f"## {heading}", "", sections[key].strip(), ""]
    notes = [f"- **{f.check}** ({f.section}): {f.finding}" for f in minors]
    extra = (sections.get("reviewer_notes") or "").strip()
    if extra and extra.lower() != "none":
        notes.append(extra)
    out += ["## Reviewer notes", "", "\n".join(notes) if notes else "None.", ""]
    return "\n".join(out)


def parse_plan(markdown: str) -> dict:
    """Split a posted plan back into its sections, the inverse of assemble().

    A revise run starts from the plan version the reviewer read, as stored
    in Jira. The Unresolved critic blockers and Reviewer notes sections are
    recomputed on every run, so they aren't returned.
    """
    headings = {f"## {heading}": key for key, heading in TEMPLATE_ORDER}
    sections, current, lines = {}, None, []
    for line in markdown.splitlines() + ["## end"]:
        if line.startswith("## "):
            if current:
                sections[current] = "\n".join(lines).strip()
            current, lines = headings.get(line.strip()), []
        elif current:
            lines.append(line)
    missing = [key for key in GENERATION_ORDER if key not in sections]
    if missing:
        raise ValueError(f"plan is missing sections: {', '.join(missing)}")
    return sections
