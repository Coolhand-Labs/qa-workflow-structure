"""Create a story in Backlog from a Markdown file: `make story FILE=stories/<name>.md`.

The story is created by you (the admin account), like a person writing it in
Jira. Use Start Test Planning on it to start test planning.
"""

import os
import sys

from bootstrap import CONFIG, PROJECT_KEY
from cloud_http import Jira, JiraError, site_url
from stories import read_story


def main(path):
    summary, description = read_story(path)
    issue = Jira.admin().post("/rest/api/2/issue", {"fields": {
        "project": {"key": PROJECT_KEY}, "issuetype": {"name": CONFIG["project"]["issue_type"]},
        "summary": summary, "description": description,
    }})
    print(f"Created {issue['key']} in Backlog: {summary}")
    print(f"  {site_url()}/browse/{issue['key']}  (use Start Test Planning to start test planning)")


if __name__ == "__main__":
    if len(sys.argv) != 2 or not os.path.isfile(sys.argv[1]):
        sys.exit("Usage: make story FILE=stories/<name>.md")
    try:
        main(sys.argv[1])
    except JiraError as err:
        sys.exit(f"Jira request failed: {err}")
