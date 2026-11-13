"""Fill ${NAME} placeholders in deploy/k8s/*.yaml from the environment and print the result.

Usage: python3 scripts/render.py deploy/k8s/namespace.yaml deploy/k8s/app.yaml ... | kubectl apply -f -
A placeholder with no value is an error, so a half-configured manifest never reaches the cluster.
"""

import os
import re
import sys

PLACEHOLDER = re.compile(r"\$\{([A-Z0-9_]+)\}")


def render(text: str) -> str:
    missing = sorted({m for m in PLACEHOLDER.findall(text) if not os.environ.get(m)})
    if missing:
        sys.exit(f"render: no value for {', '.join(missing)}")
    return PLACEHOLDER.sub(lambda m: os.environ[m.group(1)], text)


if __name__ == "__main__":
    print("\n---\n".join(render(open(path).read()).strip() for path in sys.argv[1:]))
