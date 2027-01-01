#!/bin/sh
# Load a catalog key on demand (vision, audio, or explicit LFM3 text).
# Reuses familia llama.cpp --models-max / POST /models/load LRU semantics
# (scripts/proto_chat.sh, DESIGN.md MODELS_MAX) across separate loopback
# llama-server processes, because VL/audio need their own --mmproj.
# Evicts LRU primaries only. Sidecars are never evicted by a primary swap.
# usage: sh ensure-role.sh KEY
set -eu
HERE=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
. "$HERE/lib.sh"
source_libs
umask 077
KEY=${1:-}
[ -n "$KEY" ] || die "usage: sh ensure-role.sh KEY"
CLS=$(model_class "$KEY") || die "unknown model key $KEY"

NAME=$(host_name_resolve) || NAME=$(cfg_get name "")
TEXT_PORT=$(fw_text_port)
[ -s "$FW_STATE/text-port" ] && TEXT_PORT=$(cat "$FW_STATE/text-port")
CHAT_PORT=$(fw_chat_port)
[ -s "$FW_STATE/chat-port" ] && CHAT_PORT=$(cat "$FW_STATE/chat-port")
VIS_PORT=$(fw_vision_port "$NAME")
[ -s "$FW_STATE/vision-port" ] && VIS_PORT=$(cat "$FW_STATE/vision-port")
AUD_PORT=$(fw_audio_port "$NAME")
[ -s "$FW_STATE/audio-port" ] && AUD_PORT=$(cat "$FW_STATE/audio-port")
OMNI_PORT=$(fw_omni_port "$NAME")
[ -s "$FW_STATE/omni-port" ] && OMNI_PORT=$(cat "$FW_STATE/omni-port")

resident_read() {
  if [ -s "$FW_STATE/resident" ]; then
    tr ',;' '  ' < "$FW_STATE/resident"
  fi
}

resident_write() {
  printf '%s\n' "$(echo "$1" | sed 's/^ *//;s/ *$//')" > "$FW_STATE/resident"
}

script_for() {
  case "$1" in
    minicpm5) echo "$SWARM_DIR/serve-text-minicpm5.sh" ;;
    lfm3|lfm3coder) echo "$SWARM_DIR/serve-coder.sh" ;;
    lfm3chat) echo "$SWARM_DIR/serve-chat.sh" ;;
    lfm3vl) echo "$SWARM_DIR/serve-vision.sh" ;;
    lfm3omni) echo "$SWARM_DIR/serve-omni.sh" ;;
    lfm3audio) echo "$SWARM_DIR/serve-audio.sh" ;;
    *) echo "$SWARM_DIR/serve-$1.sh" ;;
  esac
}

port_for() {
  case "$1" in
    minicpm5|lfm3|lfm3coder) echo "$TEXT_PORT" ;;
    lfm3chat) echo "$CHAT_PORT" ;;
    lfm3vl) echo "$VIS_PORT" ;;
    lfm3omni) echo "$OMNI_PORT" ;;
    lfm3audio) echo "$AUD_PORT" ;;
    *) return 1 ;;
  esac
}

pidfile_for() {
  case "$1" in
    minicpm5|lfm3|lfm3coder) echo "$FW_STATE/llama.pid" ;;
    lfm3chat) echo "$FW_STATE/chat.pid" ;;
    lfm3vl) echo "$FW_STATE/vision.pid" ;;
    lfm3omni) echo "$FW_STATE/omni.pid" ;;
    lfm3audio) echo "$FW_STATE/audio.pid" ;;
    *) echo "$FW_STATE/$1.pid" ;;
  esac
}

log_for() {
  case "$1" in
    minicpm5|lfm3|lfm3coder) echo "$SWARM_DIR/logs/llama-text.log" ;;
    lfm3chat) echo "$SWARM_DIR/logs/llama-chat.log" ;;
    lfm3vl) echo "$SWARM_DIR/logs/llama-vision.log" ;;
    lfm3omni) echo "$SWARM_DIR/logs/llama-omni.log" ;;
    lfm3audio) echo "$SWARM_DIR/logs/llama-audio.log" ;;
    *) echo "$SWARM_DIR/logs/llama-$1.log" ;;
  esac
}

stop_key() {
  _k=$1
  _p=$(port_for "$_k") || return 0
  _pf=$(pidfile_for "$_k")
  if pid_alive "$_pf"; then kill "$(cat "$_pf")" 2>/dev/null || true; fi
  for p in $(pgrep -f "llama-server .*--port $_p" 2>/dev/null || true); do
    kill "$p" 2>/dev/null || true
  done
  rm -f "$_pf"
  say "evicted primary $_k from :$_p"
}

