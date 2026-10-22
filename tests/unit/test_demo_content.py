"""Guards for the demo content in generator/, stories/ and jira/seed/.

These enforce two rules from the plan automatically:
  - generator memory stays within its size budget (so it never crowds out
    the story), and
  - no content looks like real personal data (the fake-data conventions in
    generator/templates/test-actors.md).
"""

import pathlib
import re
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "jira" / "bootstrap"))
from stories import read_story  # noqa: E402

MEMORY_WORD_BUDGET = 3000
# Identifiers such as MBR-123456, TEST-MBR-0001 or TEST-LIC-TX-0001. At least
# three digits, so compliance rule references like LIC-1 or RX-2 don't match.
ID_PATTERN = r"\b(?:[A-Z]+-)*(?:MBR|LIC|NPI|DEA|RX)(?:-[A-Z]+)*-\d{3,}\b"
CONTENT = sorted(
    [p for d in ("generator", "stories", "jira/seed") for p in (REPO / d).rglob("*.md")]
)
STORIES = sorted((REPO / "stories").glob("*.md")) + sorted((REPO / "jira" / "seed").glob("*.md"))


def test_content_found():
    assert len(CONTENT) >= 15 and len(STORIES) >= 13


def test_memory_within_budget():
    words = sum(len(p.read_text().split()) for p in (REPO / "generator" / "memory").glob("*.md"))
    assert words <= MEMORY_WORD_BUDGET, f"generator memory is {words} words; consolidate notes (budget {MEMORY_WORD_BUDGET})"


@pytest.mark.parametrize("path", CONTENT, ids=lambda p: str(p.relative_to(REPO)))
def test_fake_data_conventions(path):
    text = path.read_text()
    for email in re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text):
        assert email.endswith("@example.com"), f"email not on example.com: {email}"
    for phone in re.findall(r"\b\d{3}-\d{4}\b", text):
        assert re.fullmatch(r"555-01\d\d", phone), f"phone outside 555-0100..0199: {phone}"
    assert not re.search(r"\b\d{3}-\d{2}-\d{4}\b", text), "looks like a social security number"
    for ident in re.findall(ID_PATTERN, text):
        assert ident.startswith("TEST-"), f"identifier without TEST- prefix: {ident}"


def test_every_seed_file_is_loaded_at_startup():
    from bootstrap import SEED_STORIES
    seeded = [name for name, _ in SEED_STORIES]
    assert sorted(seeded) == sorted(p.name for p in (REPO / "jira" / "seed").glob("*.md"))
    assert seeded[0] == "sample-story.md" and len(seeded) >= 3
    assert len({label for _, label in SEED_STORIES}) == len(SEED_STORIES)


@pytest.mark.parametrize("path", STORIES, ids=lambda p: p.name)
def test_story_files_parse(path):
    summary, description = read_story(path)
    assert summary and len(summary) < 255
    assert "<!--" not in summary + description
    assert description, "a story needs a description"
