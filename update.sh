#!/bin/sh
# Use the same project and Docker target checks as setup.
set -eu
cd "$(dirname "$0")"
exec python3 -B scripts/installation.py update "$@"
