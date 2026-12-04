#!/bin/sh
set -eu
MONITOR_DIRECTORY=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec python3 "$MONITOR_DIRECTORY/replication_monitor.py" --config "$MONITOR_DIRECTORY/config.json" "$@"
