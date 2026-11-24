"""The Linear client against a fake Linear: login, history, comments, transitions, mirrors, uploads."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs

import pytest

from app.linear_client import LinearClient, LinearError
from app.linear_client.client import MIRROR_TITLE, mirror_subtitle

STATES = [{"id": f"st-{n}", "name": n, "type": t} for n, t in [
    ("Backlog", "backlog"), ("Ready for Test Planning", "unstarted"), ("Generating", "started"),
    ("In Review", "started"), ("Revising", "started"), ("Ready for Development", "completed")]]


class FakeLinear:
    """Answers the GraphQL operations the client sends, keyed by the operation's first field."""

    def __init__(self):
        self.tokens_issued = 0
        self.reject_next_token = False
        self.requests = []          # (operation, variables, authorization)
        self.state = "Generating"
        self.assignee = None
        self.delegate = None
        self.attachments = []       # {"id", "url", "title", "subtitle", "metadata"}
        self.uploads = {}           # asset url -> bytes
        # Linear's issue stateHistory: one span per state, here split over two pages and out of order.
        self.history_pages = [
            [{"startedAt": "2026-11-20T10:05:00.000Z", "state": {"name": "Generating"}}],
            [{"startedAt": "2026-11-20T10:00:00.000Z", "state": {"name": "Backlog"}},
             {"startedAt": "2026-11-20T10:01:00.000Z", "state": {"name": "Ready for Test Planning"}}],
        ]

    def answer(self, query, variables):
        op = query.split("{", 2)[1].split("(")[0].split("{")[0].strip()
        if op == "viewer":
            return {"viewer": {"id": "app-user"}}
        if op == "teams":
            return {"teams": {"nodes": [{"id": "team-1", "key": "QATP", "states": {"nodes": STATES}}]}}
        if op == "issue" and "stateHistory" in query:
            page = 0 if variables.get("after") is None else 1
            return {"issue": {"stateHistory": {"nodes": self.history_pages[page],
                                          "pageInfo": {"hasNextPage": page == 0, "endCursor": "c1"}}}}
        if op == "issue" and "comments" in query:
            return {"issue": {"comments": {"nodes": [
                {"createdAt": "2026-11-20T10:09:00.000Z", "body": "Plan attached.", "user": None,
                 "botActor": {"id": "b", "name": "QA test plan agent"}},
                {"createdAt": "2026-11-20T10:08:00.000Z", "body": "Add a TX case.",
                 "user": {"id": "user-rae", "displayName": "rae", "name": "Rae Reviewer"}, "botActor": None},
            ], "pageInfo": {"hasNextPage": False, "endCursor": None}}}}
        if op == "issue" and "attachments" in query:
            return {"issue": {"attachments": {"nodes": [{"url": a["url"], "metadata": a["metadata"]}
                                                        for a in self.attachments]}}}
        if op == "issue":
            return {"issue": {"id": "issue-1", "identifier": "QATP-1", "title": "A story", "description": "d",
                              "state": {"name": self.state}, "labels": {"nodes": [{"name": "demo-sample"}]},
                              "assignee": {"id": self.assignee} if self.assignee else None,
                              "delegate": {"id": self.delegate} if self.delegate else None}}
        if op == "issues":
            return {"issues": {"nodes": [{"id": "issue-1", "identifier": "QATP-1", "title": "A story",
                                          "state": {"name": self.state}, "assignee": None}]}}
        if op == "issueUpdate":
            data = variables["input"]
            if "stateId" in data:
                self.state = next(s["name"] for s in STATES if s["id"] == data["stateId"])
            if "assigneeId" in data:
                if data["assigneeId"] == "app-user":
                    raise AssertionError("Linear refuses an app as assignee (App user not valid)")
                self.assignee = data["assigneeId"]
            if "delegateId" in data:
                self.delegate = data["delegateId"]
            return {"issueUpdate": {"success": True}}
        if op == "commentCreate":
            return {"commentCreate": {"success": True}}
        if op == "fileUpload":
            n = len(self.uploads) + 1
            return {"fileUpload": {"uploadFile": {"uploadUrl": f"{self.base}/upload/{n}",
                                                  "assetUrl": f"{self.base}/asset/{n}",
                                                  "headers": [{"key": "x-goog-meta-test", "value": "1"}]}}}
        if op == "attachmentCreate":
            data = variables["input"]
            existing = next((a for a in self.attachments if a["url"] == data["url"]), None)
            if existing:
                existing.update(data)
            else:
                existing = dict(data, id=f"att-{len(self.attachments) + 1}")
                self.attachments.append(existing)
            return {"attachmentCreate": {"success": True, "attachment": {"id": existing["id"], "url": existing["url"]}}}
        if op == "attachment":
            return {"attachment": {"url": next(a["url"] for a in self.attachments if a["id"] == variables["id"])}}
        raise AssertionError(f"unexpected operation {op}: {query}")


