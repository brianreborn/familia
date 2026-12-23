#!/bin/sh
# Sensible terminal env for SSH sessions (not vidcontrol — that is the client window size).
# Add to ~/.profile or: eval "$(sh gpu-legacy/scripts/angel-ssh-tty-env.sh)"
export TERM=${TERM:-xterm-256color}
if command -v resize >/dev/null 2>&1 && [ -t 0 ]; then
  eval "$(resize -u 2>/dev/null)" || true
fi
export COLUMNS=${COLUMNS:-$(stty size 2>/dev/null | awk '{print $2}')}
export LINES=${LINES:-$(stty size 2>/dev/null | awk '{print $1}')}
printf 'export TERM=%s COLUMNS=%s LINES=%s\n' "$TERM" "${COLUMNS:-?}" "${LINES:-?}"