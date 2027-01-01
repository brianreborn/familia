#!/bin/sh
# Stop the worker (loop, updater, guard, text/vision/audio servers) and release the wake lock.
HERE=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
. "$HERE/lib.sh"
source_tier
stop_pid() {
  if pid_alive "$2"; then p=$(cat "$2"); kill -CONT "$p" 2>/dev/null; kill "$p" 2>/dev/null && say "stopped $1 ($p)"; fi
  rm -f "$2"
}
stop_port() {
  if pid_alive "$2"; then p=$(cat "$2"); kill "$p" 2>/dev/null && say "stopped $1 ($p)"; fi
  for p in $(pgrep -f "llama-server .*--port $1" 2>/dev/null || true); do kill "$p" 2>/dev/null && say "stopped llama-server :$1 ($p)"; done
  rm -f "$2"
}
have tmux && tmux kill-session -t fw-swarm 2>/dev/null || true
for p in $(pgrep -f "$SWARM_DIR/swarm-pull loop" 2>/dev/null || true); do kill -CONT "$p" 2>/dev/null; kill "$p" 2>/dev/null && say "stopped swarm-pull ($p)"; done
rm -f "$FW_STATE/loop.pid" "$FW_STATE/paused"
[ "${1:-}" = --loop-only ] && { say "loop stopped"; exit 0; }
stop_pid updater "$FW_STATE/update.pid"
for p in $(pgrep -f "$FW_DIR/update-loop.sh" 2>/dev/null || true); do kill "$p" 2>/dev/null && say "stopped update-loop ($p)"; done
stop_pid guard "$FW_STATE/guard.pid"
NAME=$(worker_name 2>/dev/null || true)
TEXT_PORT=$(fw_text_port)
VIS_PORT=$(fw_vision_port "${NAME:-}")
AUD_PORT=$(fw_audio_port "${NAME:-}")
[ -s "$FW_STATE/text-port" ] && TEXT_PORT=$(cat "$FW_STATE/text-port")
[ -s "$FW_STATE/vision-port" ] && VIS_PORT=$(cat "$FW_STATE/vision-port")
[ -s "$FW_STATE/audio-port" ] && AUD_PORT=$(cat "$FW_STATE/audio-port")
stop_port "$TEXT_PORT" "$FW_STATE/llama.pid"
stop_port "$VIS_PORT" "$FW_STATE/vision.pid"
stop_port "$AUD_PORT" "$FW_STATE/audio.pid"
[ "${1:-}" = --keep-wake ] || { have termux-wake-unlock && termux-wake-unlock || true; }
say "stopped"
