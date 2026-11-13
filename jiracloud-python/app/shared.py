"""What both runtimes read from shared/, so the Python and Java agents can't drift apart.

shared/agent/ holds the system prompts, the output schemas, the
request_metadata label, the Coolhand workload and the critic severities;
shared/db/migrations/ the coordination database schema. The generator
source material lives in generator/, also shared. See "Runtimes" in the plan.
"""

import json
import pathlib

SHARED_DIR = pathlib.Path(__file__).resolve().parents[1] / "shared"
AGENT = json.loads((SHARED_DIR / "agent" / "agent.json").read_text())


def prompt(name: str) -> str:
    return (SHARED_DIR / "agent" / f"{name}.md").read_text().strip()


def schema(name: str) -> dict:
    return json.loads((SHARED_DIR / "agent" / "schemas" / f"{name}.json").read_text())
