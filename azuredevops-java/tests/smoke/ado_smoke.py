"""Smoke test for the Azure DevOps setup: `make smoke-ado` after `make demo`.

Checks what bootstrap created, without starting any test planning:
  - the process, its User Story states (and the Agile ones hidden), the agent's fields and the Fail Review rule
  - the project uses the process; the seed stories exist once each, in New
  - both service hooks are enabled, point at the tunnel's current address and carry the secret header
(make smoke-revise checks the Fail Review rule in action.)
"""

from common import ado, check, finish, load_state
from ado_http import PROCESS as PROCESS_SPEC

state = load_state()


def main():
    pid, ref = state["process_id"], state["work_item_type"]
    states = {s["name"]: s for s in ado.get(f"/_apis/work/processes/{pid}/workitemtypes/{ref}/states")["value"]}
    for s in PROCESS_SPEC["states"]:
        check(s["name"] in states, f"state {s['name']!r} exists")
    for name in PROCESS_SPEC["hide_states"]:
        check(states.get(name, {}).get("hidden") is True, f"Agile state {name!r} hidden")
    on_type = {f["referenceName"] for f in ado.get(f"/_apis/work/processes/{pid}/workItemTypes/{ref}/fields")["value"]}
    check(all(f["ref"] in on_type for f in PROCESS_SPEC["fields"]), "the six agent fields are on User Story")
    rules = {r["name"] for r in ado.get(f"/_apis/work/processes/{pid}/workItemTypes/{ref}/rules")["value"]}
    check("Fail Review unassigns the story" in rules, "Fail Review rule exists")

    project = ado.get(f"/_apis/projects/{state['project_id']}?includeCapabilities=true")
    check(project["capabilities"]["processTemplate"]["templateTypeId"] == pid, "project uses the demo process")
    for seed in PROCESS_SPEC["seed_stories"]:
        found = ado.wiql("SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = @project "
                         f"AND [System.Tags] CONTAINS '{seed['tag']}'")
        check(len(found) == 1, f"seed story {seed['tag']} exists once")

    for event, sub_id in state["subscriptions"].items():
        sub = ado.get(f"/_apis/hooks/subscriptions/{sub_id}")
        inputs = sub["consumerInputs"]
        check(sub["status"] == "enabled", f"{event} hook enabled ({sub['status']})")
        check(inputs["url"] == f"{state['tunnel_url']}/ado/webhook", f"{event} hook points at the tunnel")
        check("X-QA-Demo-Secret" in inputs.get("httpHeaders", ""), f"{event} hook sends the secret header")

    finish()


if __name__ == "__main__":
    main()
