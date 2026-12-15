#!/bin/sh
# Connect devices and providers to this installation.
#   scripts/connect.sh status          overview of access, pairing and provider logins
#   scripts/connect.sh pair <label>    one-time T3 pairing link for a device (valid 10 min)
#   scripts/connect.sh codex           Codex device login (confirm on another device)
#   scripts/connect.sh claude          Claude Code login (paste the code back here)
set -eu
cd "$(dirname "$0")/.."
[ -f .env ] || { echo "connect: .env missing, run scripts/up.sh first" >&2; exit 1; }
# The local override replaces the old IP-based origin even on existing installs.
case "${1:-status}" in
  status|pair)
    t3_url=$(docker compose config --format json | python3 -c \
      'import json, sys; print(json.load(sys.stdin)["services"]["hub"]["environment"].get("HUB_T3_URL") or "")')
    ;;
esac
hub_host=$(sed -n 's/^AIDEV_HUB_HOSTS=//p' .env | tail -1 | tr ',' '\n' | grep '\.' | head -1 || true)
# Run the supplied command in the workspace and pass through its output and exit status.
ws() { docker compose exec workspace "$@"; }

case "${1:-status}" in
  status)
    local_port=$(sed -n 's/^AIDEV_LOCAL_PORT=//p' .env | head -1)
    if [ -n "$local_port" ]; then echo "Hub:  http://127.0.0.1:$local_port/"
    elif [ -n "$hub_host" ]; then echo "Hub:  https://$hub_host/"
    else echo "Hub:  nicht über Tailscale eingerichtet"; fi
    echo "T3:   ${t3_url:-AIDEV_T3_URL fehlt in .env}"
    if [ -z "$local_port" ]; then
      printf 'Tailscale: '
      docker compose exec -T tailscale tailscale --socket=/tmp/tailscaled.sock status --self --peers=false 2>/dev/null \
        | awk 'NR==1{print $2" ("$1")"} END{if(!NR) print "nicht aktiv"}'
    fi
    echo "Offene T3-Kopplungen:"; ws t3 auth pairing list 2>&1 | sed 's/^/  /' || true
    printf 'Codex:  '; ws codex login status 2>&1 | tail -1 || true
    printf 'Claude: '; ws claude auth status 2>&1 | grep -E '"(loggedIn|authMethod)"' | tr -d ' ",' | paste -sd' '
    ;;
  pair)
    label=${2:?usage: connect.sh pair <geraetename>}
    [ -n "$t3_url" ] || { echo "connect: AIDEV_T3_URL fehlt in .env" >&2; exit 1; }
    echo "Link nur im Browser des Zielgeräts öffnen, nicht weitergeben:"
    ws t3 auth pairing create --ttl 10m --label "$label" --base-url "$t3_url"
    ;;
  codex)  ws codex login --device-auth ;;
  claude) ws claude auth login ;;
  *) sed -n '2,6p' "$0" >&2; exit 1 ;;
esac
