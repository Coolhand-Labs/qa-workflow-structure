from app.agent import generate
from app.agent.generate import generate_plan
from app.jira_client import Ticket

from test_plan import GOOD, STORY

TICKET = Ticket(id="1", key="QA-9", summary="Cancel a visit", description=STORY, status="Generating")


class ScriptedModel:
    """Returns queued answers per purpose and records every request."""

    def __init__(self, generate=None, fix=None, critic=None):
        self.answers = {"generate": list(generate or []), "fix": list(fix or []), "critic": list(critic or [])}
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        return self.answers[request.purpose].pop(0)


def plan(**changes):
    return dict(GOOD, reviewer_notes="None", **changes)


def blocker(section="actors"):
    return {"findings": [{"check": "CR-3", "section": section, "finding": "Not a DemoCare role."}]}


def test_clean_plan_in_one_iteration():
    model = ScriptedModel(generate=[plan()], critic=[{"findings": []}])
    result = generate_plan(TICKET, model)
    assert result.iterations == 1 and not result.blockers and not result.missing_criteria


def test_minor_findings_never_trigger_a_fix_round():
    model = ScriptedModel(generate=[plan()], critic=[{"findings": [{"check": "CR-5", "section": "scenarios", "finding": "vague"}]}])
    result = generate_plan(TICKET, model)
    assert result.iterations == 1 and len(result.minors) == 1
    assert [r.purpose for r in model.requests] == ["generate", "critic"]


def test_fix_round_changes_only_flagged_sections():
    fixed = plan(actors=GOOD["actors"], scope="CHANGED BY MODEL BUT NOT FLAGGED")
    model = ScriptedModel(generate=[plan()], fix=[fixed], critic=[blocker("actors"), {"findings": []}])
    result = generate_plan(TICKET, model)
    assert result.iterations == 2 and not result.blockers
    assert result.sections["scope"] == GOOD["scope"]


def test_iteration_cap_posts_with_blockers():
    model = ScriptedModel(generate=[plan()], fix=[plan(), plan()], critic=[blocker(), blocker(), blocker()])
    result = generate_plan(TICKET, model, max_iterations=3)
    assert result.iterations == 3 and [b.check for b in result.blockers] == ["CR-3"]
    assert [r.purpose for r in model.requests].count("fix") == 2


def test_time_budget_stops_before_another_round():
    ticks = iter([0, 700, 700, 700])
    model = ScriptedModel(generate=[plan()], critic=[blocker()])
    result = generate_plan(TICKET, model, time_budget_s=600, clock=lambda: next(ticks))
    assert result.iterations == 1 and result.blockers
    assert "fix" not in [r.purpose for r in model.requests]


def test_structural_failure_skips_critic_and_fixes():
    broken = plan(scenarios=GOOD["scenarios"].replace("AC2", "slot"))
    model = ScriptedModel(generate=[broken], fix=[plan()], critic=[{"findings": []}])
    result = generate_plan(TICKET, model)
    assert [r.purpose for r in model.requests] == ["generate", "fix", "critic"] and not result.blockers


def test_missing_criteria_flagged_and_not_invented():
    ticket = Ticket(id="2", key="QA-10", summary="Travel", description="As a patient I travel.", status="Generating")
    model = ScriptedModel(generate=[plan(scenarios=GOOD["scenarios"].replace("AC1", "story").replace("AC2", "story"))],
                          critic=[{"findings": []}])
    result = generate_plan(ticket, model)
    assert result.missing_criteria
    assert "no acceptance criteria" in model.requests[0].task


def test_reference_material_is_stable_and_complete():
    first, second = generate.reference_material(), generate.reference_material()
    assert first == second
    for name in ("test-plan.md", "test-actors.md", "telemedicine-rules.md", "critic-checklist.md",
                 "system-knowledge.md", "lessons.md", "example-reschedule-visit.md"):
        assert name in first


def revision(comments=("Add an expired-consent scenario.",)):
    from app.agent.generate import Revision
    from app.jira_client import Comment
    from datetime import datetime, timezone
    return Revision(dict(GOOD), 1, [Comment("reviewer", datetime.now(timezone.utc), body) for body in comments])


def revised(**changes):
    return dict(plan(**changes), responses=[{"comment": "R1", "response": "Added S3."}])


def test_revise_mode_sends_plan_and_comments_and_keeps_responses():
    model = ScriptedModel(critic=[{"findings": []}])
    model.answers["revise"] = [revised()]
    result = generate_plan(TICKET, model, revision=revision())
    request = model.requests[0]
    assert request.purpose == "revise" and "responses" in request.schema["properties"]
    assert '<comment id="R1" author="reviewer">' in request.task and "plan version 1" in request.task
    assert GOOD["actors"] in request.task
    assert result.responses == [{"comment": "R1", "response": "Added S3."}]
    assert "responses" not in result.sections


