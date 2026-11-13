"""Verify and parse Jira webhook deliveries.

Jira Cloud signs each delivery with the secret bootstrap set on the admin
webhook: `X-Hub-Signature: sha256=<hex HMAC of the raw body>`. Anything
unsigned or wrongly signed is rejected before it is parsed.

The parsed event is only a hint that a ticket changed. Before acting, the
listener re-reads the ticket from Jira, so a stale or replayed delivery
can't trigger the wrong work.
"""

import hashlib
import hmac
import json
from dataclasses import dataclass


def signature_valid(secret: bytes, body: bytes, header: str | None) -> bool:
    if not header:
        return False
    expected = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(header, expected)


@dataclass(frozen=True)
class WebhookEvent:
    event: str               # e.g. jira:issue_updated
    ticket_id: str | None
    ticket_key: str | None
    status: str | None       # the ticket's status as of the delivery
    status_change: tuple[str, str] | None  # (from, to) when the status changed
    assignee_changed: bool = False   # a person may have handed a Revising ticket back to the agent
    actor: str | None = None         # accountId of whoever made the change
    project: str | None = None       # the ticket's project key; the webhook covers the whole site


def parse_event(body: bytes) -> WebhookEvent:
    data = json.loads(body)
    issue = data.get("issue") or {}
    fields = issue.get("fields") or {}
    change = next(
        ((item.get("fromString"), item.get("toString"))
         for item in (data.get("changelog") or {}).get("items", [])
         if item.get("field") == "status"),
        None,
    )
    items = (data.get("changelog") or {}).get("items", [])
    return WebhookEvent(
        event=data.get("webhookEvent", ""),
        ticket_id=issue.get("id"),
        ticket_key=issue.get("key"),
        status=(fields.get("status") or {}).get("name"),
        status_change=change,
        assignee_changed=any(item.get("field") == "assignee" for item in items),
        actor=(data.get("user") or {}).get("accountId"),
        project=((fields.get("project") or {}).get("key")
                 or (issue["key"].rsplit("-", 1)[0] if "-" in (issue.get("key") or "") else None)),
    )
