"""The poller's decisions, against a real Postgres and a fake Linear client.

Which tickets it starts (old and unclaimed, or expired claims), which it
leaves alone (young, or claimed by a live run), and the cutoff alert.
"""

import uuid
from dataclasses import dataclass, field
from datetime import timedelta

import pytest

from app import coord
from app.linear_client import StatusChange, Ticket
from app.listener import poller
from app.listener.dispatch import Context

from test_claims import conn, test_db_url  # noqa: F401  (fixtures)


@dataclass
class FakeLinear:
    tickets: dict = field(default_factory=dict)      # key -> (Ticket, entered_at)
    transitions: list = field(default_factory=list)
    came_from: dict = field(default_factory=dict)  # key -> the status before the current one

    def add(self, key, status, age, assignee=None):
        ticket = Ticket(id=f"id-{key}", key=key, summary="s", description="d", status=status, assignee=assignee)
        self.tickets[key] = (ticket, coord.now() - age)
        return ticket

    def _find(self, ref):
        return next(v for k, v in self.tickets.items() if ref in (k, v[0].id))

    def search(self, states):
        return [t for t, _ in self.tickets.values() if t.status in states]

    def assign(self, key, user):
        ticket, entered = self._find(key)
        self.tickets[ticket.key] = (Ticket(**{**ticket.__dict__, "assignee": user}), entered)

    def get_ticket(self, ref):
        return self._find(ref)[0]

    def status_entered_at(self, ref):
        return self._find(ref)[1]

    def status_history(self, ref):
        ticket, entered = self._find(ref)
        came_from = self.came_from.get(ticket.key, "Generating")
        return [StatusChange(entered - timedelta(hours=1), None, "Backlog"), StatusChange(entered, came_from, ticket.status)]

    def transition(self, key, name):
        self.transitions.append((key, name))

    def username(self):
        return "qa-agent"

    def set_fields(self, key, values):
        pass


class Executor:
    def __init__(self):
        self.started = []

    def submit(self, fn, ctx, ticket, *args):
        if fn.__name__ == "report_review":   # reporting to Coolhand: record it, don't run it
            self.reported = getattr(self, "reported", []) + [(ticket.key, *args)]
        else:
            self.started.append(ticket.key)


@dataclass
class Settings:
    coord_db_url: str
    instance_id: str = "test"
    claim_expiry: timedelta = timedelta(minutes=15)
    state_age: timedelta = timedelta(minutes=15)
    failed_attempt_limit: int = 3
    techops_email: str = "techops@example.com"
    smtp_host: str = "localhost"
    smtp_port: int = 1          # nothing listens: alerts are logged as unsent
    sent: list = field(default_factory=list)


@pytest.fixture
def ctx(conn, test_db_url, monkeypatch):  # noqa: F811
    context = Context(settings=Settings(test_db_url), llm=None, executor=Executor())
    context._linear = FakeLinear()
    sent = []
    monkeypatch.setattr(poller, "send_email", lambda settings, to, subject, body: sent.append((to, subject, body)))
    context.sent = sent
    return context


def test_picks_up_old_unclaimed_tickets_and_leaves_young_ones(ctx):
    ctx.linear.add("QA-1", "Ready for Test Planning", timedelta(minutes=20))
    ctx.linear.add("QA-2", "Ready for Test Planning", timedelta(minutes=1))
    assert poller.poll_once(ctx) == {"swept": True, "picked_up": 1, "cut_off": 0}
    assert ctx.executor.started == ["QA-1"] and ctx.linear.transitions == [("QA-1", "Begin Generation")]
    [(to, subject, body)] = ctx.sent
    assert to == "techops@example.com" and "1 stuck" in subject and "QA-1" in body and "QA-2" not in body


def test_live_claim_is_left_alone_and_expired_claim_is_taken_over(conn, ctx):  # noqa: F811
    live = ctx.linear.add("QA-3", "Generating", timedelta(minutes=30))
    dead = ctx.linear.add("QA-4", "Generating", timedelta(minutes=30))
    for ticket in (live, dead):
        coord.claim(conn, ticket.id, ticket.key, uuid.uuid4(), "other", timedelta(minutes=15))
    conn.execute("UPDATE claims SET expires_at = now() - interval '1 minute' WHERE ticket_id = %s", (dead.id,))
    poller.poll_once(ctx)
    assert ctx.executor.started == ["QA-4"]
    assert coord.failures_since(conn, dead.id, coord.now() - timedelta(hours=1)) == 1
    assert "crashed or hung" in ctx.sent[0][2]


def test_cutoff_reported_once_and_no_run_started(conn, ctx):  # noqa: F811
    ticket = ctx.linear.add("QA-5", "Generating", timedelta(minutes=30))
    for _ in range(4):
        coord.record_failure(conn, ticket.id, ticket.key, uuid.uuid4(), "expired_claim")
    assert poller.poll_once(ctx)["cut_off"] == 1
    assert poller.poll_once(ctx)["cut_off"] == 0          # already reported for this window
    assert ctx.executor.started == [] and len(ctx.sent) == 1 and "manual attention" in ctx.sent[0][2]


