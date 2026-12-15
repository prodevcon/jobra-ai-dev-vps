#!/bin/sh
# T3 access acceptance against a running installation (scripts/up.sh first).
# Probes T3 from a separate throwaway container on the workspace network.
# Pairing tokens are minted for the test only and never printed.
set -eu
cd "$(dirname "$0")/.."
. ./tests/acceptance-target.sh
T3=http://workspace:3773
WS_HEADERS='-H Connection:Upgrade -H Upgrade:websocket -H Sec-WebSocket-Version:13 -H Sec-WebSocket-Key:dGhlIHNhbXBsZSBub25jZQ=='

# Wait silently for the page shell or abort the test after 60 unsuccessful probes.
wait_t3() {
  i=0
  until dc exec -T workspace curl -fsS -o /dev/null http://127.0.0.1:3773/ 2>/dev/null; do
    i=$((i + 1)); [ $i -lt 60 ] || fail "T3 not ready"; sleep 2
  done
}
# Run the supplied Bash script in a disposable client. Forward stdin, stdout and exit status.
probe() { dc run --rm --no-deps -T -e T3="$T3" -e WS="$WS_HEADERS" --entrypoint bash workspace -c "$1" 2>/dev/null; }
# Capture stdout privately. A missing credential causes the JSON extraction to fail.
mint() { # label ttl -> prints credential on stdout only for capture
  dc exec -T workspace t3 auth pairing create --json --ttl "$2" --label "$1" 2>/dev/null |
    python3 -c 'import json,sys; print(json.load(sys.stdin)["credential"])'
}

wait_t3
for service in hub workspace; do
  [ "$(id -u)" != 0 ] && [ "$(dc exec -T "$service" id -u)" = "$(id -u)" ] \
    && [ "$(dc exec -T "$service" id -g)" = "$(id -g)" ] || fail "wrong project owner in $service"
done
dc exec -T workspace sh -c 'codex --version && claude --version && git --version' >/dev/null || fail "agent CLIs missing"
# T3 passes npm the prefix inferred from the executable, even with a custom npm default.
dc exec -T workspace sh -ec '
  prefix=$(npm prefix -g)
  test "$prefix" = "$HOME/.aidev-cli"
  for cli in codex claude; do
    target=$(readlink -f "$(command -v "$cli")")
    case "$target" in "$prefix"/lib/node_modules/*) ;; *) exit 1 ;; esac
    test -w "$target"
  done
  test -w "$prefix/bin" && test -w "$prefix/lib/node_modules"
  bash -lc "command -v codex && command -v claude" >/dev/null
' || fail "provider CLIs must be updatable inside the profile volume"

dc exec -T workspace sh < tests/sandbox.sh || fail "Codex sandbox"
# Unauthenticated: page shell loads, but no API data and no WebSocket.
out=$(probe '
  curl -s -o /dev/null -w "%{http_code} " "$T3/"
  curl -s -o /dev/null -w "%{http_code} " "$T3/welcome"
  curl -s -o /dev/null -w "%{http_code} " "$T3/api/projects"
  curl -s -o /dev/null -w "%{http_code} " --http1.1 -m 5 $WS "$T3/ws?orchestrationProtocol=2"
  curl -s "$T3/api/auth/session" | grep -o "\"authenticated\":[a-z]*"')
[ "$out" = '200 200 401 401 "authenticated":false' ] || fail "unauthenticated probe: $out"

# A wrong token is rejected.
out=$(probe 'curl -s -o /dev/null -w "%{http_code}" -H content-type:application/json -d "{\"credential\":\"WRONGTOKEN00\"}" "$T3/api/auth/browser-session"')
[ "$out" != 200 ] || fail "invalid pairing token accepted"

# Paired client: HTTP API and WebSocket upgrade reach the same instance; the token is single use.
tok=$(mint "$run_id-http" 2m)
out=$(printf '%s\n' "$tok" | probe '
  read -r tok
  pair() { curl -s -c /tmp/cj -o /dev/null -w "%{http_code}" -H content-type:application/json -d "{\"credential\":\"$tok\"}" "$T3/api/auth/browser-session"; }
  printf "%s " "$(pair)"
  curl -s -b /tmp/cj -o /dev/null -w "%{http_code} " "$T3/api/projects"
  curl -s -b /tmp/cj -o /dev/null -w "%{http_code} " --http1.1 -m 3 $WS "$T3/ws?orchestrationProtocol=2"
  rm -f /tmp/cj; pair')
case "$out" in "200 200 101 "[!2]*) ;; *) fail "paired probe: $out" ;; esac

# Git and worktree on the shared project base; worktree lives in work-state.
wt=/data/work-state/worktrees/$run_id
dc exec -T workspace sh -c "
  set -e
  git -C '/data/projects/client_02/project_b' worktree add -q -b $run_id $wt
  echo wt > $wt/$run_id.txt
  git -C $wt add $run_id.txt
  git -C $wt -c user.name=t -c user.email=t@example.invalid commit -q -m 'Worktree commit'" || fail "git worktree add"

# T3 state, git history and worktree survive container replacement.
mint "$run_id-persist" 10m >/dev/null
wt_head=$(dc exec -T workspace git -C $wt rev-parse HEAD)
dc up -d --force-recreate >/dev/null 2>&1
wait_t3
dc exec -T workspace t3 auth pairing list 2>/dev/null | grep -Fq "($run_id-persist)" || fail "T3 state lost"
[ "$(dc exec -T workspace git -C $wt rev-parse HEAD)" = "$wt_head" ] || fail "worktree lost"
[ "$(dc exec -T workspace git -C "/data/projects/client_02/project_b" rev-parse "$run_id")" = "$wt_head" ] || fail "worktree branch lost"

# Clean up test artefacts.
id=$(dc exec -T workspace t3 auth pairing list --json 2>/dev/null |
  python3 -c 'import json,sys; print(" ".join(x["id"] for x in json.load(sys.stdin) if x.get("label") == sys.argv[1]))' "$run_id-persist")
for i in $id; do dc exec -T workspace t3 auth pairing revoke "$i" >/dev/null 2>&1 || true; done
dc exec -T workspace sh -c "git -C '/data/projects/client_02/project_b' worktree remove $wt && git -C '/data/projects/client_02/project_b' update-ref -d refs/heads/$run_id $wt_head"

echo "T3 acceptance: PASS"
