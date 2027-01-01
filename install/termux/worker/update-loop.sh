#!/bin/sh
# Timer sidecar: every FW_UPDATE_SEC seconds (default 1800) run update.sh.
# Started by start.sh. First update waits a full interval so setup is not repeated immediately.
HERE=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
. "$HERE/lib.sh"
SEC=${FW_UPDATE_SEC:-1800}
mkdir -p "$SWARM_DIR/logs"
say "update loop every ${SEC}s"
while :; do
  sleep "$SEC"
  sh "$HERE/update.sh" >> "$SWARM_DIR/logs/update.log" 2>&1 || true
done
