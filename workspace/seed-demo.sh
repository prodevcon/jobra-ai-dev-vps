#!/bin/sh
# Create synthetic demo repositories. Idempotent: existing repos are never touched.
set -eu
base=${1:?usage: seed-demo <projects-dir> <profile-dir>}
profile=${2:?missing profile directory}

# Accept group, project, filename, text and legacy path. Print only pending IDs.
seed() {
  target="$base/$1/$2"
  pending="$profile/.pending-$2"
  if [ -L "$base/$1" ] || [ -L "$target" ] || [ -e "$base/$5" ] || [ -L "$base/$5" ]; then
    return
  fi
  if [ -e "$target" ]; then
    # The bridge verifies the checkout identity immediately before registration.
    if [ -f "$pending" ] && [ ! -L "$pending" ] && [ -d "$target/.git" ] && [ ! -L "$target/.git" ]; then
      printf '%s ' "$1/$2"
    fi
    return
  fi
  mkdir -p "$base/$1"
  # Publish the checkout only after the registration marker is complete.
  dir=$(mktemp -d "$base/$1/.seed.XXXXXXXX")
  trap 'rm -rf -- "$dir"' EXIT
  git -C "$dir" init -q -b main
  # Host and container cannot see each other's linked worktree paths.
  git -C "$dir" config --local gc.worktreePruneExpire never
  printf '%s\n' "$4" > "$dir/$3"
  git -C "$dir" add -- "$3"
  git -C "$dir" -c user.name=demo -c user.email=demo@example.invalid commit -q -m "Initial demo content"
  git -C "$dir" config --local aidev.demoRoot "$(git -C "$dir" rev-parse HEAD)"
  rm -f -- "$pending"
  (set -C; stat -c '%i:%w' "$dir/.git" > "$pending")
  mv -nT -- "$dir" "$target"
  [ ! -d "$dir" ] || exit 1
  trap - EXIT
  printf '%s ' "$1/$2"
}

seed client_01 project_a wrap.py 'def wrap(text, width=40):
    """Return text wrapped to width."""
    import textwrap
    return textwrap.fill(text, width)' 'Kunde #1/Projekt A'
seed client_02 project_b README.md '# Projekt B

Beispielprojekt für Kunde 02.' 'Kunde #2/Projekt B'
