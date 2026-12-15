#!/bin/sh
# Install only this named profile. Never replace an administrator's policy.
set -eu
cd "$(dirname "$0")/.."
src=config/sandbox/aidev-workspace-v1
dst=/etc/apparmor.d/aidev-workspace-v1
[ "$(id -u)" = 0 ] || { echo "Run this installer through sudo." >&2; exit 1; }
[ -x /usr/sbin/apparmor_parser ] && [ -d /sys/kernel/security/apparmor ] || {
  echo "AppArmor is not active or its parser is missing." >&2; exit 1;
}
# Prepare a root-owned snapshot before validating or loading it.
tmp=$(mktemp /etc/apparmor.d/.aidev.XXXXXXXX)
trap 'rm -f "$tmp"' EXIT
cat "$src" > "$tmp"
echo "7faa4cd75771e98ac257e1233bd1ea66f54a506c7caf60fb86c83c2576f00827  $tmp" | sha256sum -c - >/dev/null
chmod 644 "$tmp"
/usr/sbin/apparmor_parser -Q -T "$tmp"
if [ -e "$dst" ] || [ -L "$dst" ]; then
  if [ ! -L "$dst" ] && cmp -s "$dst" "$tmp"; then
    echo "Identical policy already installed."
    exit 0
  fi
  echo "Existing profile differs. Refusing to overwrite." >&2
  exit 1
fi
ln -T "$tmp" "$dst"
if ! /usr/sbin/apparmor_parser -a -T "$dst"; then
  rm -f "$dst"
  exit 1
fi
