"""Verify and parse Linear webhook deliveries.

Linear signs each delivery with the webhook's secret, which bootstrap sets:
`Linear-Signature: <hex HMAC-SHA256 of the raw body>`. Anything unsigned or
wrongly signed is rejected before it is parsed, and so is a delivery whose
webhookTimestamp is more than a minute from our clock (a replay).

The parsed event is only a hint that a ticket changed. Before acting, the
listener re-reads the ticket from Linear, so a stale or replayed delivery
can't trigger the wrong work.
"""

import hashlib
import hmac
import json
import time
from dataclasses import dataclass

MAX_AGE_MS = 60_000


def signature_valid(secret: bytes, body: bytes, header: str | None) -> bool:
    if not header:
        return False
    expected = hmac.new(secret, body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(header.strip().lower(), expected)


def fresh(body: bytes, now_ms: float | None = None) -> bool:
    """True if the delivery's webhookTimestamp is within a minute of now."""
    try:
        sent = float(json.loads(body)["webhookTimestamp"])
    except (ValueError, KeyError, TypeError):
        return False
    now_ms = time.time() * 1000 if now_ms is None else now_ms
    return abs(now_ms - sent) <= MAX_AGE_MS


@dataclass(frozen=True)
class WebhookEvent:
    event: str               # "<type>:<action>", e.g. Issue:update
    ticket_id: str | None
    ticket_key: str | None   # e.g. QATP-12
    status: str | None       # the ticket's state name as of the delivery, when the payload carries it
    status_change: tuple[str | None, str | None] | None  # (old stateId, new state) when the state changed
    assignee_changed: bool = False   # a person may have handed a Revising ticket back to the agent
    actor: str | None = None         # Linear user id of whoever made the change
    team_key: str | None = None      # from the identifier's prefix

    @property
    def created(self) -> bool:
        return self.event == "Issue:create"


def parse_event(body: bytes) -> WebhookEvent:
    payload = json.loads(body)
    kind, action = payload.get("type", ""), payload.get("action", "")
    data = payload.get("data") or {}
    before = payload.get("updatedFrom") or {}
    issue = kind == "Issue"
    key = data.get("identifier") if issue else None
    state = data.get("state") or {}
    return WebhookEvent(
        event=f"{kind}:{action}",
        ticket_id=data.get("id") if issue else None,
        ticket_key=key,
        status=state.get("name"),
        status_change=(before.get("stateId"), state.get("name") or data.get("stateId"))
        if issue and "stateId" in before else None,
        assignee_changed=issue and "assigneeId" in before,
        actor=(payload.get("actor") or {}).get("id"),
        team_key=key.rsplit("-", 1)[0] if key and "-" in key else None,
    )
