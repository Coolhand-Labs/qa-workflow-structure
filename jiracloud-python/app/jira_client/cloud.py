"""Jira Cloud implementation of the Jira boundary.

The agent is an Atlassian service account. Its API token is scoped, and scoped
tokens only work through Atlassian's API gateway
(https://api.atlassian.com/ex/jira/<cloudId>), with Basic auth (the service
account's email and token). Standard library HTTP only.

What differs from Data Center (jira-python's DataCenterJira):
  - people are accountIds, never usernames;
  - search is /rest/api/3/search/jql, paginated by token;
  - status history is the paginated /changelog resource;
  - an attachment's content is a redirect to Atlassian's media service, which
    must not be sent our credentials.
Issues and comments stay on REST v2, which on Cloud still takes and returns
wiki-markup strings, so plans and comments read the same as in the other demos.
"""

import base64
import json
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime

from app.jira_client import Comment, StatusChange, Ticket


class JiraError(Exception):
    pass


def parse_jira_time(value: str) -> datetime:
    # Jira sends e.g. 2026-10-21T14:31:09.552+0000 (Cloud and Data Center alike)
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%f%z")


def format_jira_time(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03d}" + value.strftime("%z")


def gateway_url(cloud_id: str) -> str:
    return f"https://api.atlassian.com/ex/jira/{cloud_id}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class CloudJira:
    PAGE = 100

    def __init__(self, base_url: str, email: str, token: str, timeout: float = 60):
        self.base_url = base_url.rstrip("/")
        self.auth = "Basic " + base64.b64encode(f"{email}:{token}".encode()).decode()
        self.timeout = timeout
        self._field_ids: dict[str, str] | None = None
        self._account_id: str | None = None
        self._no_redirect = urllib.request.build_opener(_NoRedirect)

    # -- HTTP --------------------------------------------------------------

    def _request(self, method, path, body=None, data=None, headers=None, ok=(200, 201, 204)):
        all_headers = {"Authorization": self.auth, "Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode()
            all_headers["Content-Type"] = "application/json"
        all_headers.update(headers or {})
        req = urllib.request.Request(self.base_url + path, data=data, headers=all_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                text = resp.read().decode()
                status = resp.status
        except urllib.error.HTTPError as err:
            text, status = err.read().decode("utf-8", "replace"), err.code
        except (urllib.error.URLError, TimeoutError) as err:
            raise JiraError(f"{method} {path}: {err}") from err
        if status not in ok:
            raise JiraError(f"{method} {path} returned {status}: {text[:300]}")
        return json.loads(text) if text.strip() else None

    # -- Reads -------------------------------------------------------------

    def username(self) -> str:
        """The agent's own identity: its accountId (Cloud has no usernames).

        Named as in the other Jira demo, because the agent logic compares
        comment authors and assignees with it the same way.
        """
        if self._account_id is None:
            self._account_id = self._request("GET", "/rest/api/2/myself")["accountId"]
        return self._account_id

    def get_ticket(self, key_or_id: str) -> Ticket:
        issue = self._request("GET", f"/rest/api/2/issue/{key_or_id}?fields=summary,description,status,labels,assignee")
        fields = issue["fields"]
        return Ticket(id=issue["id"], key=issue["key"], summary=fields.get("summary") or "",
                      description=fields.get("description") or "", status=fields["status"]["name"],
                      labels=fields.get("labels") or [], assignee=(fields.get("assignee") or {}).get("accountId"))

    def status_history(self, key_or_id: str) -> list[StatusChange]:
        """Every status change, oldest first, starting with the ticket's creation.

        Read from Jira rather than tracked by the agent, so it stays correct
        when someone moves a ticket by hand.
        """
        issue = self._request("GET", f"/rest/api/2/issue/{key_or_id}?fields=status,created")
        histories, start = [], 0
        while True:
            page = self._request("GET", f"/rest/api/3/issue/{key_or_id}/changelog?startAt={start}&maxResults={self.PAGE}")
            values = page.get("values") or []
            histories.extend(values)
            start += len(values)
            if page.get("isLast", True) or not values:
                break
        histories.sort(key=lambda h: parse_jira_time(h["created"]))
        changes = [StatusChange(parse_jira_time(issue["fields"]["created"]), None, None)]
        for history in histories:
            for item in history["items"]:
                if item["field"] == "status":
                    changes.append(StatusChange(parse_jira_time(history["created"]), item["fromString"], item["toString"]))
        # The first entry stands for "created in this status".
        first_status = changes[1].from_status if len(changes) > 1 else issue["fields"]["status"]["name"]
        changes[0] = StatusChange(changes[0].at, None, first_status)
        return changes

    def status_entered_at(self, key_or_id: str) -> datetime:
        """When the ticket entered its current status (the start of its status window)."""
        return self.status_history(key_or_id)[-1].at

    def attachment(self, attachment_id: str) -> str:
        """An attachment's text. Jira answers with a redirect to its media service, whose URL
        carries its own short-lived token; our credentials stay with Jira."""
        req = urllib.request.Request(f"{self.base_url}/rest/api/2/attachment/content/{attachment_id}",
                                     headers={"Authorization": self.auth})
        try:
            try:
                with self._no_redirect.open(req, timeout=self.timeout) as resp:
                    return resp.read().decode()   # served directly
            except urllib.error.HTTPError as err:
                if err.code not in (301, 302, 303, 307, 308) or not err.headers.get("Location"):
                    raise JiraError(f"GET attachment {attachment_id} returned {err.code}") from err
                location = urllib.parse.urljoin(req.full_url, err.headers["Location"])
            with urllib.request.urlopen(location, timeout=self.timeout) as resp:
                return resp.read().decode()
        except (urllib.error.URLError, TimeoutError) as err:
            raise JiraError(f"GET attachment {attachment_id}: {err}") from err

    def comments(self, key_or_id: str) -> list[Comment]:
        out, start = [], 0
        while True:
            page = self._request("GET", f"/rest/api/2/issue/{key_or_id}/comment?startAt={start}&maxResults={self.PAGE}")
            batch = page.get("comments") or []
            out.extend(Comment(author=c["author"]["accountId"], created=parse_jira_time(c["created"]), body=c["body"],
                               author_name=c["author"].get("displayName"))
                       for c in batch)
            start += len(batch)
            if not batch or start >= page.get("total", 0):
                return out

    def search(self, jql: str, fields=("status",), limit=100) -> list[dict]:
        issues, token = [], None
        while len(issues) < limit:
            body = {"jql": jql, "fields": list(fields), "maxResults": min(self.PAGE, limit - len(issues))}
            if token:
                body["nextPageToken"] = token
            page = self._request("POST", "/rest/api/3/search/jql", body)
            issues.extend(page.get("issues") or [])
            token = page.get("nextPageToken")
            if page.get("isLast", True) or not token:
                break
        return issues

    # -- Writes ------------------------------------------------------------

    def add_comment(self, key_or_id: str, body: str) -> None:
        self._request("POST", f"/rest/api/2/issue/{key_or_id}/comment", {"body": body})

    def attach(self, key_or_id: str, filename: str, content: bytes) -> str:
        boundary = uuid.uuid4().hex
        payload = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
                   f"Content-Type: text/markdown\r\n\r\n").encode() + content + f"\r\n--{boundary}--\r\n".encode()
        result = self._request("POST", f"/rest/api/2/issue/{key_or_id}/attachments", data=payload,
                               headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                                        "X-Atlassian-Token": "no-check"})
        return str(result[0]["id"])

    def set_fields(self, key_or_id: str, values: dict) -> None:
        """Set custom fields by name, e.g. {"test_plan_version": 2}."""
        ids = self._custom_field_ids()
        fields = {ids[name]: (format_jira_time(v) if isinstance(v, datetime) else v) for name, v in values.items()}
        self._request("PUT", f"/rest/api/2/issue/{key_or_id}", {"fields": fields})

    def assign(self, key_or_id: str, account_id: str | None) -> None:
        """Assign the ticket to an account, or unassign it with None."""
        self._request("PUT", f"/rest/api/2/issue/{key_or_id}/assignee", {"accountId": account_id})

    def transition(self, key_or_id: str, name: str) -> None:
        available = self._request("GET", f"/rest/api/2/issue/{key_or_id}/transitions")["transitions"]
        match = next((t for t in available if t["name"] == name), None)
        if match is None:
            raise JiraError(f"{key_or_id}: transition {name!r} isn't available "
                            f"(available: {[t['name'] for t in available]})")
        self._request("POST", f"/rest/api/2/issue/{key_or_id}/transitions", {"transition": {"id": match["id"]}})

    def _custom_field_ids(self) -> dict[str, str]:
        if self._field_ids is None:
            self._field_ids = {f["name"]: f["id"] for f in self._request("GET", "/rest/api/2/field") if f.get("custom")}
        return self._field_ids
