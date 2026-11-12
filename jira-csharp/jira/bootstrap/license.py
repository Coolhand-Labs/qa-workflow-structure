"""Get the Jira Software Data Center developer ("timebomb") license key.

Atlassian publishes this key for development and testing. Its own text
says not to distribute it, so the repository never contains it: bootstrap
fetches it from Atlassian's page, or takes JIRA_LICENSE_KEY from .env.
The key expires 3 hours after each Jira start; restarting Jira renews it.
"""

import os
import pathlib
import re
import urllib.request

TIMEBOMB_PAGE = "https://developer.atlassian.com/platform/marketplace/timebomb-licenses-for-testing-server-apps/"
KEY_HEADING = "10 user Jira Software Data Center license, expires in 3 hours"


def extract_key(page_text, heading=KEY_HEADING):
    """Find the key in the code block that follows `heading` on the page."""
    # The page embeds its Markdown as an escaped string, so unescape first.
    text = page_text.replace("\\n", "\n").replace('\\"', '"')
    pattern = re.escape(heading) + r"\*\*\s*\n\s*```\s*bash\s*\n\s*([A-Za-z0-9+/=\s]+?)\n\s*```"
    match = re.search(pattern, text)
    if not match:
        return None
    return re.sub(r"\s+", "", match.group(1))


def get_license_key(cache_path):
    env_key = os.environ.get("JIRA_LICENSE_KEY", "").strip()
    if env_key:
        return env_key
    cache = pathlib.Path(cache_path)
    if cache.exists():
        return cache.read_text().strip()
    req = urllib.request.Request(TIMEBOMB_PAGE, headers={"User-Agent": "qa-demo-bootstrap"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        page = resp.read().decode("utf-8", "replace")
    key = extract_key(page)
    if not key:
        raise RuntimeError(
            "Couldn't find the Jira Software Data Center timebomb key on Atlassian's page. "
            f"Copy it from {TIMEBOMB_PAGE} into JIRA_LICENSE_KEY in .env and run again."
        )
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(key)
    return key
