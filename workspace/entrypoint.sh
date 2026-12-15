#!/bin/bash
# Seed demo repositories if requested, then run T3 Code as the foreground process.
set -eu
if [ "$(stat -c %u /data/projects)" != "$(id -u)" ] || [ ! -w /data/projects ] || [ ! -x /data/projects ]; then
  echo "Workspace requires its own writable ./data/projects directory. Check the image UID and host owner." >&2
  exit 1
fi
# Publish the complete npm prefix atomically before installing plugins. Manual
# provider updates live in the profile volume and must survive image rebuilds.
if [ -L "$NPM_CONFIG_PREFIX" ]; then
  echo "The provider installation directory cannot be a symbolic link." >&2
  exit 1
fi
if [ ! -e "$NPM_CONFIG_PREFIX" ]; then
  stage=$(mktemp -d "$HOME/.aidev-cli.XXXXXXXX")
  trap 'rm -rf -- "$stage"' EXIT
  cp -R /opt/aidev-cli/. "$stage/"
  mv -T "$stage" "$NPM_CONFIG_PREFIX"
  trap - EXIT
fi
/usr/local/bin/sync-tools --startup
mkdir -p "$T3CODE_HOME"
node /opt/project-folders.mjs
# Include unfinished demo registrations from an interrupted first boot.
demos=
if [ "${AIDEV_SEED_DEMO:-0}" = 1 ]; then
  demos=$(seed-demo /data/projects "$T3CODE_HOME")
fi
if [ "${AIDEV_BOARD:-0}" = 1 ]; then
  AIDEV_PENDING_DEMOS="$demos" node /opt/bridge.mjs &
fi
if [ "${AIDEV_PAIRING:-0}" = 1 ]; then
  node /opt/pair.mjs &
fi
# `t3 serve` prints a one-time startup pairing token, link and QR code to stdout.
# Keep them out of container logs; owners mint their own with `t3 auth pairing create`.
exec t3 serve --mode web --host 0.0.0.0 --port "$T3_PORT" --base-dir "$T3CODE_HOME" --no-browser /data/projects \
  > >(grep --line-buffered -v -e '^Token:' -e '^Pairing URL:' -e '^App link:' -e '█' -e '▀' -e '▄') 2>&1
