#!/bin/sh
# Enable local UI editing for the existing Hub, without starting dependencies.
set -eu
cd "$(dirname "$0")/.."
[ -f .env ] || { echo "Missing .env" >&2; exit 1; }
. ./scripts/local-docker.sh
# Forward Compose arguments, output and status with the local UI override applied.
compose_ui() {
  if grep -Fxq 'COMPOSE_FILE=compose.yaml:compose.local.yaml' .env; then
    docker --host "$DOCKER_HOST" compose -f compose.yaml -f compose.local.yaml -f compose.dev.yaml "$@"
  else
    docker --host "$DOCKER_HOST" compose -f compose.yaml -f compose.dev.yaml "$@"
  fi
}
compose_ui config --format json | python3 scripts/check-compose.py --local-ui
[ -n "$(compose_ui ps --status running -q hub)" ] || { echo "Start the local installation first." >&2; exit 1; }
compose_ui up -d --build --no-deps --wait hub
