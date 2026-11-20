"""Create a story in Backlog from a Markdown file: `make story FILE=stories/<name>.md`.

The story is created with your API key, like you writing it in Linear.
Move it to Ready for Test Planning to start test planning. Optional extra
arguments are labels (the smoke tests and drills use them).
"""

import os
import sys

from bootstrap import create_story
from linear_http import Linear, LinearError, load_state
from stories import read_story


def main(path, labels):
    state = load_state()
    if not state.get("team_id"):
        sys.exit("Run make demo first: there's no demo team yet.")
    title, description = read_story(path)
    issue = create_story(Linear.admin(), state["team_id"], state["state_ids"]["Backlog"], title, description, labels)
    print(f"Created {issue['identifier']} in Backlog: {title}")
    print(f"  {issue['url']}  (move it to Ready for Test Planning to start test planning)")


if __name__ == "__main__":
    if len(sys.argv) < 2 or not os.path.isfile(sys.argv[1]):
        sys.exit("Usage: make story FILE=stories/<name>.md")
    try:
        main(sys.argv[1], sys.argv[2:])
    except LinearError as err:
        sys.exit(f"Linear request failed: {err}")
