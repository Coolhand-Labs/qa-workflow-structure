"""What the agent sends Coolhand, with a fake coolhand module (nothing leaves the test)."""

import sys
import types
from datetime import datetime, timezone

import pytest

from app.agent import improvement
from app.linear_client import Comment


@pytest.fixture
def fake_coolhand(monkeypatch):
    sent = []
    module = types.SimpleNamespace(create_feedback=lambda feedback: sent.append(feedback) or {"id": 1},
                                   with_context=lambda **kw: ("context", kw))
    monkeypatch.setitem(sys.modules, "coolhand", module)
    monkeypatch.setenv("COOLHAND_API_KEY", "test-key")
    return sent


def test_off_without_a_key(monkeypatch):
    monkeypatch.delenv("COOLHAND_API_KEY", raising=False)
    assert improvement.report_review("req_1", "pass", "QA-1", 1) is False
    with improvement.call_context("generate"):
        pass


def test_pass_is_a_like_on_the_call_that_wrote_the_plan(fake_coolhand):
    assert improvement.report_review("req_1", "pass", "QA-1", 2)
    [feedback] = fake_coolhand
    assert feedback["llm_provider_unique_id"] == "req_1" and feedback["sentiment"] == "like"
    assert "plan version 2" in feedback["explanation"] and feedback["creator_type"] == "human"


def test_fail_carries_the_review_comments(fake_coolhand):
    now = datetime.now(timezone.utc)
    comments = [Comment("reviewer", now, "Add an expired-consent\nscenario."), Comment("dev", now, "Check TX too.")]
    improvement.report_review("req_2", "fail", "QA-1", 1, comments)
    [feedback] = fake_coolhand
    assert feedback["sentiment"] == "dislike"
    assert "- reviewer: Add an expired-consent scenario." in feedback["explanation"]
    assert "- dev: Check TX too." in feedback["explanation"]


def test_missing_request_id_is_not_reported(fake_coolhand):
    assert improvement.report_review(None, "pass", "QA-1", 1) is False and fake_coolhand == []


def test_calls_are_labelled_with_workload_and_call_type(fake_coolhand):
    _, labels = improvement.call_context("critic")
    assert labels["workload"]["key"] == "qa-test-plan-agent"
    assert labels["template"] == {"key": "qa-test-plan-agent/critic", "name": "critic"}


def test_errors_never_escape(monkeypatch, fake_coolhand):
    def boom(feedback):
        raise RuntimeError("network down")
    monkeypatch.setattr(sys.modules["coolhand"], "create_feedback", boom)
    assert improvement.report_review("req_1", "pass", "QA-1", 1) is False
