"""Create a story in New from a Markdown file: `make story FILE=stories/<name>.md`.

Move it to Ready for Test Planning (Start Test Planning) to start test planning.
"""

import os
import sys

from ado_http import Ado, AdoError, settings
from stories import read_story


def main(path):
    summary, description = read_story(path)
    ado = Ado(*settings())
    item = ado.create_story(summary, description)
    print(f"Created {item['id']} in New: {summary}")
    print(f"  {ado.item_url(item['id'])}  (set State to Ready for Test Planning to start test planning)")


if __name__ == "__main__":
    if len(sys.argv) != 2 or not os.path.isfile(sys.argv[1]):
        sys.exit("Usage: make story FILE=stories/<name>.md")
    try:
        main(sys.argv[1])
    except AdoError as err:
        sys.exit(f"Azure DevOps request failed: {err}")