@pytest.fixture
def fake():
    linear = FakeLinear()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            if self.path == "/oauth/token":
                form = parse_qs(body.decode())
                assert form["grant_type"] == ["client_credentials"] and form["client_id"] == ["cid"]
                linear.tokens_issued += 1
                return self._send(200, {"access_token": f"token-{linear.tokens_issued}", "expires_in": 2592000})
            auth = self.headers.get("Authorization")
            if linear.reject_next_token:
                linear.reject_next_token = False
                return self._send(401, {"errors": [{"message": "Authentication required"}]})
            req = json.loads(body)
            linear.requests.append((req["query"], req["variables"], auth))
            self._send(200, {"data": linear.answer(req["query"], req["variables"])})

        def do_PUT(self):
            n = self.path.rsplit("/", 1)[1]
            assert self.headers["x-goog-meta-test"] == "1" and self.headers["Content-Type"] == "text/markdown"
            linear.uploads[f"{linear.base}/asset/{n}"] = self.rfile.read(int(self.headers["Content-Length"]))
            self._send(200, b"", "text/plain")

        def do_GET(self):
            if self.headers.get("Authorization") != f"Bearer token-{linear.tokens_issued}":
                return self._send(401, b"no", "text/plain")
            self._send(200, linear.uploads[linear.base + self.path], "text/markdown")

    server = HTTPServer(("127.0.0.1", 0), Handler)
    linear.base = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield linear
    server.shutdown()


def client(fake):
    return LinearClient("QATP", "cid", "secret", api_url=fake.base + "/graphql", token_url=fake.base + "/oauth/token")


def test_logs_in_as_the_app_with_client_credentials(fake):
    c = client(fake)
    assert c.username() == "app-user"
    assert fake.tokens_issued == 1 and fake.requests[0][2] == "Bearer token-1"


def test_a_rejected_token_is_replaced_once(fake):
    c = client(fake)
    c.username()
    fake.reject_next_token = True
    c.get_ticket("QATP-1")
    assert fake.tokens_issued == 2 and fake.requests[-1][2] == "Bearer token-2"


def test_ticket_fields(fake):
    fake.assignee = "user-rae"
    t = client(fake).get_ticket("QATP-1")
    assert (t.id, t.key, t.status, t.labels, t.assignee) == ("issue-1", "QATP-1", "Generating", ["demo-sample"], "user-rae")


def test_status_history_is_oldest_first_across_pages_and_starts_with_creation(fake):
    history = client(fake).status_history("QATP-1")
    assert [(h.from_status, h.to_status) for h in history] == [
        (None, "Backlog"), ("Backlog", "Ready for Test Planning"), ("Ready for Test Planning", "Generating")]
    assert history[-1].at.isoformat() == "2026-11-20T10:05:00+00:00"
    assert client(fake).status_entered_at("QATP-1") == history[-1].at


def test_the_apps_own_comments_are_credited_to_the_app_user(fake):
    comments = client(fake).comments("QATP-1")
    assert [(c.author, c.author_name) for c in comments] == [("user-rae", "rae"), ("app-user", "QA test plan agent")]