start_key() {
  _k=$1
  _p=$(port_for "$_k") || die "no port for $_k"
  _script=$(script_for "$_k")
  _pf=$(pidfile_for "$_k")
  _log=$(log_for "$_k")
  [ -x "$_script" ] || die "no $_script; run setup.sh"
  if llama_healthy "$_p"; then
    say "$_k already healthy on :$_p"
    return 0
  fi
  # Text models share a port: stop the other text primary first.
  case "$_k" in
    minicpm5) stop_key lfm3; stop_key lfm3coder ;;
    lfm3|lfm3coder) stop_key minicpm5 ;;
  esac
  mkdir -p "$(dirname "$_log")"
  nohup "$_script" >> "$_log" 2>&1 &
  echo $! > "$_pf"
  say "started $_k (pid $!, port $_p)"
  _i=0
  while [ "$_i" -lt 90 ]; do
    llama_healthy "$_p" && { say "$_k healthy on 127.0.0.1:$_p"; return 0; }
    if [ -f "$_log" ] && grep -qiE 'unknown model architecture|failed to load|out of memory|OOM|error loading' "$_log" 2>/dev/null; then
      warn "$_k failed to load; see $_log"
      return 1
    fi
    sleep 2
    _i=$((_i+1))
  done
  llama_healthy "$_p"
}

if [ "$CLS" = sidecar ]; then
  say "sidecar $KEY is always-resident (separate budget); nothing to evict"
  exit 0
fi

LOADED=$(resident_read)
AVAIL=$(mem_avail_mib)
# Vision switch (large/medium tiers): stop the text primary, start lfm3vl on the vision port.
# Refused when the tier has no vision profile or the RAM budget does not fit.
if [ "$KEY" = lfm3vl ]; then
  VCHK=$(vision_switch_check "${AVAIL:-}" "$LOADED") || { say "$VCHK"; die "vision switch refused"; }
  say "$VCHK"
  VSTOP=$(printf '%s\n' "$VCHK" | sed -n 's/.* stop=\([^ ]*\).*/\1/p')
  for k in $(printf '%s' "$VSTOP" | tr ',' ' '); do
    stop_key "$k"
    LOADED=$(printf '%s' " $LOADED " | sed "s/ $k / /g")
  done
  resident_write "$LOADED"
  AVAIL=$(mem_avail_mib)
fi
PLAN=$(swap_plan "$KEY" "$LOADED" "${AVAIL:-}") || {
  say "$PLAN"
  die "cannot load $KEY"
}
say "$PLAN"
# parse evict=a,b
EVICT=$(printf '%s\n' "$PLAN" | sed -n 's/.*evict=\([^ ]*\).*/\1/p')
LOAD=$(printf '%s\n' "$PLAN" | sed -n 's/.*load=\([^ ]*\).*/\1/p')
NEW=$LOADED
if [ -n "$EVICT" ]; then
  for k in $(printf '%s' "$EVICT" | tr ',' ' '); do
    [ -n "$k" ] || continue
    [ "$(model_class "$k")" = primary ] || { warn "refusing to evict non-primary $k"; continue; }
    stop_key "$k"
    NEW=$(printf '%s' " $NEW " | sed "s/ $k / /g")
  done
fi
if [ -n "$LOAD" ]; then
  start_key "$LOAD" || die "failed to start $LOAD"
  case " $NEW " in *" $LOAD "*) ;; *) NEW="$NEW $LOAD" ;; esac
fi
resident_write "$NEW"
# refresh flags
TEXT_KEY=$(cfg_get text-model "$(default_text_key)")
case " $NEW " in
  *" lfm3 "*) TEXT_KEY=lfm3 ;;
  *" minicpm5 "*) TEXT_KEY=minicpm5 ;;
esac
printf '%s\n' "$TEXT_KEY" > "$FW_STATE/text-model"
case " $NEW " in *" lfm3vl "*) echo on ;; *) echo off ;; esac > "$FW_STATE/vision"
case " $NEW " in *" lfm3audio "*) echo on ;; *) echo off ;; esac > "$FW_STATE/audio"
printf '%s\n' "$(echo "$PLAN" | sed 's/^.*reason=//')" > "$FW_STATE/reason"
say "resident:$(echo "$NEW" | sed 's/^ *//')"
