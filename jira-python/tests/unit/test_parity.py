"""The Python runtime still matches tests/parity/cases.json, the contract both runtimes share.

azuredevops-java's ParityTest checks the Java runtime against the same file. If
this fails after an intended change, regenerate the cases with
`make parity-cases` and make the Java runtime match.
"""

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "parity"))
import build_cases  # noqa: E402

from app import shared  # noqa: E402
from app.agent import generate, improvement, llm  # noqa: E402


def without_ages(cases):
    cases["poller"] = {k: v for k, v in cases["poller"].items() if k != "ages"}   # relative to the clock
    return cases


def test_python_runtime_matches_the_parity_cases():
    expected = json.loads(build_cases.CASES_PATH.read_text())
    actual = json.loads(json.dumps(build_cases.build(), ensure_ascii=False))
    for part in expected:
        assert without_ages(dict(actual))[part] == without_ages(dict(expected))[part], f"parity cases differ in {part!r}"


def test_shared_agent_settings_agree_with_each_other():
    assert llm.METADATA["agent"] == improvement.WORKLOAD["name"]
    critic_item = generate.CRITIC_SCHEMA["properties"]["findings"]["items"]["properties"]
    assert critic_item["check"]["enum"] == list(shared.AGENT["critic_severity"])
    assert critic_item["section"]["enum"] == build_cases.plan.GENERATION_ORDER
    assert list(generate.SECTIONS_SCHEMA["properties"])[:5] == build_cases.plan.GENERATION_ORDER
    assert generate.REVISION_SCHEMA["required"] == generate.SECTIONS_SCHEMA["required"] + ["responses"]
