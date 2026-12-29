#!/bin/sh
set -eu
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
case "$(uname -s)" in
  Darwin) INCUBATOR_DATA_DIR="$HOME/Library/Application Support/AgentIncubator-RC4" ;;
  Linux) INCUBATOR_DATA_DIR="$HOME/.local/share/agent-incubator-rc4" ;;
  *) echo 'Use the Windows .cmd launchers on Windows.' >&2; exit 1 ;;
esac
export INCUBATOR_DATA_DIR INCUBATOR_NO_UPDATE_CHECK=1 INCUBATOR_NO_PRICE_CHECK=1
action=stop
if [ "$action" = open ] && [ "${INCUBATOR_TEST_NO_BROWSER:-}" = 1 ]; then action=start; fi
exec sh "$here/app/office.sh" "$action" --port 8774
