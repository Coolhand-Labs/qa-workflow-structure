"""Pause the demo's service hooks (`make down`). The Azure DevOps project and its data are kept.

The next `make demo` points them at the tunnel's new address and enables them again.
"""

import sys

from ado_http import Ado, AdoError, load_state, log, settings


def main():
    state = load_state()
    hooks = state.get("subscriptions", {})
    if not hooks:
        log("No service hooks to pause.")
        return
    org, project, pat = settings()
    ado = Ado(org, project, pat)
    for event, sub_id in hooks.items():
        sub = ado.get(f"/_apis/hooks/subscriptions/{sub_id}", ok_missing=True)
        if sub is None:
            continue
        sub["status"] = "disabledByUser"
        ado.put(f"/_apis/hooks/subscriptions/{sub_id}", sub)
    log(f"Paused the service hooks. The project {state.get('project')!r} is kept; `make demo` resumes it.")


if __name__ == "__main__":
    try:
        main()
    except AdoError as err:
        sys.exit(f"[ado] couldn't pause the service hooks: {err}")
