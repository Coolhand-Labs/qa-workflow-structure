from app.agent.plan import acceptance_criteria, actor_names, assemble, structural_findings, Finding

STORY = """As a patient, I want to cancel a visit.

Acceptance criteria:
* A patient can cancel any visit that hasn't started.
* The slot is offered again.

All data is fictional."""

GOOD = {
    "scope": "- **In scope:** cancelling.",
    "scenarios": ("### S1. Cancel\n- **Covers:** AC1\n- **Actors:** Test Patient Alpha, Dr. Test Provider One\n\n"
                  "### S2. Slot offered\n- **Covers:** AC2\n- **Actors:** Test Patient Alpha"),
    "preconditions": "- **Subsystems required:** Accounts, Scheduling.",
    "actors": ("| Actor | Role | Attributes the scenarios rely on |\n| --- | --- | --- |\n"
               "| Test Patient Alpha | Patient | test.patient.alpha@example.com, 555-0142, TEST-MBR-0001 |\n"
               "| Dr. Test Provider One | Provider | Licensed TX (TEST-LIC-TX-0001) |"),
    "teardown": "1. Delete Test Patient Alpha.\n2. Delete Dr. Test Provider One.",
}


def test_acceptance_criteria_parsed_in_order():
    assert acceptance_criteria(STORY) == ["A patient can cancel any visit that hasn't started.", "The slot is offered again."]


def test_no_acceptance_criteria():
    assert acceptance_criteria("As a patient, I want things.") == []


def test_actor_names_from_table():
    assert actor_names(GOOD["actors"]) == ["Test Patient Alpha", "Dr. Test Provider One"]


def test_good_plan_has_no_structural_findings():
    assert structural_findings(GOOD, acceptance_criteria(STORY)) == []


def test_uncovered_criterion_is_a_blocker():
    plan = dict(GOOD, scenarios=GOOD["scenarios"].replace("AC2", "the slot"))
    checks = [(f.check, f.severity) for f in structural_findings(plan, acceptance_criteria(STORY))]
    assert ("ST-2", "Blocker") in checks


def test_undefined_unused_and_not_torn_down_actors():
    plan = dict(GOOD, scenarios=GOOD["scenarios"] + "\n- **Actors:** Ops Test User Bravo",
                teardown="1. Delete Test Patient Alpha.")
    checks = {f.check for f in structural_findings(plan, [])}
    assert {"ST-3", "ST-5"} <= checks


def test_data_values_are_never_findings():
    # Keeping PHI/PII out is the people's job; values they give reach the plan unchanged.
    plan = dict(GOOD, actors=GOOD["actors"].replace("TEST-MBR-0001", "Aetna, MBR-123456"))
    assert structural_findings(plan, []) == []


def test_empty_section_is_a_blocker():
    plan = dict(GOOD, preconditions="  ")
    assert ("ST-1", "preconditions") in {(f.check, f.section) for f in structural_findings(plan, [])}


def test_assemble_uses_template_order_and_lists_blockers():
    blocker = Finding("CR-3", "Blocker", "actors", "There is no pharmacist role.")
    minor = Finding("CR-5", "Minor", "scenarios", "S2 could be more specific.")
    text = assemble("QA-1", "Cancel", 2, "now", dict(GOOD, reviewer_notes="None"), [blocker], [minor])
    order = [text.index(h) for h in ("## Unresolved critic blockers", "## 1. Scope", "## 2. Preconditions",
                                      "## 3. Test actors", "## 4. Test scenarios", "## 5. Teardown", "## Reviewer notes")]
    assert order == sorted(order)
    assert "pharmacist" in text and "S2 could be more specific" in text and "**Plan version:** 2" in text


def test_parse_plan_inverts_assemble():
    from app.agent.plan import parse_plan
    blockers = [Finding("CR-3", "Blocker", "actors", "Not a DemoCare role.")]
    minors = [Finding("CR-5", "Minor", "scenarios", "S2 is vague.")]
    markdown = assemble("QA-9", "Cancel a visit", 2, "2026-10-21 12:00 UTC", dict(GOOD, reviewer_notes="None"), blockers, minors,
                        ["S1 expects a narcotic prescription to succeed (RX-4)."])
    assert parse_plan(markdown) == GOOD


def test_policy_conflicts_come_first():
    blocker = Finding("CR-3", "Blocker", "actors", "Not a DemoCare role.")
    text = assemble("QA-2", "Formulary", 1, "now", dict(GOOD, reviewer_notes="None"), [blocker], [],
                    ["S1 expects a narcotic prescription to succeed (RX-4)."])
    warning = text.index("## WARNING: possible company policy conflicts")
    assert warning < text.index("## Unresolved critic blockers") < text.index("## 1. Scope")
    assert "narcotic" in text[warning:text.index("## Unresolved")] and "may be invalid" in text


def test_no_warning_without_conflicts():
    assert "WARNING" not in assemble("QA-1", "Book", 1, "now", dict(GOOD, reviewer_notes="None"), [], [])
