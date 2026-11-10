"""The single Jira boundary: every Jira read and write goes through here.

Nothing else in the system knows which Jira it is talking to. The demo
uses the Data Center implementation; a Jira Cloud implementation can be
added later behind the same interface (see "Jira Cloud" in the plan).
"""

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class Ticket:
    id: str
    key: str
    summary: str
    description: str
    status: str
    labels: list[str] = field(default_factory=list)
    assignee: str | None = None   # Jira username, or None when unassigned


@dataclass(frozen=True)
class Comment:
    author: str           # Jira username
    created: datetime
    body: str


@dataclass(frozen=True)
class StatusChange:
    at: datetime
    from_status: str | None
    to_status: str        # the first entry is the ticket's creation, in its first status


from app.jira_client.datacenter import DataCenterJira, JiraError  # noqa: E402

__all__ = ["Comment", "DataCenterJira", "JiraError", "StatusChange", "Ticket"]
