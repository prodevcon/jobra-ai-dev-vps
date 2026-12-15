#!/bin/sh
# The Python client handles authentication without passing secrets on argv.
set -eu
exec python3 -B "$(dirname "$0")/hostinger.py" deploy "$@"
