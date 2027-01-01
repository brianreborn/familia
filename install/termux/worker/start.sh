#!/bin/sh
# Start the worker stack: re-read MemAvailable, reserve the sidecar budget,
# preload as many primaries as the remaining budget allows (default text first),
# then guard, updater, swarm loop. Companions not preloaded stay on disk and
# are swapped in by ensure-role.sh (llama.cpp --models-max / LRU semantics).
# usage: sh start.sh
set -eu
HERE=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
. "$HERE/lib.sh"
source_libs
umask 077
mkdir -p "$SWARM_DIR/logs" "$FW_STATE"
[ -f "$SWARM_DIR/swarm-pull.conf" ] || die "no conf; run: sh $FW_DIR/setup.sh"
have termux-wake-lock && termux-wake-lock || warn "no termux-wake-lock; Android may kill the worker with the screen off"

NAME=$(host_name_resolve) || die "worker name unknown; run setup.sh or pass --name once"
TEXT_PORT=$(fw_text_port)
CHAT_PORT=$(fw_chat_port)
VIS_PORT=$(fw_vision_port "$NAME")
AUD_PORT=$(fw_audio_port "$NAME")
OMNI_PORT=$(fw_omni_port "$NAME")
for _p in "$TEXT_PORT" "$CHAT_PORT" "$VIS_PORT" "$OMNI_PORT"; do
  if fw_port_reserved "$_p"; then
    die "port $_p is reserved; set FW_PORT / FW_VISION_PORT / FW_AUDIO_PORT"
  fi
  if fw_port_busy "$_p"; then
    warn "port $_p is already bound; not killing the occupant (Polyglos / other familia services). Set FW_*_PORT to pick another."
  fi
done

AVAIL=$(mem_avail_mib)
TIER=$(stack_label "$AVAIL")
PRELOAD=$(preload_primaries "$AVAIL")
MMAX=$(models_max "$AVAIL")
REASON=$(stack_pick_reason "${AVAIL:--}" "$TIER")
TEXT_KEY=$(default_text_key)
say "MemAvailable ${AVAIL:--} MiB; sidecar budget $(sidecar_budget_mib) MiB; primary budget $(primary_budget_mib) MiB; models-max $MMAX"
say "preload: $PRELOAD  default text: $TEXT_KEY  label: $TIER"
say "$REASON"

wait_healthy() {
  _p=$1; _s=${2:-90}; _log=${3:-}
  _i=0
  while [ "$_i" -lt "$_s" ]; do
    llama_healthy "$_p" && return 0
    if [ -n "$_log" ] && [ -f "$_log" ]; then
      if grep -qiE 'unknown model architecture|failed to load|out of memory|OOM|error loading' "$_log" 2>/dev/null; then
        return 1
      fi
    fi
    sleep 2; _i=$((_i+1))
  done
  llama_healthy "$_p"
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

start_role() {
  # start_role KEY
  _key=$1
  _port=$(port_for "$_key") || { warn "no port for $_key"; return 1; }
  _script=$(script_for "$_key")
  _pidf=$(pidfile_for "$_key")
  _log=$(log_for "$_key")
  if fw_port_busy "$_port" && ! llama_healthy "$_port"; then
    warn "$_key skipped: :$_port is bound by something else"
    return 1
  fi
  if llama_healthy "$_port"; then
    say "$_key already healthy on :$_port"
    return 0
  fi
  [ -x "$_script" ] || { warn "no $_script; run setup.sh"; return 1; }
  if pid_alive "$_pidf"; then
    say "$_key starting (pid $(cat "$_pidf"))"
  else
    nohup "$_script" >> "$_log" 2>&1 &
    echo $! > "$_pidf"
    say "$_key started (pid $!, port $_port, class $(model_class "$_key"))"
  fi
  if wait_healthy "$_port" 90 "$_log"; then
    say "$_key healthy on 127.0.0.1:$_port"
    return 0
  fi
  warn "$_key not healthy after 180s; tail: $_log"
  grep -qi 'unknown model architecture' "$_log" 2>/dev/null && warn "installed llama-cpp does not recognize this model arch: 'pkg upgrade llama-cpp'"
  grep -qi 'vulkan' "$_log" 2>/dev/null && warn "if the log shows a Vulkan failure: sh $FW_DIR/setup.sh --cpu --no-pkg (CPU-only)"
  return 1
}

stop_key() {
  _key=$1
  _port=$(port_for "$_key") || return 0
  _pidf=$(pidfile_for "$_key")
  if pid_alive "$_pidf"; then kill "$(cat "$_pidf")" 2>/dev/null || true; fi
  for p in $(pgrep -f "llama-server .*--port $_port" 2>/dev/null || true); do kill "$p" 2>/dev/null || true; done
  rm -f "$_pidf"
}

# Default text (LFM3 on every tier) first; then companions listed in preload. LFM3 text is
# not preloaded. Sidecars are not started here (no weights yet); their budget is
# already reserved.
TEXT_OK=0
RESIDENT=""
VISION=off
AUDIO=off

if start_role "$TEXT_KEY"; then
  TEXT_OK=1
  RESIDENT="$TEXT_KEY"
else
  warn "default text $TEXT_KEY failed to load"
fi

if [ "$TEXT_OK" = 1 ]; then
  for _k in $PRELOAD; do
    [ "$_k" = "$TEXT_KEY" ] && continue
    [ "$(model_class "$_k")" = primary ] || continue
    if start_role "$_k"; then
      RESIDENT="$RESIDENT $_k"
      [ "$_k" = lfm3vl ] && VISION=on
      [ "$_k" = lfm3audio ] && AUDIO=on
    else
      warn "$_k failed to preload; leaving it on disk for ensure-role.sh"
      stop_key "$_k"
    fi
  done
fi

# Stop companions not in the resident set (do not kill an occupant we did not start
# if the port was already bound and we skipped).
case " $RESIDENT " in *" lfm3vl "*) ;; *)
  [ "$VISION" = on ] || stop_key lfm3vl
  ;;
