"""Create a story in Backlog from a Markdown file: `make story FILE=stories/<name>.md`.

The story is created by the admin account, like a person writing it in
Jira. Use Start Test Planning on it to start test planning.
"""

import os
import sys

from bootstrap import ADMIN, JIRA_BASE_URL, JIRA_URL, PROJECT_KEY
from jira_http import JiraError, JiraHttp
from stories import read_story


def main(path):
    summary, description = read_story(path)
    jira = JiraHttp(JIRA_URL)
    jira.login(*ADMIN)
    issue = jira.post_json("/rest/api/2/issue", {"fields": {
        "project": {"key": PROJECT_KEY}, "issuetype": {"name": "Story"},
        "summary": summary, "description": description,
    }}).json()
    print(f"Created {issue['key']} in Backlog: {summary}")
    print(f"  {JIRA_BASE_URL}/browse/{issue['key']}  (use Start Test Planning to start test planning)")


if __name__ == "__main__":
    if len(sys.argv) != 2 or not os.path.isfile(sys.argv[1]):
        sys.exit("Usage: make story FILE=stories/<name>.md")
    try:
        main(sys.argv[1])
    except JiraError as err:
        sys.exit(f"Jira request failed: {err}")
