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


def test_fake_data_violations():
    plan = dict(GOOD, actors=GOOD["actors"].replace("test.patient.alpha@example.com", "jane@gmail.com")
                .replace("TEST-MBR-0001", "MBR-123456"))
    problems = [f.finding for f in structural_findings(plan, []) if f.check == "ST-6"]
    assert any("jane@gmail.com" in p for p in problems) and any("MBR-123456" in p for p in problems)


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
    markdown = assemble("QA-9", "Cancel a visit", 2, "2026-10-21 12:00 UTC", dict(GOOD, reviewer_notes="None"), blockers, minors)
    assert parse_plan(markdown) == GOOD
