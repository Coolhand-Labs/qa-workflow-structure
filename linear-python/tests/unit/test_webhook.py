"""Linear webhook signatures, freshness and parsing."""

import hashlib
import hmac
import json
import time

from app.listener.webhook import fresh, parse_event, signature_valid

SECRET = b"webhook-secret"


def sign(body: bytes, secret: bytes = SECRET) -> str:
    return hmac.new(secret, body, hashlib.sha256).hexdigest()


def delivery(**overrides) -> bytes:
    payload = {
        "action": "update", "type": "Issue", "webhookTimestamp": int(time.time() * 1000),
        "actor": {"id": "user-reviewer", "type": "user", "name": "Rae Reviewer"},
        "data": {"id": "issue-uuid-1", "identifier": "QATP-7", "title": "A story", "stateId": "state-ready",
                 "state": {"id": "state-ready", "name": "Ready for Test Planning", "type": "unstarted"},
                 "assigneeId": None},
        "updatedFrom": {"stateId": "state-backlog", "updatedAt": "2026-11-20T15:00:00.000Z"},
    }
    payload.update(overrides)
    return json.dumps(payload).encode()


def test_signature_is_the_plain_hex_hmac_of_the_raw_body():
    body = delivery()
    assert signature_valid(SECRET, body, sign(body))
    assert signature_valid(SECRET, body, sign(body).upper())


def test_missing_or_wrong_signatures_are_rejected():
    body = delivery()
    assert not signature_valid(SECRET, body, None)
    assert not signature_valid(SECRET, body, "")
    assert not signature_valid(SECRET, body, sign(body, b"other-secret"))
    assert not signature_valid(SECRET, body, "sha256=" + sign(body))   # Jira's format isn't Linear's
    assert not signature_valid(SECRET, body + b" ", sign(body))


def test_deliveries_older_than_a_minute_are_stale():
    now = time.time() * 1000
    assert fresh(delivery(webhookTimestamp=now - 30_000), now)
    assert not fresh(delivery(webhookTimestamp=now - 61_000), now)
    assert not fresh(delivery(webhookTimestamp=now + 61_000), now)
    assert not fresh(json.dumps({"type": "Issue"}).encode(), now)


def test_a_state_change_is_parsed():
    event = parse_event(delivery())
    assert event.event == "Issue:update" and event.ticket_id == "issue-uuid-1" and event.ticket_key == "QATP-7"
    assert event.status == "Ready for Test Planning"
    assert event.status_change == ("state-backlog", "Ready for Test Planning")
    assert event.actor == "user-reviewer" and event.team_key == "QATP"
    assert not event.assignee_changed and not event.created


def test_an_edit_that_isnt_a_state_or_assignee_change_means_nothing():
    event = parse_event(delivery(updatedFrom={"title": "Old title"}))
    assert event.status_change is None and not event.assignee_changed


def test_an_assignee_change_is_noticed():
    event = parse_event(delivery(updatedFrom={"assigneeId": "user-reviewer"}))
    assert event.assignee_changed and event.status_change is None


def test_a_new_issue_is_noticed():
    event = parse_event(delivery(action="create", updatedFrom=None))
    assert event.created and event.status_change is None


def test_other_resource_types_carry_no_ticket():
    event = parse_event(delivery(type="Comment", data={"id": "comment-1", "body": "hi", "issueId": "issue-uuid-1"}))
    assert event.ticket_id is None and event.ticket_key is None
