#!/bin/sh
# Quick Angel SM11 inventory: nvso, PTX, build, optional CUDA probe and LFM3 smoke.
# Usage: sh gpu-legacy/scripts/sm11-status.sh [--probe] [--smoke]
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
FAMILIA=$(CDPATH= cd -- "$ROOT/.." && pwd)
CBL=${CBL:-$FAMILIA/code-bootstraps-llama.cpp}
DO_PROBE=0
DO_SMOKE=0
for a in "$@"; do
  case "$a" in
    --probe) DO_PROBE=1 ;;
    --smoke) DO_SMOKE=1 ;;
    -h|--help)
      echo "usage: sh gpu-legacy/scripts/sm11-status.sh [--probe] [--smoke]"
      exit 0
      ;;
    *) echo "sm11-status: unknown arg $a" >&2; exit 1 ;;
  esac
done

# shellcheck source=/dev/null
. "$(dirname -- "$0")/nv-sglrun-env.sh"

say() { printf 'sm11-status: %s\n' "$*"; }

SERVER="$CBL/build-freebsd-amd64-sm11-b12977/bin/llama-server"
SM11_SO="$CBL/build-freebsd-amd64-sm11-b12977/bin/libggml-sm11.so"

if [ -e /dev/nvso0 ]; then
  say "nvso: /dev/nvso0 present"
else
  say "nvso: /dev/nvso0 missing (optional; HVVRAM tile pin may be off)"
fi

if sm11_prepare_ptx 2>/dev/null; then
  say "PTX: SM11_PTX=${SM11_PTX:-unset}"
else
  say "PTX: prepare failed"
fi

if [ -x "$SERVER" ]; then
  ver=$(nv_sglrun "$SERVER" --version 2>/dev/null | head -1 || true)
  say "llama-server: $SERVER ($ver)"
else
  say "llama-server: missing $SERVER"
fi

if [ -f "$SM11_SO" ]; then
  say "libggml-sm11: $(ls -lh "$SM11_SO" | awk '{print $5, $6, $7, $8, $9}')"
else
  say "libggml-sm11: missing $SM11_SO"
fi

if [ "$DO_PROBE" = 1 ]; then
  sh "$(dirname -- "$0")/cuda-driver-probe.sh" && say "CUDA probe: OK" || say "CUDA probe: FAIL"
fi

if [ "$DO_SMOKE" = 1 ]; then
  sh "$(dirname -- "$0")/ensure-lfm3-gguf.sh"
  SKIP_SPEC=${SKIP_SPEC:-0} STOP_SERVER=1 sh "$(dirname -- "$0")/lfm3-serve-smoke.sh" \
    && say "LFM3 smoke: OK" || say "LFM3 smoke: FAIL"
fi