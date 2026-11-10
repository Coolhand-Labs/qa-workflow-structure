"""Read a story file: the first line is the summary, the rest the description.

HTML comments (<!-- ... -->) are notes for people reading the repository,
such as what a seed story is meant to exercise. They are stripped before
the story goes to Azure DevOps, so the agent never sees them.
"""

import pathlib
import re


def read_story(path):
    text = re.sub(r"<!--.*?-->", "", pathlib.Path(path).read_text(), flags=re.S)
    lines = [line.rstrip() for line in text.strip().splitlines()]
    summary = lines[0].strip()
    description = re.sub(r"\n{3,}", "\n\n", "\n".join(lines[1:])).strip()
    if not summary:
        raise ValueError(f"{path}: the first line must be the story's title")
    return summary, description
