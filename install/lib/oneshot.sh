#!/bin/sh
# One-shot graph step. Thin wrapper over install/lib/oneshot.py.
# Usage: sh install/lib/oneshot.sh [--dry-run] [--out DIR]
# The confirm is read from the terminal. There is no flag that skips it.
# HERMES_ACCEPT_LICENSES defaults to 1.
set -eu
HERE=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
PY=${PYTHON:-python3}
HERMES_ACCEPT_LICENSES=${HERMES_ACCEPT_LICENSES:-1}
export HERMES_ACCEPT_LICENSES

DRY=0
OUT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run|-n) DRY=1 ;;
    --out) shift; [ -n "${1:-}" ] || { echo "oneshot: --out needs a directory" >&2; exit 1; }; OUT=$1 ;;
    -h|--help)
      sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *) echo "oneshot: unknown option '$1'" >&2; exit 1 ;;
  esac
  shift
done

set -- run
[ "$DRY" = 1 ] && set -- run --dry-run
[ -n "$OUT" ] && set -- "$@" --out "$OUT"
exec "$PY" "$HERE/oneshot.py" "$@"
