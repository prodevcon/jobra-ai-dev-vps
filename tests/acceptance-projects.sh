#!/bin/sh
# Project access acceptance against a running installation (scripts/up.sh first).
set -eu
cd "$(dirname "$0")/.."
. ./tests/acceptance-target.sh
# Print the Hub response for the supplied route. HTTP errors fail the command.
hub_get() { dc exec -T hub python3 -c "import sys,urllib.request as u; print(u.urlopen(u.Request('http://127.0.0.1:8080'+sys.argv[1], headers={'Host':'hub'})).read().decode())" "$1"; }

# T3 registration and the first Hub snapshot can finish after the health probe.
wait_for_projects() {
  for attempt in $(seq 1 45); do
    catalog=$(hub_get /api/catalog 2>/dev/null || true)
    if printf '%s' "$catalog" | grep -q '"client_01/project_a"' &&
       printf '%s' "$catalog" | grep -q '"client_02/project_b"'; then return; fi
    sleep 2
  done
  fail "T3 demo projects missing in catalog"
}
wait_for_projects

# Workspace reads project A and changes only project B.
before_project_a=$(dc exec -T workspace git -C "/data/projects/client_01/project_a" rev-parse HEAD)
dc exec -T workspace sh -c '
  set -e
  grep -q "def wrap" "/data/projects/client_01/project_a"/wrap.py
  cd "/data/projects/client_02/project_b"
  set -C
  cat "/data/projects/client_01/project_a"/wrap.py > "$1.py"
  git add -- "$1.py"
  git -c user.name=t -c user.email=t@example.invalid commit -q -m "Reuse wrap from project A" -- "$1.py"' sh "$run_id"
after_project_a=$(dc exec -T workspace git -C "/data/projects/client_01/project_a" rev-parse HEAD)
[ "$before_project_a" = "$after_project_a" ] || fail "project_a changed"
[ -z "$(dc exec -T workspace git -C "/data/projects/client_01/project_a" status --porcelain)" ] || fail "project_a dirty"
project_b_head=$(dc exec -T workspace git -C "/data/projects/client_02/project_b" rev-parse HEAD)
[ "$(git -C "./data/projects/client_02/project_b" rev-parse HEAD)" = "$project_b_head" ] || fail "host checkout differs"

# Hub must not be able to write project files.
if dc exec -T hub touch "/data/projects/client_02/project_b/$run_id.probe" 2>/dev/null; then fail "hub could write projects"; fi

# Replace containers; history and hub state survive.
boots_before=$(hub_get /api/health | python3 -c 'import json,sys; print(json.load(sys.stdin)["boots"])')
dc up -d --force-recreate >/dev/null 2>&1
wait_for_projects
[ "$(dc exec -T workspace git -C "/data/projects/client_02/project_b" rev-parse HEAD)" = "$project_b_head" ] || fail "project_b history lost"
boots_after=$(hub_get /api/health | python3 -c 'import json,sys; print(json.load(sys.stdin)["boots"])')
[ "$boots_after" -gt "$boots_before" ] || fail "hub state not persisted ($boots_before -> $boots_after)"

echo "project acceptance: PASS"
