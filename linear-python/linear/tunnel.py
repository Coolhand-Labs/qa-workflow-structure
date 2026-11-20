"""Print the tunnel's current public address (`make tunnel-url`)."""

import sys

from bootstrap import tunnel_url
from linear_http import LinearError

if __name__ == "__main__":
    try:
        print(tunnel_url(timeout=10))
    except LinearError as err:
        sys.exit(str(err))
