#!/bin/sh
# Validate the resolved config, then start this installation only.
set -eu
cd "$(dirname "$0")/.."
[ -f .env ] || { echo "up: .env missing, copy .env.example" >&2; exit 1; }
[ "$#" -eq 0 ] || { echo "up: configure services via .env" >&2; exit 1; }
. ./scripts/local-docker.sh
# Only accept the local UI mount when this installation explicitly opts in.
set -- --prepare-projects
if grep -Fxq 'COMPOSE_FILE=compose.yaml:compose.dev.yaml' .env; then
  set -- "$@" --local-ui
fi
docker --host "$DOCKER_HOST" compose config --format json | python3 scripts/check-compose.py "$@"
services=$(docker --host "$DOCKER_HOST" compose config --services)
if printf '%s\n' "$services" | grep -Fxq local-access; then
  # Before Engine 28 a loopback publication could be reachable from the LAN.
  version=$(docker --host "$DOCKER_HOST" version --format '{{.Server.Version}}')
  [ "${version%%.*}" -ge 28 ] || { echo "Local access requires Docker Engine 28+." >&2; exit 1; }
fi
if docker --host "$DOCKER_HOST" info --format '{{json .SecurityOptions}}' | grep -q 'name=apparmor'; then
  cmp -s config/sandbox/aidev-workspace-v1 /etc/apparmor.d/aidev-workspace-v1 || {
    echo "AppArmor: check the workspace profile. See docs/installation.md and scripts/install-workspace-profile.sh." >&2
    exit 1
  }
fi
# The directory stays private on the host; the file must be readable by the
# container user because plain compose secrets are bind mounts.
[ ! -L secrets ] || { echo "Unexpected symlink: secrets" >&2; exit 1; }
mkdir -p secrets && chmod 700 secrets
for file in secrets/hub_internal_token secrets/ts_authkey secrets/local_password; do
  [ ! -L "$file" ] || { echo "Unexpected link: $file" >&2; exit 1; }
done
if [ ! -s secrets/hub_internal_token ]; then
  (umask 022; python3 -c 'import secrets; print(secrets.token_urlsafe(48))' > secrets/hub_internal_token)
fi
# Containers run with cap_drop ALL, so even root inside cannot read a 0600 file of another uid.
for file in secrets/hub_internal_token secrets/ts_authkey secrets/local_password; do
  if [ -f "$file" ]; then chmod 644 "$file"; fi
done
exec docker --host "$DOCKER_HOST" compose up -d --build
