#!/bin/sh
# Live desktop tails for SM11 smoke + scatter gdb (angel :0).
# Usage: sh gpu-legacy/scripts/debug-live-window.sh

LOG=${LOG:-/tmp/sm11-resume/lfm3-serve-smoke.log}
OUT=${OUT:-/tmp/sm11-resume/lfm3-serve-smoke.out}
GDB=${GDB_LOG:-/tmp/sm11-resume/gdb-scatter-events.log}
DISPLAY=${DISPLAY:-:0}
export DISPLAY
export XAUTHORITY=${XAUTHORITY:-/home/green/.Xauthority}

XT=/usr/local/bin/xterm
if [ ! -x "$XT" ]; then
  printf 'debug-live-window: need %s\n' "$XT" >&2
  exit 1
fi

exec "$XT" \
  -title 'SM11 smoke + gdb scatter (live)' \
  -geometry 132x48+40+20 \
  -fa Monospace -fs 10 \
  -e sh -c '
    printf "Following (close window to stop tail only):\n  %s\n  %s\n  %s\n\n" "'"$LOG"'" "'"$OUT"'" "'"$GDB"'"
    touch "'"$LOG"'" "'"$OUT"'" "'"$GDB"'"
  tail -n 25 -f "'"$LOG"'" "'"$OUT"'" "'"$GDB"'"
  '