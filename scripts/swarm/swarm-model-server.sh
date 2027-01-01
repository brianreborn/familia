#!/bin/sh
# swarm-model-server.sh: run the swarm loop's local model server (llama-server) and
# restart it when it exits. OPT-IN: nothing installs, enables or starts this.
#
# Usage:
#   sh scripts/swarm/swarm-model-server.sh [--dry-run] [--once]
#     --dry-run  print the llama-server command and exit (starts nothing)
#     --once     run the server once in the foreground (for systemd Restart=)
#     (default)  plain supervisor: run, and on exit wait and restart, with backoff
#
# Settings (environment, or the file in SWARM_MODEL_ENV, default
# ${XDG_CONFIG_HOME:-$HOME/.config}/familia/swarm-model.env, KEY=VALUE lines):
#   SWARM_MODEL_GGUF        model file (required)
#   SWARM_LLAMA_SERVER      llama-server binary (required)
#   SWARM_MODEL_KEY_FILE    API key file passed as --api-key-file (required, not group/world readable)
#   SWARM_MODEL_PORT        loopback port (default 18114); bind is always 127.0.0.1
#   SWARM_MODEL_PURPOSE     pr-review (default), triage, chat or code: every other
#                           llama-server flag (context, threads, reasoning) comes from
#                           that purpose's profile in config/model-serving.json, the one
#                           source the qualification gate checks (docs/model-qualification.md)
#   SWARM_MODEL_RESTART_MAX restarts before giving up, 0 = unlimited (default 0)
#   SWARM_MODEL_BACKOFF_MAX longest wait between restarts in seconds (default 60)
# systemd --user unit: packaging/systemd-user/familia-swarm-model.service.
# Docs: docs/swarm-model-server.md. Never point this at a GPU it must not use.
set -eu
MODE=loop
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run|-n) MODE=dry ;;
    --once) MODE=once ;;
    -h|--help) sed -n '2,24p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) printf 'swarm-model-server: unknown arg %s\n' "$1" >&2; exit 2 ;;
  esac
  shift
done
say() { printf 'swarm-model-server: %s\n' "$*" >&2; }
die() { say "error: $1"; exit "${2:-1}"; }

ENVF=${SWARM_MODEL_ENV:-${XDG_CONFIG_HOME:-$HOME/.config}/familia/swarm-model.env}
if [ -f "$ENVF" ]; then
  # KEY=VALUE only, for the SWARM_ names this script reads; never sourced as shell.
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
      SWARM_MODEL_GGUF=*|SWARM_LLAMA_SERVER=*|SWARM_MODEL_KEY_FILE=*|SWARM_MODEL_PORT=*|\
SWARM_MODEL_PURPOSE=*|SWARM_MODEL_RESTART_MAX=*|SWARM_MODEL_BACKOFF_MAX=*)
        k=${line%%=*}; v=${line#*=}
        eval "_cur=\${$k:-}"
        [ -n "$_cur" ] || export "$k=$v" ;;
    esac
  done < "$ENVF"
fi

GGUF=${SWARM_MODEL_GGUF:-}
BIN=${SWARM_LLAMA_SERVER:-}
KEYF=${SWARM_MODEL_KEY_FILE:-}
PORT=${SWARM_MODEL_PORT:-18114}
PURPOSE=${SWARM_MODEL_PURPOSE:-pr-review}
RMAX=${SWARM_MODEL_RESTART_MAX:-0}
BMAX=${SWARM_MODEL_BACKOFF_MAX:-60}
for n in "$PORT" "$RMAX" "$BMAX"; do
  case "$n" in ''|*[!0-9]*) die "numeric setting expected, got '$n'" 2 ;; esac
done
[ -n "$GGUF" ] || die "SWARM_MODEL_GGUF is not set" 2
[ -n "$BIN" ] || die "SWARM_LLAMA_SERVER is not set" 2
[ -n "$KEYF" ] || die "SWARM_MODEL_KEY_FILE is not set (the server never runs without a key)" 2

[ -z "${SWARM_MODEL_CTX:-}${SWARM_MODEL_THREADS:-}" ] || \
  die "SWARM_MODEL_CTX/SWARM_MODEL_THREADS are gone; set server flags in config/model-serving.json" 2
QUALIFY="$(dirname -- "$0")/../models/qualify.py"
# Flags are plain words (no spaces or quotes): the profile loader refuses
# bind, port, model and key flags, and the word split below is intended.
PROFILE=$(python3 "$QUALIFY" profile --purpose "$PURPOSE" --format args) || \
  die "no serving profile for $PURPOSE in config/model-serving.json" 2
case "$PROFILE" in *"'"*|*'"'*) die "serving profile flags must be plain words" 2 ;; esac
set -f   # the profile is word-split on purpose, never glob-expanded (N5)
# shellcheck disable=SC2086
set -- "$BIN" -m "$GGUF" --host 127.0.0.1 --port "$PORT" $PROFILE --api-key-file "$KEYF"
set +f
if [ "$MODE" = dry ]; then
  printf '%s\n' "$*"
  exit 0
fi
[ -f "$GGUF" ] || die "model file not found: $GGUF" 66
[ -x "$BIN" ] || die "llama-server not executable: $BIN" 66
[ -f "$KEYF" ] || die "key file not found: $KEYF" 66
_mode=$(ls -ln "$KEYF" | cut -c5-10)
case "$_mode" in ------) ;; *) die "key file is group/world accessible; chmod 600 it" 77 ;; esac

port_busy() {
  python3 -c 'import socket,sys
s=socket.socket(); s.settimeout(1)
sys.exit(0 if s.connect_ex(("127.0.0.1", int(sys.argv[1]))) == 0 else 1)' "$PORT"
}

_child=
_stop() {
  [ -z "$_child" ] || kill -TERM "$_child" 2>/dev/null || true
  [ -z "$_child" ] || wait "$_child" 2>/dev/null || true
  exit 143
}
trap _stop TERM INT HUP

run_once() {
  if port_busy; then
    say "port $PORT is already held by another process; not starting a second server"
    return 75
  fi
  # Idle priority (nice 19 Linux/Termux, 20 BSD; ionice idle where present).
  case "$(uname -s)" in Linux) _n=19 ;; *) _n=20 ;; esac
  if command -v ionice >/dev/null 2>&1; then
    ionice -c3 nice -n "$_n" "$@" &
  else
    nice -n "$_n" "$@" &
  fi
  _child=$!
  _rc=0; wait "$_child" || _rc=$?
  _child=
  return "$_rc"
}

if [ "$MODE" = once ]; then
  _rc=0; run_once "$@" || _rc=$?
  exit "$_rc"
fi

n=0; wait_s=1
while :; do
  _t0=$(date +%s)
  _rc=0; run_once "$@" || _rc=$?
  n=$((n + 1))
  # A run that stayed up a minute resets the backoff.
  [ $(( $(date +%s) - _t0 )) -lt 60 ] || wait_s=1
  if [ "$RMAX" -gt 0 ] && [ "$n" -gt "$RMAX" ]; then
    die "server exited (rc $_rc) $n times; giving up (SWARM_MODEL_RESTART_MAX=$RMAX)" 1
  fi
  say "server exited (rc $_rc); restart $n in ${wait_s}s"
  sleep "$wait_s" &
  _child=$!; wait "$_child" || true; _child=
  wait_s=$((wait_s * 2)); [ "$wait_s" -le "$BMAX" ] || wait_s=$BMAX
done
