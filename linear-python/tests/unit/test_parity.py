"""This demo's agent still matches shared/parity/cases.json, the contract every demo's agent shares.

The cases are built by jira-python (`make parity-cases` there); a copy of its
builder (tests/parity/build_cases.py) runs them against this demo's code.

Left out, because they are about Jira itself: the webhook cases (Data Center
deliveries; test_webhook covers Linear's), Jira's timestamp format and the
poller's JQL (this poller filters by team and state through GraphQL). Two parts
are compared the way azuredevops-java's ParityTest compares them: the
announcement, which is Markdown here instead of Jira wiki markup, and the
Coolhand feedback, which names Linear instead of Jira.
"""

import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "parity"))
import build_cases  # noqa: E402

from app import shared  # noqa: E402
from app.agent import generate, improvement, llm  # noqa: E402

SKIPPED = {"webhooks", "jira_time", "_comment"}


def jira_to_markdown(text: str, filename: str) -> str:
    """jira-python's announcement, rewritten the way this demo writes Markdown."""
    text = text.replace(f"[^{filename}]", f"[{filename}](https://example.com/{filename})")
    text = re.sub(r"(?m)^\*\* ", "  - ", text)
    return re.sub(r"(?m)^\* ", "- ", text)


def plain(text: str) -> str:
    """Without emphasis marks, which the two markups write differently."""
    return text.replace("*", "")


def test_python_runtime_matches_the_parity_cases():
    expected = json.loads(build_cases.CASES_PATH.read_text())
    actual = json.loads(json.dumps(build_cases.build(), ensure_ascii=False))
    for part in expected:
        if part in SKIPPED:
            continue
        want, got = expected[part], actual[part]
        if part == "poller":
            want = {k: v for k, v in want.items() if k not in ("ages", "jql")}   # ages are relative to the clock
            got = {k: v for k, v in got.items() if k != "ages"}
        elif part == "announcements":
            for w, g in zip(want, got):
                assert plain(jira_to_markdown(w.pop("text"), w["filename"])) == plain(g.pop("text")), w["filename"]
        elif part == "feedback":
            want = json.loads(json.dumps(want).replace("human review in Jira (", "human review in Linear ("))
        assert got == want, f"parity cases differ in {part!r}"


def test_shared_agent_settings_agree_with_each_other():
    assert llm.METADATA["agent"] == improvement.WORKLOAD["name"]
    critic_item = generate.CRITIC_SCHEMA["properties"]["findings"]["items"]["properties"]
    assert critic_item["check"]["enum"] == list(shared.AGENT["critic_severity"])
    assert critic_item["section"]["enum"] == build_cases.plan.GENERATION_ORDER
    assert list(generate.SECTIONS_SCHEMA["properties"])[:5] == build_cases.plan.GENERATION_ORDER
    assert generate.REVISION_SCHEMA["required"] == generate.SECTIONS_SCHEMA["required"] + ["responses"]
