#!/bin/sh
# Open a desktop xterm that follows LFM3 / SM11 smoke logs (operator on angel :0).
# Usage: sh gpu-legacy/scripts/smoke-live-window.sh
#   LOG=/tmp/sm11-resume/lfm3-serve-smoke.log OUT=/tmp/sm11-resume/lfm3-serve-smoke.out

LOG=${LOG:-/tmp/sm11-resume/lfm3-serve-smoke.log}
OUT=${OUT:-/tmp/sm11-resume/lfm3-serve-smoke.out}
DISPLAY=${DISPLAY:-:0}
export DISPLAY
export XAUTHORITY=${XAUTHORITY:-/home/green/.Xauthority}

XT=/usr/local/bin/xterm
if [ ! -x "$XT" ]; then
  printf 'smoke-live-window: need %s on PATH\n' "$XT" >&2
  exit 1
fi

exec "$XT" \
  -title 'LFM3 SM11 smoke (live)' \
  -geometry 132x45+60+40 \
  -fa Monospace -fs 10 \
  -e sh -c '
    printf "Following:\n  %s\n  %s\n\n(Close window to stop tail; server keeps running.)\n\n" "'"$LOG"'" "'"$OUT"'"
    touch "'"$LOG"'" "'"$OUT"'"
    tail -n 40 -f "'"$LOG"'" "'"$OUT"'"
  '