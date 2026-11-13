import hashlib
import hmac
import json

from app.listener.webhook import parse_event, signature_valid

SECRET = b"test-secret"


def sign(body: bytes) -> str:
    return "sha256=" + hmac.new(SECRET, body, hashlib.sha256).hexdigest()


def test_valid_signature_accepted():
    body = b'{"webhookEvent": "jira:issue_updated"}'
    assert signature_valid(SECRET, body, sign(body))


def test_missing_signature_rejected():
    assert not signature_valid(SECRET, b"{}", None)
    assert not signature_valid(SECRET, b"{}", "")


def test_wrong_secret_rejected():
    body = b"{}"
    other = "sha256=" + hmac.new(b"other", body, hashlib.sha256).hexdigest()
    assert not signature_valid(SECRET, body, other)


def test_tampered_body_rejected():
    body = b'{"status": "Backlog"}'
    assert not signature_valid(SECRET, b'{"status": "Generating"}', sign(body))


def test_parse_status_change():
    body = json.dumps({
        "webhookEvent": "jira:issue_updated",
        "issue": {"id": "10001", "key": "QA-7", "fields": {"status": {"name": "Ready for Test Planning"}}},
        "changelog": {"items": [
            {"field": "labels", "fromString": "", "toString": "x"},
            {"field": "status", "fromString": "Backlog", "toString": "Ready for Test Planning"},
        ]},
    }).encode()
    event = parse_event(body)
    assert event.ticket_id == "10001"
    assert event.ticket_key == "QA-7"
    assert event.status == "Ready for Test Planning"
    assert event.status_change == ("Backlog", "Ready for Test Planning")


def test_parse_event_without_status_change():
    body = json.dumps({"webhookEvent": "jira:issue_created",
                       "issue": {"id": "1", "key": "QA-1", "fields": {"status": {"name": "Backlog"}}}}).encode()
    event = parse_event(body)
    assert event.status_change is None
    assert event.status == "Backlog"


def test_parse_assignee_change():
    body = json.dumps({"webhookEvent": "jira:issue_updated",
                       "issue": {"id": "1", "key": "QA-1", "fields": {"status": {"name": "Revising"}}},
                       "user": {"accountId": "557058:reviewer-0001", "displayName": "Demo Reviewer"},
                       "changelog": {"items": [{"field": "assignee", "fromString": "Demo Reviewer", "toString": None}]}}).encode()
    event = parse_event(body)
    assert event.assignee_changed and event.status_change is None and event.actor == "557058:reviewer-0001"


def test_parse_project_from_the_fields_or_the_key():
    """The webhook covers the whole site (no JQL filter), so the listener needs each issue's project."""
    with_field = json.dumps({"webhookEvent": "jira:issue_updated",
                             "issue": {"id": "1", "key": "KAN-4", "fields": {"project": {"key": "KAN"}}}}).encode()
    assert parse_event(with_field).project == "KAN"
    key_only = json.dumps({"webhookEvent": "jira:issue_created", "issue": {"id": "2", "key": "QATP-12", "fields": {}}}).encode()
    assert parse_event(key_only).project == "QATP"
    assert parse_event(json.dumps({"webhookEvent": "x"}).encode()).project is None
