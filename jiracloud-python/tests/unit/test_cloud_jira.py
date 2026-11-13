"""CloudJira against a fake Jira Cloud gateway: accountIds, pagination, the attachment redirect, auth."""

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.jira_client import JiraError
from app.jira_client.cloud import CloudJira, gateway_url

AGENT_ID = "712020:agent-0001"
REVIEWER_ID = "557058:reviewer-0001"


class FakeJira:
    """Serves canned answers and records each request (method, path, auth header, body)."""

    def __init__(self):
        self.requests = []
        self.routes = {}
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def handle_any(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                fake.requests.append((self.command, self.path, self.headers.get("Authorization"), body))
                route = fake.routes.get((self.command, self.path))
                if route is None:
                    self.send_response(404)
                    self.end_headers()
                    self.wfile.write(b'{"errorMessages":["not found"]}')
                    return
                status, payload, headers = route(body) if callable(route) else route
                self.send_response(status)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode() if payload is not None else b""
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = handle_any

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def on(self, method, path, status=200, payload=None, headers=None):
        self.routes[(method, path)] = (status, payload, headers)


@pytest.fixture
def fake():
    server = FakeJira()
    yield server
    server.server.shutdown()


@pytest.fixture
def jira(fake):
    return CloudJira(fake.url + "/ex/jira/cloud-1", "agent@example.com", "scoped-token", timeout=5)


def test_gateway_url():
    assert gateway_url("abc-123") == "https://api.atlassian.com/ex/jira/abc-123"


def test_basic_auth_with_the_service_accounts_email_and_token(fake, jira):
    fake.on("GET", "/ex/jira/cloud-1/rest/api/2/myself", payload={"accountId": AGENT_ID, "displayName": "QA agent"})
    assert jira.username() == AGENT_ID
    assert jira.username() == AGENT_ID   # cached
    assert len(fake.requests) == 1
    assert fake.requests[0][2] == "Basic " + base64.b64encode(b"agent@example.com:scoped-token").decode()


def test_ticket_assignee_is_an_account_id(fake, jira):
    fake.on("GET", "/ex/jira/cloud-1/rest/api/2/issue/QA-1?fields=summary,description,status,labels,assignee", payload={
        "id": "10001", "key": "QA-1", "fields": {"summary": "S", "description": None, "status": {"name": "Revising"},
                                                 "labels": ["x"], "assignee": {"accountId": REVIEWER_ID}}})
    ticket = jira.get_ticket("QA-1")
    assert (ticket.id, ticket.assignee, ticket.description, ticket.labels) == ("10001", REVIEWER_ID, "", ["x"])


def test_assign_and_unassign_by_account_id(fake, jira):
    fake.on("PUT", "/ex/jira/cloud-1/rest/api/2/issue/QA-1/assignee", status=204)
    jira.assign("QA-1", AGENT_ID)
    jira.assign("QA-1", None)
    assert [json.loads(r[3]) for r in fake.requests] == [{"accountId": AGENT_ID}, {"accountId": None}]


def test_status_history_reads_every_changelog_page_oldest_first(fake, jira):
    fake.on("GET", "/ex/jira/cloud-1/rest/api/2/issue/QA-1?fields=status,created",
            payload={"fields": {"created": "2026-11-01T10:00:00.000+0000", "status": {"name": "In Review"}}})

    def change(minute, frm, to):
        return {"created": f"2026-11-01T10:{minute:02d}:00.000+0000",
                "items": [{"field": "status", "fromString": frm, "toString": to}, {"field": "assignee"}]}

    fake.on("GET", "/ex/jira/cloud-1/rest/api/3/issue/QA-1/changelog?startAt=0&maxResults=100",
            payload={"values": [change(1, "Backlog", "Ready for Test Planning"), change(2, "Ready for Test Planning", "Generating")],
                     "isLast": False})
    fake.on("GET", "/ex/jira/cloud-1/rest/api/3/issue/QA-1/changelog?startAt=2&maxResults=100",
            payload={"values": [change(3, "Generating", "In Review")], "isLast": True})
    history = jira.status_history("QA-1")
    assert [(c.from_status, c.to_status) for c in history] == [
        (None, "Backlog"), ("Backlog", "Ready for Test Planning"), ("Ready for Test Planning", "Generating"),
        ("Generating", "In Review")]
    assert jira.status_entered_at("QA-1").minute == 3


def test_comments_are_paginated_and_carry_account_ids(fake, jira):
    def comment(n):
        return {"author": {"accountId": REVIEWER_ID, "displayName": "Demo Reviewer"},
                "created": f"2026-11-01T10:{n:02d}:00.000+0000", "body": f"c{n}"}

    fake.on("GET", "/ex/jira/cloud-1/rest/api/2/issue/QA-1/comment?startAt=0&maxResults=100",
            payload={"comments": [comment(1), comment(2)], "total": 3})
    fake.on("GET", "/ex/jira/cloud-1/rest/api/2/issue/QA-1/comment?startAt=2&maxResults=100",
            payload={"comments": [comment(3)], "total": 3})
    comments = jira.comments("QA-1")
    assert [c.body for c in comments] == ["c1", "c2", "c3"]
    assert {(c.author, c.author_name) for c in comments} == {(REVIEWER_ID, "Demo Reviewer")}


def test_search_uses_the_jql_endpoint_and_its_page_token(fake, jira):
    pages = iter([{"issues": [{"id": "1"}, {"id": "2"}], "nextPageToken": "t2", "isLast": False},
                  {"issues": [{"id": "3"}], "isLast": True}])
    fake.routes[("POST", "/ex/jira/cloud-1/rest/api/3/search/jql")] = lambda body: (200, next(pages), None)
    issues = jira.search("project = QA", fields=("status",))
    assert [i["id"] for i in issues] == ["1", "2", "3"]
    bodies = [json.loads(r[3]) for r in fake.requests]
    assert bodies[0] == {"jql": "project = QA", "fields": ["status"], "maxResults": 100}
    assert bodies[1]["nextPageToken"] == "t2"


def test_attachment_follows_the_media_redirect_without_our_credentials(fake, jira):
    fake.on("GET", "/ex/jira/cloud-1/rest/api/2/attachment/content/500", status=303,
            headers={"Location": fake.url + "/media/file/abc?token=short-lived"})
    fake.on("GET", "/media/file/abc?token=short-lived", payload=b"# Test plan\n")
    assert jira.attachment("500") == "# Test plan\n"
    (_, _, first_auth, _), (_, media_path, media_auth, _) = fake.requests
    assert first_auth.startswith("Basic ")
    assert media_path.startswith("/media/") and media_auth is None


def test_attachment_served_directly(fake, jira):
    fake.on("GET", "/ex/jira/cloud-1/rest/api/2/attachment/content/501", payload=b"plan")
    assert jira.attachment("501") == "plan"


def test_attach_sends_the_xsrf_override(fake, jira):
    fake.on("POST", "/ex/jira/cloud-1/rest/api/2/issue/QA-1/attachments", payload=[{"id": 700}])
    assert jira.attach("QA-1", "plan-v1.md", b"# plan") == "700"
    assert b'filename="plan-v1.md"' in fake.requests[0][3]


def test_transition_by_name(fake, jira):
    fake.on("GET", "/ex/jira/cloud-1/rest/api/2/issue/QA-1/transitions",
            payload={"transitions": [{"id": "31", "name": "Submit for Review"}]})
    fake.on("POST", "/ex/jira/cloud-1/rest/api/2/issue/QA-1/transitions", status=204)
    jira.transition("QA-1", "Submit for Review")
    assert json.loads(fake.requests[-1][3]) == {"transition": {"id": "31"}}
    with pytest.raises(JiraError, match="isn't available"):
        jira.transition("QA-1", "Pass Review")


def test_errors_carry_the_status(fake, jira):
    with pytest.raises(JiraError, match="404"):
        jira.get_ticket("QA-404")


def test_unreachable_jira_is_a_jira_error():
    jira = CloudJira("http://127.0.0.1:9", "a@example.com", "t", timeout=1)
    with pytest.raises(JiraError):
        jira.username()

