#!/bin/sh
# Thermal/battery guard. Pauses the swarm-pull loop (SIGSTOP) when hot or low on battery and not charging; resumes (SIGCONT) when cool.
# Caveat: a pause mid-job keeps the claim lease ticking (default 2 h); swarm-pull re-heartbeats on resume.
# Env: FW_MAX_TEMP_C=42 FW_RESUME_TEMP_C=38 FW_MIN_BATT=20 FW_RESUME_BATT=25 FW_GUARD_SEC=60
HERE=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
. "$HERE/lib.sh"
MAXT=${FW_MAX_TEMP_C:-42}; RT=${FW_RESUME_TEMP_C:-38}; MINB=${FW_MIN_BATT:-20}; RB=${FW_RESUME_BATT:-25}; SEC=${FW_GUARD_SEC:-60}
num_ge() { awk -v a="$1" -v b="$2" 'BEGIN{exit !(a>=b)}'; }
num_le() { awk -v a="$1" -v b="$2" 'BEGIN{exit !(a<=b)}'; }
loop_pids() { pgrep -f "$SWARM_DIR/swarm-pull loop" 2>/dev/null; }
echo "guard: start $(date +%H:%M:%S) maxT=$MAXT resumeT=$RT minB=$MINB"
while :; do
  # shellcheck disable=SC2046
  set -- $(battery_read); T=$1; P=$2; S=$3
  hot=0; low=0; cool=1; ok=1
  case "$T" in -|"") ;; *) num_ge "$T" "$MAXT" && hot=1; num_le "$T" "$RT" || cool=0 ;; esac
  case "$S" in CHARGING|FULL) chg=1 ;; *) chg=0 ;; esac
  case "$P" in -|"") ;; *) [ "$chg" = 0 ] && [ "$P" -lt "$MINB" ] && low=1; [ "$chg" = 0 ] && [ "$P" -lt "$RB" ] && ok=0 ;; esac
  if [ -f "$FW_STATE/paused" ]; then
    if [ "$cool" = 1 ] && [ "$ok" = 1 ]; then
      for p in $(loop_pids); do kill -CONT "$p" 2>/dev/null; done; rm -f "$FW_STATE/paused"
      echo "guard: RESUME $(date +%H:%M:%S) temp=$T batt=$P $S"
    fi
  elif [ "$hot" = 1 ] || [ "$low" = 1 ]; then
    for p in $(loop_pids); do kill -STOP "$p" 2>/dev/null; done; : > "$FW_STATE/paused"
    echo "guard: PAUSE $(date +%H:%M:%S) temp=$T batt=$P $S"
  fi
  [ -n "${FW_GUARD_ONCE:-}" ] && exit 0
  sleep "$SEC"
done