def test_a_verb_moves_the_ticket_only_from_its_allowed_states(fake):
    c = client(fake)
    c.transition("QATP-1", "Submit for Review")
    assert fake.state == "In Review"
    with pytest.raises(LinearError, match="isn't available"):
        c.transition("QATP-1", "Begin Generation")
    assert fake.state == "In Review"


def test_the_agent_assigns_itself_as_the_delegate_and_unassigns(fake):
    c = client(fake)
    c.assign("QATP-1", "app-user")
    assert (fake.assignee, fake.delegate) == (None, "app-user")
    assert c.get_ticket("QATP-1").assignee == "app-user"
    c.assign("QATP-1", None)
    assert (fake.assignee, fake.delegate) == (None, None)
    assert c.get_ticket("QATP-1").assignee is None


def test_a_person_is_assigned_as_assignee_and_wins_over_the_delegate(fake):
    c = client(fake)
    fake.delegate = "app-user"
    c.assign("QATP-1", "user-rae")
    assert (fake.assignee, fake.delegate) == ("user-rae", "app-user")
    assert c.get_ticket("QATP-1").assignee == "user-rae"


def test_search_returns_tickets_in_the_given_states(fake):
    found = client(fake).search(["Generating"])
    assert [(t.key, t.status) for t in found] == [("QATP-1", "Generating")]
    query, variables, _ = fake.requests[-1]
    assert variables == {"key": "QATP", "states": ["Generating"], "first": 100}


def test_fields_are_mirrored_into_one_attachment_and_merged(fake):
    from datetime import datetime, timezone
    c = client(fake)
    c.set_fields("QATP-1", {"agent_run_id": "run-1", "agent_started_at": datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc)})
    c.set_fields("QATP-1", {"test_plan_version": 2, "failed_attempt_count": 1})
    assert len(fake.attachments) == 1
    mirror = fake.attachments[0]
    assert mirror["title"] == MIRROR_TITLE and mirror["url"].endswith("/agent/issue-1")
    assert mirror["metadata"] == {"agent_run_id": "run-1", "agent_started_at": "2026-11-20T10:00:00+00:00",
                                  "test_plan_version": 2, "failed_attempt_count": 1}
    assert mirror["subtitle"] == "Plan v2 · 1 failed attempt"
    assert c.fields("QATP-1")["test_plan_version"] == 2


def test_mirror_subtitle():
    assert mirror_subtitle({}) == "No plan yet"
    assert mirror_subtitle({"agent_started_at": "x"}) == "generating"
    assert mirror_subtitle({"test_plan_version": 3, "failed_attempt_count": 2, "critic_blockers_unresolved": "true"}) \
        == "Plan v3 · 2 failed attempts · blockers unresolved"


def test_a_plan_is_uploaded_attached_and_read_back_with_the_token(fake):
    c = client(fake)
    attachment_id = c.attach("QATP-1", "test-plan-QATP-1-v1.md", b"# Plan\n")
    assert fake.attachments[0]["title"] == "test-plan-QATP-1-v1.md"
    assert c.attachment_link(attachment_id) == f"{fake.base}/asset/1"
    assert c.attachment(attachment_id) == "# Plan\n"


def test_status_history_keeps_every_span_even_quick_repeats(fake):
    # Linear's history feed merged these (one actor, seconds apart); stateHistory keeps each span.
    fake.history_pages = [[], [{"startedAt": f"2026-11-24T15:24:{s}.000Z", "state": {"name": n}} for s, n in [
        ("05", "Backlog"), ("07", "Ready for Test Planning"), ("08", "Generating"), ("12", "In Review"),
        ("13", "Revising"), ("14", "In Review")]]]
    history = client(fake).status_history("QATP-1")
    assert [(h.from_status, h.to_status) for h in history][-3:] == [
        ("Generating", "In Review"), ("In Review", "Revising"), ("Revising", "In Review")]
