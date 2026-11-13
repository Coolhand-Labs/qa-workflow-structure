"""`make down`: turn the demo's webhook off, so Jira stops sending to a cluster that is stopped.

`make demo` turns it back on (bootstrap re-registers it with enabled = true).
"""

import sys

from cloud_http import Jira, JiraError, load_state, log


def main():
    hook_id = load_state().get("webhook_id")
    if not hook_id:
        log("No webhook recorded; nothing to pause.")
        return
    admin = Jira.admin()
    hook = admin.get(f"/rest/webhooks/1.0/webhook/{hook_id}")
    hook["enabled"] = False
    admin.put(f"/rest/webhooks/1.0/webhook/{hook_id}",
              {k: hook[k] for k in ("name", "url", "events", "filters", "excludeBody", "enabled") if k in hook})
    log("Paused the Jira webhook.")


if __name__ == "__main__":
    try:
        main()
    except JiraError as err:
        sys.exit(f"Jira request failed: {err}")
