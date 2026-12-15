#!/bin/sh
# Run in the workspace. Exercise the installed Codex helper without calling a model.
set -eu
test "$(id -u)" != 0
grep -Eq '^NoNewPrivs:[[:space:]]+1$' /proc/self/status
grep -Eq '^Seccomp:[[:space:]]+2$' /proc/self/status
grep -Eq '^CapEff:[[:space:]]+0+$' /proc/self/status
scratch=$(mktemp -d "$HOME/.sandbox-test.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
mkdir -p "$scratch/project/.git"
cd "$scratch/project"
echo sample > input
codex sandbox -c 'sandbox_mode="read-only"' -- sh -ec 'test "$(cat input)" = sample && ! touch forbidden 2>/dev/null'
test ! -e forbidden
codex sandbox -c 'sandbox_mode="workspace-write"' -- sh -ec '
  echo ok > output
  ! touch .git/forbidden 2>/dev/null
  ! touch ../forbidden 2>/dev/null
'
test "$(cat output)" = ok && test ! -e .git/forbidden && test ! -e ../forbidden || exit 1
echo "Codex sandbox: PASS"
