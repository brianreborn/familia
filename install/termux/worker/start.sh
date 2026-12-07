#!/bin/sh
# Start the worker stack: re-read MemAvailable, pick a tier, launch loopback
# llama servers (text, and vision/audio when the tier includes them), guard, updater, swarm loop.
# usage: sh start.sh
set -eu
HERE=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
. "$HERE/lib.sh"
source_tier
umask 077
mkdir -p "$SWARM_DIR/logs" "$FW_STATE"
[ -f "$SWARM_DIR/swarm-pull.conf" ] || die "no conf; run: sh $FW_DIR/setup.sh"
have termux-wake-lock && termux-wake-lock || warn "no termux-wake-lock; Android may kill the worker with the screen off"

NAME=$(worker_name 2>/dev/null || echo galaxy1)
TEXT_PORT=$(fw_text_port)
VIS_PORT=$(fw_vision_port "$NAME")
AUD_PORT=$(fw_audio_port "$NAME")

AVAIL=$(mem_avail_mib)
TIER=$(stack_pick "$AVAIL")
REASON=$(stack_pick_reason "${AVAIL:--}" "$TIER")
TEXT_KEY=$(stack_text_key "$TIER")
say "MemAvailable ${AVAIL:--} MiB; tier $TIER ($(stack_roles "$TIER"))"
say "$REASON"

wait_healthy() {
  # wait_healthy PORT SECONDS LOG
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

start_role() {
  # start_role ROLE PORT SCRIPT PIDFILE LOG
  _role=$1; _port=$2; _script=$3; _pidf=$4; _log=$5
  if llama_healthy "$_port"; then
    say "$_role already healthy on :$_port"
    return 0
  fi
  [ -x "$_script" ] || { warn "no $_script; run setup.sh"; return 1; }
  if pid_alive "$_pidf"; then
    say "$_role starting (pid $(cat "$_pidf"))"
  else
    nohup "$_script" >> "$_log" 2>&1 &
    echo $! > "$_pidf"
    say "$_role started (pid $!, port $_port)"
  fi
  if wait_healthy "$_port" 90 "$_log"; then
    say "$_role healthy on 127.0.0.1:$_port"
    return 0
  fi
  warn "$_role not healthy after 180s; tail: $_log"
  grep -qi 'unknown model architecture' "$_log" 2>/dev/null && warn "installed llama-cpp does not recognize this model arch: 'pkg upgrade llama-cpp'"
  grep -qi 'vulkan' "$_log" 2>/dev/null && warn "if the log shows a Vulkan failure: sh $FW_DIR/setup.sh --cpu --no-pkg (CPU-only)"
  return 1
}

stop_port() {
  # stop_port PORT PIDFILE
  if pid_alive "$2"; then kill "$(cat "$2")" 2>/dev/null || true; fi
  for p in $(pgrep -f "llama-server .*--port $1" 2>/dev/null || true); do kill "$p" 2>/dev/null || true; done
  rm -f "$2"
}

# Text server: LFM3, or MiniCPM5 at the bottom tier (and as a load-failure fallback).
TEXT_OK=0
if [ "$TEXT_KEY" = lfm3 ]; then
  if start_role text "$TEXT_PORT" "$SWARM_DIR/serve-text.sh" "$FW_STATE/llama.pid" "$SWARM_DIR/logs/llama-text.log"; then
    TEXT_OK=1
  else
    warn "LFM3 text failed to load; falling back to MiniCPM5-1B alone (dropping vision and audio)"
    stop_port "$TEXT_PORT" "$FW_STATE/llama.pid"
    TIER=minicpm5
    TEXT_KEY=minicpm5
    REASON="LFM3 text failed to load; fell back to MiniCPM5-1B alone. Original: $REASON"
    if start_role text "$TEXT_PORT" "$SWARM_DIR/serve-text-minicpm5.sh" "$FW_STATE/llama.pid" "$SWARM_DIR/logs/llama-text.log"; then
      TEXT_OK=1
    else
      warn "MiniCPM5 text also failed to load"
    fi
  fi
else
  if start_role text "$TEXT_PORT" "$SWARM_DIR/serve-text-minicpm5.sh" "$FW_STATE/llama.pid" "$SWARM_DIR/logs/llama-text.log"; then
    TEXT_OK=1
  fi
fi

VISION=off; AUDIO=off
if [ "$TEXT_OK" = 1 ] && [ "$TEXT_KEY" = lfm3 ] && stack_has_vision "$TIER"; then
  if start_role vision "$VIS_PORT" "$SWARM_DIR/serve-vision.sh" "$FW_STATE/vision.pid" "$SWARM_DIR/logs/llama-vision.log"; then
    VISION=on
  else
    warn "vision failed to load; continuing without it (and without audio)"
    stop_port "$VIS_PORT" "$FW_STATE/vision.pid"
    TIER=lfm3
    REASON="vision failed to load; dropped to LFM3 text only. Original: $REASON"
  fi
else
  stop_port "$VIS_PORT" "$FW_STATE/vision.pid"
fi

if [ "$TEXT_OK" = 1 ] && [ "$VISION" = on ] && stack_has_audio "$TIER"; then
  if start_role audio "$AUD_PORT" "$SWARM_DIR/serve-audio.sh" "$FW_STATE/audio.pid" "$SWARM_DIR/logs/llama-audio.log"; then
    AUDIO=on
  else
    warn "audio failed to load; continuing with LFM3 text + vision"
    stop_port "$AUD_PORT" "$FW_STATE/audio.pid"
    TIER=lfm3-vl
    REASON="audio failed to load; dropped audio. Original: $REASON"
  fi
else
  stop_port "$AUD_PORT" "$FW_STATE/audio.pid"
fi

printf '%s\n' "$TIER" > "$FW_STATE/tier"
printf '%s\n' "$REASON" > "$FW_STATE/reason"
printf '%s\n' "$TEXT_KEY" > "$FW_STATE/text-model"
printf '%s\n' "$VISION" > "$FW_STATE/vision"
printf '%s\n' "$AUDIO" > "$FW_STATE/audio"
printf '%s\n' "${AVAIL:--}" > "$FW_STATE/mem-mib"
printf '%s\n' "$TEXT_PORT" > "$FW_STATE/text-port"
printf '%s\n' "$VIS_PORT" > "$FW_STATE/vision-port"
printf '%s\n' "$AUD_PORT" > "$FW_STATE/audio-port"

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
say "mode=$(cfg_get mode ?) name=$NAME tier=$TIER text=$TEXT_KEY vision=$VISION audio=$AUDIO. Check: sh $FW_DIR/doctor.sh"
