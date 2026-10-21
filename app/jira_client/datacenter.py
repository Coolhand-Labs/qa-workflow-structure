"""Jira Data Center implementation of the Jira boundary (REST API v2).

Authenticates as the agent's service account with its personal access
token. Standard library HTTP only.
"""

import json
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime

from app.jira_client import Comment, Ticket


class JiraError(Exception):
    pass


def parse_jira_time(value: str) -> datetime:
    # Jira DC sends e.g. 2026-10-21T14:31:09.552+0000
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%f%z")


def format_jira_time(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03d}" + value.strftime("%z")


class DataCenterJira:
    def __init__(self, base_url: str, token: str, timeout: float = 60):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self._field_ids: dict[str, str] | None = None
        self._username: str | None = None

    # -- HTTP --------------------------------------------------------------

    def _request(self, method, path, body=None, data=None, headers=None, ok=(200, 201, 204)):
        all_headers = {"Authorization": f"Bearer {self.token}", "X-Atlassian-Token": "no-check",
                       "Accept": "application/json"}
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
        if self._username is None:
            self._username = self._request("GET", "/rest/api/2/myself")["name"]
        return self._username

    def get_ticket(self, key_or_id: str) -> Ticket:
        issue = self._request("GET", f"/rest/api/2/issue/{key_or_id}?fields=summary,description,status,labels")
        fields = issue["fields"]
        return Ticket(id=issue["id"], key=issue["key"], summary=fields.get("summary") or "",
                      description=fields.get("description") or "", status=fields["status"]["name"],
                      labels=fields.get("labels") or [])

    def status_entered_at(self, key_or_id: str) -> datetime:
        """When the ticket entered its current status, from the status history.

        Read from Jira rather than tracked by the agent, so it stays correct
        when someone moves a ticket by hand.
        """
        issue = self._request("GET", f"/rest/api/2/issue/{key_or_id}?fields=status,created&expand=changelog")
        current = issue["fields"]["status"]["name"]
        entered = parse_jira_time(issue["fields"]["created"])
        for history in issue["changelog"]["histories"]:  # oldest first
            for item in history["items"]:
                if item["field"] == "status" and item["toString"] == current:
                    entered = parse_jira_time(history["created"])
        return entered

    def comments(self, key_or_id: str) -> list[Comment]:
        data = self._request("GET", f"/rest/api/2/issue/{key_or_id}/comment?maxResults=1000")
        return [Comment(author=c["author"]["name"], created=parse_jira_time(c["created"]), body=c["body"])
                for c in data["comments"]]

    def search(self, jql: str, fields=("status",), limit=100) -> list[dict]:
        data = self._request("POST", "/rest/api/2/search", {"jql": jql, "fields": list(fields), "maxResults": limit})
        return data["issues"]

    # -- Writes ------------------------------------------------------------

    def add_comment(self, key_or_id: str, body: str) -> None:
        self._request("POST", f"/rest/api/2/issue/{key_or_id}/comment", {"body": body})

    def attach(self, key_or_id: str, filename: str, content: bytes) -> str:
        boundary = uuid.uuid4().hex
        payload = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
                   f"Content-Type: text/markdown\r\n\r\n").encode() + content + f"\r\n--{boundary}--\r\n".encode()
        result = self._request("POST", f"/rest/api/2/issue/{key_or_id}/attachments", data=payload,
                               headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        return str(result[0]["id"])

    def set_fields(self, key_or_id: str, values: dict) -> None:
        """Set custom fields by name, e.g. {"test_plan_version": 2}."""
        ids = self._custom_field_ids()
        fields = {ids[name]: (format_jira_time(v) if isinstance(v, datetime) else v) for name, v in values.items()}
        self._request("PUT", f"/rest/api/2/issue/{key_or_id}", {"fields": fields})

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
