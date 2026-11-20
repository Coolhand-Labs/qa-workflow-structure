"""`make reset`: delete from Linear exactly what bootstrap recorded in .state/linear.json.

The webhook first (so nothing is sent while the rest goes), then the team,
which takes its issues, states and labels with it. Linear archives a
deleted team and removes it for good after 30 days. Only a team this demo
created is deleted, never one that was already in your workspace. Each step
is best effort, so a half-made setup can still be cleaned.

Not touched: the agent's OAuth app and your API key (you made them; README
"Tearing down" says how to remove them) and the workspace itself.
"""

from linear_http import Linear, LinearError, load_state, log, save_state


def attempt(what, call) -> None:
    try:
        call()
        log(f"Deleted {what}.")
    except LinearError as err:
        if "not found" in str(err).lower() or "entity" in str(err).lower():
            log(f"{what} was already gone.")
        else:
            log(f"Couldn't delete {what}: {err}")


def main():
    state = load_state()
    if not state:
        log("Nothing recorded in .state/linear.json; nothing to delete in Linear.")
        return
    admin = Linear.admin()
    if hook := state.get("webhook_id"):
        attempt("the webhook", lambda: admin.query("mutation($id: String!) { webhookDelete(id: $id) { success } }",
                                                   {"id": hook}))
    if team := state.get("team_id"):
        attempt(f"team {state.get('team_key')} and its issues (Linear keeps it archived for 30 days)",
                lambda: admin.query("mutation($id: String!) { teamDelete(id: $id) { success } }", {"id": team}))
    save_state({})


if __name__ == "__main__":
    main()