def test_only_one_copy_sweeps_at_a_time(ctx, test_db_url):  # noqa: F811
    import psycopg
    with psycopg.connect(test_db_url) as other_copy:
        other_copy.execute("SELECT pg_advisory_xact_lock(%s)", (poller.POLL_LOCK,))
        assert poller.poll_once(ctx) == {"swept": False}


def test_a_revising_ticket_assigned_to_a_person_is_left_alone(ctx):
    from app.listener.dispatch import handle_change
    ctx.linear.add("QA-5", "Revising", timedelta(minutes=20), assignee="reviewer")
    assert handle_change(ctx, "QA-5", None, trigger="poller") == "assigned to a person"
    assert ctx.executor.started == []


def test_unassigned_or_agent_assigned_revising_tickets_are_picked_up(ctx):
    from app.listener.dispatch import handle_change
    ctx.linear.add("QA-6", "Revising", timedelta(minutes=20))
    ctx.linear.add("QA-7", "Revising", timedelta(minutes=20), assignee="qa-agent")
    assert handle_change(ctx, "QA-6", None).startswith("started")
    assert handle_change(ctx, "QA-7", None).startswith("started")


def test_a_person_assigned_outside_revising_doesnt_stop_generation(ctx):
    from app.listener.dispatch import handle_change
    ctx.linear.add("QA-8", "Ready for Test Planning", timedelta(minutes=20), assignee="reviewer")
    assert handle_change(ctx, "QA-8", None).startswith("started")


def test_poller_sweep_skips_revising_tickets_assigned_to_people(ctx):
    ctx.linear.add("QA-10", "Revising", timedelta(minutes=20), assignee="reviewer")
    ctx.linear.add("QA-11", "Revising", timedelta(minutes=20))
    poller.poll_once(ctx)
    assert ctx.executor.started == ["QA-11"]


def test_a_ticket_that_moved_on_before_the_claim_is_released(ctx):
    # Read while Generating; by the time the claim is won, the last run has moved it to In Review.
    from app.listener.dispatch import start_run
    stale = ctx.linear.add("QA-9", "Generating", timedelta(minutes=1))
    ctx.linear.add("QA-9", "In Review", timedelta(seconds=1))
    assert start_run(ctx, stale, "webhook") == "ticket changed; not starting"
    assert ctx.executor.started == []
    with ctx.connect() as conn:
        assert coord.claim_state(conn, stale.id) == "none"


def test_a_review_is_recorded_from_history_once_whichever_delivery_sees_it(ctx, conn):
    """Fail Review is read from the ticket's history, so a late or out-of-order delivery still records it, once."""
    from app.listener.dispatch import handle_change
    ticket = ctx.linear.add("QA-9", "Revising", timedelta(minutes=1))
    ctx.linear.came_from["QA-9"] = "In Review"
    run = uuid.uuid4()
    coord.claim(conn, ticket.id, "QA-9", run, "a", timedelta(minutes=15))
    coord.start_run(conn, run, ticket.id, "QA-9", "generate", "webhook", coord.now(), "a")
    coord.record_plan_version(conn, ticket.id, "QA-9", 1, run, "10009")
    coord.release(conn, ticket.id, run)
    # An unrelated delivery (say, an assignee change) arrives first, with no status change in its body.
    assert handle_change(ctx, "QA-9", None).startswith("started")
    assert handle_change(ctx, "QA-9", ("In Review", "Revising")) == "already claimed"
    rows = conn.execute("SELECT review_outcome FROM plan_versions WHERE ticket_id = %s", (ticket.id,)).fetchall()
    assert rows == [("fail",)]
    assert ctx.executor.reported == [("QA-9", 1, "fail")]   # Coolhand hears about it once


def test_fail_review_unassigns_the_story_once(ctx, conn):
    """Linear has no workflow rule for it, so recording the fail unassigns the story (Jira's post-function did)."""
    from app.listener.dispatch import handle_change
    ticket = ctx.linear.add("QA-12", "Revising", timedelta(minutes=1), assignee="reviewer")
    ctx.linear.came_from["QA-12"] = "In Review"
    run = uuid.uuid4()
    coord.claim(conn, ticket.id, "QA-12", run, "a", timedelta(minutes=15))
    coord.start_run(conn, run, ticket.id, "QA-12", "generate", "webhook", coord.now(), "a")
    coord.record_plan_version(conn, ticket.id, "QA-12", 1, run, "att-1")
    coord.release(conn, ticket.id, run)
    assert handle_change(ctx, "QA-12", None).startswith("started")   # unassigned, so the revise run starts
    assert ctx.linear.get_ticket("QA-12").assignee is None
    # A person who then takes the story keeps it: the fail is already recorded, so no second unassign.
    ctx.linear.assign("QA-12", "reviewer")
    with ctx.connect() as c:
        c.execute("DELETE FROM claims")
    assert handle_change(ctx, "QA-12", None) == "assigned to a person"
    assert ctx.linear.get_ticket("QA-12").assignee == "reviewer"
