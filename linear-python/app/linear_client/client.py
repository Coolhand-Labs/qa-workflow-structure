"""Linear implementation of the ticketing boundary (GraphQL API).

The agent is a Linear OAuth app acting as itself (actor=app): it gets a
token with the client-credentials grant, so its comments, uploads and state
changes show under the app's name. Standard library HTTP only.

Linear won't make an app an issue's assignee ("App user not valid"). With
the app:assignable scope it can be the issue's delegate instead, Linear's
way of showing an agent working on an issue while the assignee stays a
person. So the agent "assigns itself" by becoming the delegate, and a
ticket's assignee, as the rest of the system sees it, is the person
assigned or else the delegate.

Linear has no transitions and no custom fields, so:
  - the workflow's verbs (Begin Generation, Submit for Review, ...) are a
    table of allowed from-states and a target state (TRANSITIONS);
  - the fields jira-python mirrors onto the ticket live in the metadata of
    one "Test planning agent" attachment per issue, with the important ones
    in its subtitle.
"""

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from app.linear_client import Comment, StatusChange, Ticket

API_URL = "https://api.linear.app/graphql"
TOKEN_URL = "https://api.linear.app/oauth/token"
SCOPE = "read,write,app:assignable"   # app:assignable: the app can be an issue's delegate
MIRROR_TITLE = "Test planning agent"
MIRROR_URL = "https://linear-python.example.com/agent/{issue_id}"

READY, GENERATING, IN_REVIEW, REVISING, PASSED = (
    "Ready for Test Planning", "Generating", "In Review", "Revising", "Ready for Development")

# Each verb is a change of state, allowed only from the listed states (Linear itself lets
# anyone move an issue anywhere; see "Linear + Python demo" in the plan).
TRANSITIONS = {
    "Start Test Planning": ({"Backlog"}, READY),
    "Begin Generation": ({READY}, GENERATING),
    "Submit for Review": ({GENERATING}, IN_REVIEW),
    "Pass Review": ({IN_REVIEW}, PASSED),
    "Fail Review": ({IN_REVIEW}, REVISING),
    "Resubmit for Review": ({REVISING}, IN_REVIEW),
}


class LinearError(Exception):
    pass


def parse_time(value: str) -> datetime:
    # Linear sends ISO 8601 in UTC, e.g. 2026-11-20T15:04:05.123Z
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _value(v):
    return v.astimezone(timezone.utc).isoformat() if isinstance(v, datetime) else v


def _assignee(issue: dict) -> str | None:
    """The person assigned, or else the delegate (the agent, while it works on the ticket)."""
    return (issue.get("assignee") or issue.get("delegate") or {}).get("id")


def mirror_subtitle(meta: dict) -> str:
    """The mirror attachment's one-line summary, e.g. "Plan v2 · 1 failed attempt · blockers unresolved"."""
    parts = []
    if meta.get("test_plan_version"):
        parts.append(f"Plan v{meta['test_plan_version']}")
    failures = int(meta.get("failed_attempt_count") or 0)
    if failures:
        parts.append(f"{failures} failed attempt{'s' if failures != 1 else ''}")
    if str(meta.get("critic_blockers_unresolved")) == "true":
        parts.append("blockers unresolved")
    if meta.get("agent_started_at") and not meta.get("test_plan_version") and not meta.get("agent_finished_at"):
        parts.append("generating")
    return " · ".join(parts) or "No plan yet"


