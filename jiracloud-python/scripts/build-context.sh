#!/bin/sh
# Assemble the image's build context in .state/build: app/, shared/ and generator/.
# Only these are sent to the builder (local Docker or Azure Container Registry),
# never .env, .state/ or the other demos.
set -eu
cd "$(dirname "$0")/.."
rm -rf .state/build
mkdir -p .state/build
cp -R app .state/build/app
cp -R ../shared .state/build/shared
cp -R ../generator .state/build/generator
find .state/build -name __pycache__ -type d -prune -exec rm -rf {} +
echo ".state/build"
