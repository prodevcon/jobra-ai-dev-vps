#!/bin/bash
# Transfer only the committed project to WSL, never Windows credentials or runtime files.
set -euo pipefail
action=${1:-setup}
case "$action" in setup|doctor|update|import) ;; *) exit 2 ;; esac
if ! grep -qi 'microsoft.*WSL2' /proc/sys/kernel/osrelease; then
  echo 'Bitte eine Distribution mit WSL 2 verwenden. Siehe docs/windows.md.' >&2
  exit 1
fi
distro=${WSL_DISTRO_NAME:-deine Distribution}
# Check the selected local engine before asking to install packages or cloning.
if ! docker compose version >/dev/null 2>&1 || ! (
  . ./scripts/local-docker.sh
  [ "$(docker --host "$DOCKER_HOST" info --format '{{.OSType}}' 2>/dev/null)" = linux ]
); then
  echo "Docker mit Linux-Containern und Compose ist in $distro nicht erreichbar." >&2
  echo "Bei Docker Desktop unter Settings → Resources → WSL Integration den Schalter für $distro aktivieren." >&2
  echo 'Danach in PowerShell .\setup.ps1 erneut starten.' >&2
  exit 1
fi
if ! command -v git >/dev/null || ! command -v python3 >/dev/null; then
  if [ "$action" != setup ] || ! command -v apt-get >/dev/null; then
    echo "Bitte Git und Python 3 in $distro einrichten." >&2
    exit 1
  fi
  read -r -p "Git und Python 3 in $distro installieren? [j/N] " answer
  [ "$answer" = j ] || exit 1
  sudo apt-get update
  sudo apt-get install git python3
fi
target="$HOME/src/jobra-ai-dev"
if [[ "$PWD" != /mnt/* ]]; then
  target="$PWD"
else
  # For private SSH checkouts, pull from the local Windows clone. Its SSH
  # configuration and credentials stay on Windows.
  origin=$(git config --file .git/config --get remote.origin.url || true)
  if [[ "$origin" =~ ^([a-zA-Z0-9._-]+@)?[a-zA-Z0-9][a-zA-Z0-9.-]*:/?[a-zA-Z0-9._/-]+$ && "$origin" != *://* ]]; then
    origin="$PWD"
  elif [[ ! "$origin" =~ ^https://github\.com/[a-zA-Z0-9._-]+/[a-zA-Z0-9._-]+$ ]]; then
    echo 'Bitte GitHub über HTTPS, ein Git-Repository über SSH oder direkt WSL verwenden. Siehe docs/windows.md.' >&2
    exit 1
  fi
  if [ ! -e "$target" ] && [ "$action" = setup ]; then
    mkdir -p "$HOME/src"
    # Copy the selected branch through Git, independent of NTFS permissions
    # and the current default branch on the Git server.
    git clone --no-local --single-branch -- "$PWD" "$target"
    git -C "$target" remote set-url origin "$origin"
  fi
  if [ -L "$target" ]; then
    problem='Der Zielordner ist ein symbolischer Link.'
  elif [ ! -e "$target" ]; then
    problem='Der Zielordner existiert noch nicht. Starte zuerst die Einrichtung ohne -Action.'
  elif [ ! -d "$target/.git" ]; then
    problem='Der Zielordner existiert bereits, enthält aber keinen eigenen .git-Ordner.'
  elif [ "$(git -C "$target" remote get-url origin 2>/dev/null || true)" != "$origin" ]; then
    problem='Der Zielordner gehört zu einer anderen Git-Quelle oder hat kein origin-Remote.'
  else
    problem=''
  fi
  if [ -n "$problem" ]; then
    echo "Einrichtung in $distro abgebrochen: $problem" >&2
    echo "Ziel: $target" >&2
    echo 'Der vorhandene Ordner wird nicht verändert. Für eine neue Installation kannst du das Repository in Ubuntu in einen anderen Ordner klonen und dort ./setup.sh starten.' >&2
    echo 'Anleitung: docs/windows.md → Wenn es hakt.' >&2
    exit 1
  fi
fi
cd "$target"
echo "Installationsverzeichnis in $distro: $target"
# The wizard itself runs under Linux even when the user returns to PowerShell.
export JOBRA_POWERSHELL=1
if [ "$action" = import ]; then exec ./setup.sh --import-projects; fi
exec "./$action.sh"