esac
case " $RESIDENT " in *" lfm3audio "*) ;; *)
  [ "$AUDIO" = on ] || stop_key lfm3audio
  ;;
esac

printf '%s\n' "$TIER" > "$FW_STATE/tier"
printf '%s\n' "$REASON" > "$FW_STATE/reason"
printf '%s\n' "$TEXT_KEY" > "$FW_STATE/text-model"
printf '%s\n' "$VISION" > "$FW_STATE/vision"
printf '%s\n' "$AUDIO" > "$FW_STATE/audio"
printf '%s\n' "${AVAIL:--}" > "$FW_STATE/mem-mib"
printf '%s\n' "$TEXT_PORT" > "$FW_STATE/text-port"
printf '%s\n' "$CHAT_PORT" > "$FW_STATE/chat-port"
printf '%s\n' "$VIS_PORT" > "$FW_STATE/vision-port"
printf '%s\n' "$AUD_PORT" > "$FW_STATE/audio-port"
printf '%s\n' "$OMNI_PORT" > "$FW_STATE/omni-port"
printf '%s\n' "$PRELOAD" > "$FW_STATE/preload"
printf '%s\n' "$MMAX" > "$FW_STATE/models-max"
printf '%s\n' "$(sidecar_budget_mib)" > "$FW_STATE/sidecar-budget"
printf '%s\n' "$(primary_budget_mib)" > "$FW_STATE/primary-budget"
printf '%s\n' "$(echo "$RESIDENT" | sed 's/^ *//')" > "$FW_STATE/resident"

# guard
if pid_alive "$FW_STATE/guard.pid"; then say "guard running"
else
  nohup sh "$HERE/guard.sh" >> "$SWARM_DIR/logs/guard.log" 2>&1 &
  echo $! > "$FW_STATE/guard.pid"; say "guard started (pid $!)"
fi

# overlay + familia self-update (every 30 min by default)
if pid_alive "$FW_STATE/update.pid"; then say "updater running"
else
  nohup sh "$HERE/update-loop.sh" >> "$SWARM_DIR/logs/update.log" 2>&1 &
  echo $! > "$FW_STATE/update.pid"; say "updater started (pid $!, every ${FW_UPDATE_SEC:-1800}s)"
fi

# swarm loop (talks to the text server only)
if pid_alive "$FW_STATE/loop.pid"; then say "swarm loop already running (pid $(cat "$FW_STATE/loop.pid"))"
else
  if have tmux; then
    tmux kill-session -t fw-swarm 2>/dev/null || true
    tmux new-session -d -s fw-swarm "sh $SWARM_DIR/run-loop.sh >> $SWARM_DIR/logs/loop.log 2>&1"
    sleep 2; pgrep -f "$SWARM_DIR/swarm-pull loop" | head -n1 > "$FW_STATE/loop.pid" || true
    say "swarm loop in tmux session fw-swarm (attach: tmux attach -t fw-swarm)"
  else
    nohup sh "$SWARM_DIR/run-loop.sh" >> "$SWARM_DIR/logs/loop.log" 2>&1 &
    echo $! > "$FW_STATE/loop.pid"; say "swarm loop started (pid $!)"
  fi
fi
[ "$TEXT_OK" = 1 ] || exit 1
say "mode=$(cfg_get mode ?) name=$NAME label=$TIER text=$TEXT_KEY class=primary vision=$VISION audio=$AUDIO models-max=$MMAX. Check: sh $FW_DIR/doctor.sh"