class LinearClient:
    def __init__(self, team_key: str, client_id: str = "", client_secret: str = "", token: str = "",
                 api_url: str = API_URL, token_url: str = TOKEN_URL, timeout: float = 60):
        self.team_key = team_key
        self.client_id, self.client_secret = client_id, client_secret
        self.api_url, self.token_url, self.timeout = api_url, token_url, timeout
        self._token, self._token_expires = token, (float("inf") if token else 0.0)
        self._lock = threading.Lock()
        self._viewer: str | None = None
        self._team: dict | None = None
        self._links: dict[str, str] = {}

    # -- HTTP --------------------------------------------------------------

    def _fetch_token(self) -> None:
        body = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": self.client_id,
                                       "client_secret": self.client_secret, "scope": SCOPE}).encode()
        req = urllib.request.Request(self.token_url, data=body, method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.load(resp)
        except urllib.error.HTTPError as err:
            raise LinearError(f"client-credentials token: {err.code} {err.read().decode('utf-8', 'replace')[:300]}") from err
        except (urllib.error.URLError, TimeoutError) as err:
            raise LinearError(f"client-credentials token: {err}") from err
        self._token = data["access_token"]
        # Tokens last 30 days; renew a day early.
        self._token_expires = time.time() + float(data.get("expires_in", 30 * 86400)) - 86400

    def token(self) -> str:
        with self._lock:
            if not self._token or time.time() >= self._token_expires:
                self._fetch_token()
            return self._token

    def query(self, document: str, variables: dict | None = None, _retried=False) -> dict:
        payload = json.dumps({"query": document, "variables": variables or {}}).encode()
        for attempt in range(4):
            req = urllib.request.Request(self.api_url, data=payload, method="POST", headers={
                "Authorization": f"Bearer {self.token()}", "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    data = json.load(resp)
                break
            except urllib.error.HTTPError as err:
                text = err.read().decode("utf-8", "replace")
                if err.code == 401 and not _retried and self.client_id:
                    self._token_expires = 0   # revoked or expired early: get a new one, once
                    return self.query(document, variables, _retried=True)
                if err.code in (429, 500, 502, 503, 504) and attempt < 3:
                    time.sleep(min(float(err.headers.get("Retry-After") or 2 ** attempt), 30))
                    continue
                raise LinearError(f"Linear API returned {err.code}: {text[:300]}") from err
            except (urllib.error.URLError, TimeoutError) as err:
                if attempt < 3:
                    time.sleep(2 ** attempt)
                    continue
                raise LinearError(f"Linear API: {err}") from err
        if data.get("errors"):
            raise LinearError("; ".join(e.get("message", str(e)) for e in data["errors"]))
        return data["data"]

    # -- Team and states ---------------------------------------------------

    def team(self) -> dict:
        """The demo's team: id and its states by name (cached; refreshed when a name is missing)."""
        if self._team is None:
            teams = self.query("""query($key: String!) { teams(filter: {key: {eq: $key}}) {
                nodes { id key states(first: 100) { nodes { id name type } } } } }""", {"key": self.team_key})
            nodes = teams["teams"]["nodes"]
            if not nodes:
                raise LinearError(f"team {self.team_key} not found (or the agent app can't see it)")
            node = nodes[0]
            self._team = {"id": node["id"], "states": {s["name"]: s["id"] for s in node["states"]["nodes"]}}
        return self._team

    def state_id(self, name: str) -> str:
        if name not in self.team()["states"]:
            self._team = None
        try:
            return self.team()["states"][name]
        except KeyError:
            raise LinearError(f"team {self.team_key} has no state {name!r}") from None

    def state_name(self, state_id: str) -> str | None:
        for refresh in (False, True):
            if refresh:
                self._team = None
            for name, sid in self.team()["states"].items():
                if sid == state_id:
                    return name
        return None

    # -- Reads -------------------------------------------------------------

    def username(self) -> str:
        """The agent's own user id (the app user), compared with assignees, comment authors and actors."""
        if self._viewer is None:
            self._viewer = self.query("query { viewer { id } }")["viewer"]["id"]
        return self._viewer

    def get_ticket(self, ref: str) -> Ticket:
        issue = self.query("""query($id: String!) { issue(id: $id) {
            id identifier title description state { name } labels { nodes { name } } assignee { id } delegate { id } } }""",
                           {"id": ref})["issue"]
        return Ticket(id=issue["id"], key=issue["identifier"], summary=issue["title"] or "",
                      description=issue.get("description") or "", status=issue["state"]["name"],
                      labels=[label["name"] for label in issue["labels"]["nodes"]],
                      assignee=_assignee(issue))

    def status_history(self, ref: str) -> list[StatusChange]:
        """Every state change, oldest first, starting with the ticket's creation.

        Read from Linear rather than tracked by the agent, so it stays correct
        when someone moves a ticket by hand. It comes from the issue's
        stateHistory (one span per state, to the millisecond), not its
        history feed: the feed merges changes one person makes close
        together and leaves out the creator's changes in the first minutes
        after creating an issue (seen Nov 24, 2026; see "Linear + Python
        demo" in the plan), which would hide a Start Test Planning or a
        Fail Review.
        """
        spans, after = [], None
        while True:
            issue = self.query("""query($id: String!, $after: String) { issue(id: $id) {
                stateHistory(first: 100, after: $after) {
                  nodes { startedAt state { name } }
                  pageInfo { hasNextPage endCursor } } } }""", {"id": ref, "after": after})["issue"]
            spans += [(parse_time(s["startedAt"]), s["state"]["name"]) for s in issue["stateHistory"]["nodes"]]
            page = issue["stateHistory"]["pageInfo"]
            if not page["hasNextPage"]:
                break
            after = page["endCursor"]
        spans.sort(key=lambda s: s[0])
        changes, previous = [], None
        for at, name in spans:
            changes.append(StatusChange(at, previous, name))
            previous = name
        return changes

    def status_entered_at(self, ref: str) -> datetime:
        """When the ticket entered its current state (the start of its status window)."""
        return self.status_history(ref)[-1].at

    def comments(self, ref: str) -> list[Comment]:
        comments, after = [], None
        while True:
            issue = self.query("""query($id: String!, $after: String) { issue(id: $id) {
                comments(first: 100, after: $after) {
                  nodes { createdAt body user { id displayName name } botActor { id name } }
                  pageInfo { hasNextPage endCursor } } } }""", {"id": ref, "after": after})["issue"]
            for c in issue["comments"]["nodes"]:
                user = c.get("user")
                if user:
                    author, name = user["id"], user.get("displayName") or user.get("name")
                else:
                    # Comments made by the app as itself: credited to the app user.
                    author, name = self.username(), (c.get("botActor") or {}).get("name")
                comments.append(Comment(author=author, created=parse_time(c["createdAt"]), body=c["body"] or "",
                                        author_name=name))
            page = issue["comments"]["pageInfo"]
            if not page["hasNextPage"]:
                break
            after = page["endCursor"]
        return sorted(comments, key=lambda c: c.created)

    def attachment_link(self, attachment_id: str) -> str:
        if attachment_id not in self._links:
            self._links[attachment_id] = self.query(
                "query($id: String!) { attachment(id: $id) { url } }", {"id": attachment_id})["attachment"]["url"]
        return self._links[attachment_id]

    def attachment(self, attachment_id: str) -> str:
        """The text of an uploaded plan. Linear's uploads are private: the download needs the token."""
        req = urllib.request.Request(self.attachment_link(attachment_id),
                                     headers={"Authorization": f"Bearer {self.token()}"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.read().decode()
        except (urllib.error.URLError, TimeoutError) as err:
            raise LinearError(f"download attachment {attachment_id}: {err}") from err

    def search(self, states, limit=100) -> list[Ticket]:
        """The team's issues in any of the given states, least recently updated first."""
        found = self.query("""query($key: String!, $states: [String!], $first: Int) {
            issues(first: $first, orderBy: updatedAt, filter: {team: {key: {eq: $key}}, state: {name: {in: $states}}}) {
              nodes { id identifier title state { name } assignee { id } delegate { id } } } }""",
                           {"key": self.team_key, "states": list(states), "first": limit})["issues"]["nodes"]
        return [Ticket(id=i["id"], key=i["identifier"], summary=i["title"] or "", description="",
                       status=i["state"]["name"], assignee=_assignee(i)) for i in found]

    # -- Writes ------------------------------------------------------------

    def add_comment(self, ref: str, body: str) -> None:
        self.query("mutation($input: CommentCreateInput!) { commentCreate(input: $input) { success } }",
                   {"input": {"issueId": ref, "body": body}})

    def attach(self, ref: str, filename: str, content: bytes) -> str:
        """Upload a file and attach it to the issue. Returns the attachment's id.

        Three steps: ask Linear for a signed upload URL, PUT the bytes there,
        then attach the file's asset URL to the issue.
        """
        upload = self.query("""mutation($type: String!, $name: String!, $size: Int!) {
            fileUpload(contentType: $type, filename: $name, size: $size) {
              uploadFile { uploadUrl assetUrl headers { key value } } } }""",
                            {"type": "text/markdown", "name": filename, "size": len(content)})["fileUpload"]["uploadFile"]
        headers = {h["key"]: h["value"] for h in upload["headers"]}
        headers.update({"Content-Type": "text/markdown", "Cache-Control": "public, max-age=31536000"})
        req = urllib.request.Request(upload["uploadUrl"], data=content, headers=headers, method="PUT")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout):
                pass
        except (urllib.error.URLError, TimeoutError) as err:
            raise LinearError(f"upload {filename}: {err}") from err
        created = self.query("""mutation($input: AttachmentCreateInput!) {
            attachmentCreate(input: $input) { attachment { id url } } }""",
                             {"input": {"issueId": ref, "url": upload["assetUrl"], "title": filename,
                                        "subtitle": "Test plan"}})["attachmentCreate"]["attachment"]
        self._links[created["id"]] = created["url"]
        return created["id"]

    def set_fields(self, ref: str, values: dict) -> None:
        """Mirror fields onto the issue, e.g. {"test_plan_version": 2}.

        Linear has no custom fields: the values go into the metadata of the
        issue's "Test planning agent" attachment (one per issue, at a fixed
        URL, so attachmentCreate updates it), merged with what is there.
        """
        ticket_id = self.get_ticket(ref).id
        url = MIRROR_URL.format(issue_id=ticket_id)
        found = self.query("""query($id: String!) { issue(id: $id) { attachments(first: 50) {
            nodes { url metadata } } } }""", {"id": ticket_id})["issue"]["attachments"]["nodes"]
        meta = next((dict(a.get("metadata") or {}) for a in found if a["url"] == url), {})
        meta.update({k: _value(v) for k, v in values.items()})
        self.query("""mutation($input: AttachmentCreateInput!) { attachmentCreate(input: $input) { success } }""",
                   {"input": {"issueId": ticket_id, "url": url, "title": MIRROR_TITLE,
                              "subtitle": mirror_subtitle(meta), "metadata": meta}})

    def fields(self, ref: str) -> dict:
        """The mirrored fields (for smoke tests and metrics)."""
        ticket_id = self.get_ticket(ref).id
        url = MIRROR_URL.format(issue_id=ticket_id)
        found = self.query("""query($id: String!) { issue(id: $id) { attachments(first: 50) {
            nodes { url metadata } } } }""", {"id": ticket_id})["issue"]["attachments"]["nodes"]
        return next((dict(a.get("metadata") or {}) for a in found if a["url"] == url), {})

    def assign(self, ref: str, user_id: str | None) -> None:
        """Assign the ticket to a person, or to the agent (as the delegate); None clears both."""
        if user_id is None:
            change = {"assigneeId": None, "delegateId": None}
        elif user_id == self.username():
            change = {"delegateId": user_id}
        else:
            change = {"assigneeId": user_id}
        self.query("mutation($id: String!, $input: IssueUpdateInput!) { issueUpdate(id: $id, input: $input) { success } }",
                   {"id": ref, "input": change})

    def transition(self, ref: str, verb: str) -> None:
        """Use one of the workflow's verbs: a change of state, only from the states it allows."""
        allowed_from, target = TRANSITIONS[verb]
        current = self.get_ticket(ref).status
        if current not in allowed_from:
            raise LinearError(f"{ref}: {verb!r} isn't available in {current!r} (only from {sorted(allowed_from)})")
        self.query("mutation($id: String!, $input: IssueUpdateInput!) { issueUpdate(id: $id, input: $input) { success } }",
                   {"id": ref, "input": {"stateId": self.state_id(target)}})
