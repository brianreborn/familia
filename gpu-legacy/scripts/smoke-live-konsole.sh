#!/bin/sh
# Open a visible Konsole tab/window tailing the active LFM3 smoke log (Plasma on :0).
#
# llama-server stdout+stderr (entire process tree under nv_sglrun) append to LOG:
#   default smoke: LOG=/tmp/sm11-resume/lfm3-serve-smoke.log
# Smoke script status lines (health OK, curl errors): usually redirected to OUT.
#
# Usage:
#   sh gpu-legacy/scripts/smoke-live-konsole.sh
#   LOG=/tmp/foo.log OUT=/tmp/foo.out sh gpu-legacy/scripts/smoke-live-konsole.sh

LOG=${LOG:-/tmp/sm11-resume/lfm3-serve-smoke.log}
OUT=${OUT:-/tmp/sm11-resume/lfm3-serve-smoke.out}
DISPLAY=${DISPLAY:-:0}
export DISPLAY

if [ -x /usr/local/bin/konsole ]; then
  exec /usr/local/bin/konsole \
    --new-tab \
    -p "tabtitle=LFM3 llama-server live" \
  -e sh -c '
    printf "llama-server + ggml-sm11 (nv_sglrun child) -> %s\n" "'"$LOG"'"
    printf "smoke script stderr when wrapped -> %s\n\n" "'"$OUT"'"
    printf "Process tree: lfm3-serve-smoke.sh -> nv_sglrun -> llama-server :18210\n\n"
    touch "'"$LOG"'" "'"$OUT"'"
    tail -n 50 -f "'"$LOG"'" "'"$OUT"'"
  '
fi

if [ -x /usr/local/bin/xterm ]; then
  export XAUTHORITY=${XAUTHORITY:-/home/green/.Xauthority}
  exec /usr/local/bin/xterm -title 'LFM3 llama-server live' -fa Monospace -fs 10 \
    -e sh -c 'tail -n 50 -f "'"$LOG"'" "'"$OUT"'"'
fi

printf 'smoke-live-konsole: need konsole or xterm\n' >&2
exit 1