#!/bin/sh
# Keep the build and deployment image names in one place.
set -eu
exec python3 -B "$(dirname "$0")/hostinger.py" build "$@"
