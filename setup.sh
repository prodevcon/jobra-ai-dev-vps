#!/bin/sh
# Bootstrap the shared wizard on Linux and Ubuntu under WSL.
set -eu
cd "$(dirname "$0")"
if ! command -v python3 >/dev/null || ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))'; then
  echo "Bitte Python 3.9 oder neuer installieren. Unter aktuellem Ubuntu hilft sudo apt-get install python3." >&2
  exit 1
fi
exec python3 -B scripts/installation.py setup "$@"
