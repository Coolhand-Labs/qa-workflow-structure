"""`make down`: turn the demo's Linear webhook off. Everything else is kept; `make demo` turns it back on."""

import sys

from linear_http import Linear, LinearError, load_state, log

if __name__ == "__main__":
    state = load_state()
    if not state.get("webhook_id"):
        log("No webhook recorded in .state/linear.json; nothing to pause in Linear.")
        sys.exit(0)
    try:
        Linear.admin().query("""mutation($id: String!, $input: WebhookUpdateInput!) {
            webhookUpdate(id: $id, input: $input) { success } }""", {"id": state["webhook_id"], "input": {"enabled": False}})
        log("Paused the Linear webhook.")
    except LinearError as err:
        sys.exit(f"Couldn't pause the webhook: {err}")
