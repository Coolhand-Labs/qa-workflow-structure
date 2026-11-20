"""The single Linear boundary: every Linear read and write goes through here.

The rest of the system uses the same interface jira-python's Jira client
offers (tickets, status history, comments, attachments, fields, assign,
transition), so the agent, dispatch and poller barely differ between demos.
"""

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class Ticket:
    id: str                       # Linear's issue UUID
    key: str                      # the identifier people see, e.g. QATP-12
    summary: str
    description: str
    status: str                   # the workflow state's name
    labels: list[str] = field(default_factory=list)
    assignee: str | None = None   # Linear user id, or None when unassigned


@dataclass(frozen=True)
class Comment:
    author: str                   # Linear user id (the agent's comments carry the app user's id)
    created: datetime
    body: str
    author_name: str | None = None   # display name, for review feedback people read


@dataclass(frozen=True)
class StatusChange:
    at: datetime
    from_status: str | None
    to_status: str        # the first entry is the ticket's creation, in its first status


from app.linear_client.client import TRANSITIONS, LinearClient, LinearError  # noqa: E402

__all__ = ["Comment", "LinearClient", "LinearError", "StatusChange", "TRANSITIONS", "Ticket"]