def test_revise_mode_runs_the_same_self_check():
    model = ScriptedModel(fix=[plan()], critic=[blocker(), {"findings": []}])
    model.answers["revise"] = [revised()]
    result = generate_plan(TICKET, model, revision=revision())
    assert [r.purpose for r in model.requests] == ["revise", "critic", "fix", "critic"] and not result.blockers


def test_critic_and_fix_rounds_see_the_review_comments():
    # A reviewer asking for an Aetna patient adds a requirement the story doesn't have.
    model = ScriptedModel(fix=[plan()], critic=[blocker(), {"findings": []}])
    model.answers["revise"] = [revised()]
    generate_plan(TICKET, model, revision=revision(("One patient needs Aetna insurance.",)))
    for request in model.requests[1:]:
        assert "One patient needs Aetna insurance." in request.task, request.purpose


def flag(finding="S1 expects a narcotic prescription to succeed (RX-4)."):
    return {"check": "CR-6", "section": "scenarios", "finding": finding}


def test_policy_conflicts_from_writer_and_critic_reach_the_result_without_a_fix_round():
    draft = plan(policy_conflicts=["The story asks for a narcotic prescription (RX-4)."])
    model = ScriptedModel(generate=[draft], critic=[{"findings": [flag()]}])
    result = generate_plan(TICKET, model)
    assert [r.purpose for r in model.requests] == ["generate", "critic"] and not result.blockers
    assert len(result.policy_conflicts) == 2 and all("RX-4" in c for c in result.policy_conflicts)
    assert "policy_conflicts" not in result.sections


def test_policy_conflicts_follow_the_final_plan():
    # The fix round's writer says the conflict is gone and the last critic agrees.
    draft = plan(policy_conflicts=["S1 books an unlicensed provider (LIC-1)."])
    model = ScriptedModel(generate=[draft], fix=[plan(policy_conflicts=[])],
                          critic=[{"findings": [flag("S1 books an unlicensed provider (LIC-1)."),
                                                blocker()["findings"][0]]}, {"findings": []}])
    result = generate_plan(TICKET, model)
    assert result.iterations == 2 and result.policy_conflicts == []


def test_announcement_leads_with_the_policy_warning():
    from app.agent.generate import Result
    from app.agent.run import announcement
    result = Result(dict(GOOD), policy_conflicts=["S1 expects a narcotic prescription to succeed (RX-4)."])
    text = announcement(1, "test-plan-QA-2-v1.md", result, None)
    assert text.startswith("*WARNING: this plan may be invalid.*") and "RX-4" in text
    assert "WARNING" not in announcement(1, "test-plan-QA-2-v1.md", Result(dict(GOOD)), None)


def test_generate_mode_checks_against_the_story_only():
    model = ScriptedModel(generate=[plan()], critic=[{"findings": []}])
    generate_plan(TICKET, model)
    assert "Review comments" not in model.requests[1].task


def with_id(answer, request_id):
    return dict(answer, _request_id=request_id)


def test_request_id_is_the_last_call_that_changed_the_sections():
    model = ScriptedModel(generate=[with_id(plan(), "req_gen")], fix=[with_id(plan(), "req_fix")],
                          critic=[with_id(blocker(), "req_c1"), with_id({"findings": []}, "req_c2")])
    result = generate_plan(TICKET, model)
    assert result.request_id == "req_fix" and "_request_id" not in result.sections


def test_request_id_without_fix_rounds_is_the_draft():
    model = ScriptedModel(generate=[with_id(plan(), "req_gen")], critic=[with_id({"findings": []}, "req_c1")])
    assert generate_plan(TICKET, model).request_id == "req_gen"


def test_cloud_comments_are_attributed_by_display_name_not_account_id():
    """Jira Cloud authors are accountIds; the model and the announcement get the person's name."""
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from app.agent.generate import Revision
    from app.agent.run import announcement
    from app.jira_client import Comment
    comment = Comment("712020:reviewer-0001", datetime.now(timezone.utc), "Add an expired-consent case.",
                      author_name="Demo Reviewer")
    revision = Revision(dict(GOOD), 1, [comment])
    assert 'author="Demo Reviewer"' in generate.revision_task("task", revision)
    result = SimpleNamespace(responses=[{"comment": "R1", "response": "Added S5."}], policy_conflicts=[], blockers=[])
    text = announcement(2, "plan-v2.md", result, revision)
    assert '* *Demo Reviewer:* "Add an expired-consent case."' in text and "712020:" not in text
