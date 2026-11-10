"""Print the tunnel's current public address (`make tunnel-url`)."""

import sys

from ado_http import AdoError
from bootstrap import tunnel_url

if __name__ == "__main__":
    try:
        print(tunnel_url(timeout=10))
    except AdoError as err:
        sys.exit(str(err))
