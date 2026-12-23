#!/bin/sh
# Visible heartbeat while lfm3-serve-smoke waits on a slow G84 decode.
# Writes to PROGRESS (default stderr) every INTERVAL seconds.
#
# Usage:
#   sh gpu-legacy/scripts/smoke-progress-watch.sh &
#   LOG=/tmp/sm11-resume/lfm3-serve-smoke.log PORT=18210 ...

set -eu
LOG=${LOG:-/tmp/sm11-resume/lfm3-serve-smoke.log}
PORT=${PORT:-18210}
INTERVAL=${INTERVAL:-15}
PROGRESS=${PROGRESS:-/tmp/sm11-resume/smoke-progress.txt}
FAMILIA=${FAMILIA:-$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)}
PYTHON=${PYTHON:-/home/green/.pyenv/versions/3.11.15/bin/python3.11}
KEYFILE="${XDG_CONFIG_HOME:-$HOME/.config}/familia/instances/$PORT/api-keys"

KEY=$("$PYTHON" -c "import sys; sys.path.insert(0, sys.argv[1]); import familia_auth; print(familia_auth._read(sys.argv[2]))" \
  "$FAMILIA/scripts" "$KEYFILE" 2>/dev/null) || KEY=

log_line() {
  # shellcheck disable=SC2129
  printf '%s %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$1" | tee -a "$PROGRESS"
}

log_line "watch: LOG=$LOG PORT=$PORT interval=${INTERVAL}s (tail this file in Konsole)"

while :; do
  bytes=0
  lines=0
  mtime='?'
  if [ -f "$LOG" ]; then
    bytes=$(wc -c <"$LOG" | tr -d ' ')
    lines=$(wc -l <"$LOG" | tr -d ' ')
    mtime=$(stat -f '%Sm' -t '%H:%M:%S' "$LOG" 2>/dev/null || stat -c '%y' "$LOG" 2>/dev/null | cut -c12-19)
  fi
  srv='down'
  if curl -sf --max-time 2 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
    srv='up'
  fi
  slot=''
  if [ -n "$KEY" ] && [ "$srv" = up ]; then
    slot=$(curl -sf --max-time 3 -H "Authorization: Bearer $KEY" \
      "http://127.0.0.1:$PORT/slots" 2>/dev/null \
      | "$PYTHON" -c "
import json,sys
try:
    d=json.load(sys.stdin)
except Exception:
    sys.exit(0)
for s in d if isinstance(d,list) else d.get('slots',[]):
    if not isinstance(s,dict): continue
    print('slot%d n_ctx=%s n_prompt=%s n_rest=%s idle=%s' % (
        s.get('id',0), s.get('n_ctx','?'), s.get('n_prompt_tokens_processed','?'),
        s.get('n_remaining_tokens','?'), s.get('is_processing', s.get('state','?'))))
" 2>/dev/null | tr '\n' '; ')
  fi
  last=$(tail -1 "$LOG" 2>/dev/null | cut -c1-120)
  log_line "health=$srv log=${bytes}B/${lines}L mtime=$mtime ${slot}last=${last}"
  sleep "$INTERVAL"
done