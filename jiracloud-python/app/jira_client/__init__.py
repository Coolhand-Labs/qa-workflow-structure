"""The single Jira boundary: every Jira read and write goes through here.

Nothing else in the system knows which Jira it is talking to. This demo uses
the Jira Cloud implementation (see "Jira Cloud + AKS + Foundry demo" in the plan).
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
    assignee: str | None = None   # Jira accountId, or None when unassigned


@dataclass(frozen=True)
class Comment:
    author: str           # Jira accountId
    created: datetime
    body: str
    author_name: str | None = None   # display name, for review feedback people read


@dataclass(frozen=True)
class StatusChange:
    at: datetime
    from_status: str | None
    to_status: str        # the first entry is the ticket's creation, in its first status


from app.jira_client.cloud import CloudJira, JiraError  # noqa: E402

__all__ = ["CloudJira", "Comment", "JiraError", "StatusChange", "Ticket"]
