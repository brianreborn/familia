#!/bin/sh
# open_ui.sh: discover running llama-server web UIs or graph gateways and open them in the browser
set -eu

if [ "${1:-}" = --hermes ]; then
  shift
  exec sh "$(dirname "$0")/open_hermes.sh" "$@"
fi
CUSTOM_PORT=${FAMILIA_PORT:-}
case "$CUSTOM_PORT" in *[!0-9]*) printf '%s\n' 'FAMILIA_PORT must be numeric' >&2; exit 2;; esac
CANDIDATES="$CUSTOM_PORT 18080 9931 8080 9941 18112 18110"
FOUND=''

for port in $CANDIDATES; do
  if curl -fs --compressed -H 'Accept: text/html' -m 2 "http://127.0.0.1:$port/" >/dev/null 2>&1; then
    FOUND="http://127.0.0.1:$port/"
    printf 'familia-ui: active UI found at %s\n' "$FOUND"
    break
  fi
done

if [ -z "$FOUND" ]; then
  printf 'familia-ui: no running UI/server detected. Start one via ./familia or ./start.sh\n' >&2
  exit 1
fi

if command -v xdg-open >/dev/null 2>&1; then
  xdg-open "$FOUND" >/dev/null 2>&1 &
elif command -v open >/dev/null 2>&1; then
  open "$FOUND" >/dev/null 2>&1 &
else
  printf 'familia-ui: open %s in your browser\n' "$FOUND"
fi
