#!/bin/sh
# Run with sh. Keep the plugin cache read-only and share runtimes between clients.
set -eu
root=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
action=${1:-open}
case "$action" in
  install|setup|open|start|status|stop|restore) ;;
  *) echo "Expected install, setup, open, start, status, stop or restore." >&2; exit 2 ;;
esac
if [ "$#" -gt 0 ]; then shift; fi
usable() {
  "$1" -I -B -c 'import sqlite3,ssl,sys; sys.exit(sys.version_info < (3,11))' >/dev/null 2>&1
}
for exe in python3 python; do
  if command -v "$exe" >/dev/null 2>&1 && usable "$exe"; then
    exec "$exe" -B "$root/launch.py" "$action" "$@"
  fi
done

case "$(uname -s)" in
  Darwin) os=darwin; tools="$HOME/Library/Application Support/AgentIncubatorTools" ;;
  Linux) os=linux; tools="${XDG_DATA_HOME:-$HOME/.local/share}/agent-incubator-tools" ;;
  *) echo 'Install Python 3.11+ manually on this platform.' >&2; exit 1 ;;
esac
tools=${INCUBATOR_TOOLS_DIR:-$tools}
case "$tools" in /*) ;; *) echo 'Use an absolute INCUBATOR_TOOLS_DIR.' >&2; exit 1 ;; esac
case "$(uname -m)" in
  x86_64|amd64) arch=x64 ;;
  aarch64|arm64) arch=arm64 ;;
  *) echo 'Install Python 3.11+ manually on this architecture.' >&2; exit 1 ;;
esac
digest=''
while read -r kind platform sha url; do
  if [ "$kind" = python ] && [ "$platform" = "$os-$arch" ]; then
    digest=$sha
    break
  fi
done < "$root/runtimes.lock"
case "$url" in
  https://github.com/astral-sh/python-build-standalone/releases/download/*) ;;
  *) echo 'Invalid Python release. Reinstall Incubator.' >&2; exit 1 ;;
esac
printf '%s\n' "$digest" | grep -Eq '^[a-f0-9]{64}$' || exit 1
dest="$tools/python-$(printf '%.16s' "$digest")"
exe="$dest/python/bin/python3"
if ! usable "$exe"; then
  case "$action" in status|stop) echo 'Python unavailable. Run office.sh setup first.' >&2; exit 1 ;; esac
  if [ -e "$dest" ]; then echo "Incomplete runtime in $dest. Move it aside and retry setup." >&2; exit 1; fi
  (
    umask 077
    mkdir -p "$tools"
    work=$(mktemp -d "$tools/.setup-XXXXXXXX")
    trap 'rm -rf -- "$work"' EXIT
    echo 'Installing private Python for Incubator...' >&2
    curl --proto '=https' --proto-redir '=https' -fsSL --connect-timeout 20 --max-time 360 --retry 2 -o "$work/python.tar.gz" "$url"
    if command -v sha256sum >/dev/null; then
      actual=$(sha256sum < "$work/python.tar.gz")
    else
      actual=$(shasum -a 256 < "$work/python.tar.gz")
    fi
    if [ "${actual%% *}" != "$digest" ]; then echo 'Python checksum mismatch. Download discarded.' >&2; exit 1; fi
    mkdir "$work/runtime"
    tar -xzf "$work/python.tar.gz" -C "$work/runtime"
    candidate="$work/runtime/python/bin/python3"
    usable "$candidate" || { echo 'The downloaded Python failed its startup check.' >&2; exit 1; }
    "$candidate" -I -B -c 'import os,sys; os.rename(sys.argv[1],sys.argv[2])' "$work/runtime" "$dest" || usable "$exe"
  )
fi
exec "$exe" -B "$root/launch.py" "$action" "$@"
