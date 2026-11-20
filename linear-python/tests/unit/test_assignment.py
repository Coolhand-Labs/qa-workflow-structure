"""The agent assigns itself only to unassigned tickets, and hands them back unassigned."""

from app.agent.run import hand_back, take_assignment
from app.linear_client import Ticket


class FakeJira:
    def __init__(self, assignee=None, fail=False):
        self.assignee, self.fail, self.calls = assignee, fail, []

    def username(self):
        return "qa-agent"

    def get_ticket(self, key):
        return Ticket(id="1", key=key, summary="", description="", status="Generating", assignee=self.assignee)

    def assign(self, key, username):
        if self.fail:
            raise RuntimeError("no permission")
        self.calls.append(username)
        self.assignee = username


def ticket(assignee):
    return Ticket(id="1", key="QA-1", summary="", description="", status="Generating", assignee=assignee)


def test_unassigned_ticket_is_taken_and_handed_back():
    jira = FakeJira()
    take_assignment(jira, ticket(None))
    assert jira.assignee == "qa-agent"
    hand_back(jira, "QA-1")
    assert jira.assignee is None and jira.calls == ["qa-agent", None]


def test_a_person_who_is_assigned_stays_assigned():
    jira = FakeJira(assignee="reviewer")
    take_assignment(jira, ticket("reviewer"))
    hand_back(jira, "QA-1")
    assert jira.assignee == "reviewer" and jira.calls == []


def test_a_person_who_takes_the_ticket_during_the_run_keeps_it():
    jira = FakeJira()
    take_assignment(jira, ticket(None))
    jira.assignee = "reviewer"
    hand_back(jira, "QA-1")
    assert jira.assignee == "reviewer"


def test_left_assigned_by_a_crashed_run_is_still_handed_back():
    jira = FakeJira(assignee="qa-agent")
    take_assignment(jira, ticket("qa-agent"))
    hand_back(jira, "QA-1")
    assert jira.assignee is None and jira.calls == [None]


def test_assignment_errors_never_stop_a_run():
    jira = FakeJira(fail=True)
    take_assignment(jira, ticket(None))
    hand_back(jira, "QA-1")
