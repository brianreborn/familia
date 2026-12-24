#!/bin/sh
# Rebuild ggml-sm11 + llama-server for Angel (FreeBSD amd64).
# Usage: JOBS=4 sh gpu-legacy/scripts/sm11-rebuild.sh [ninja target...]
# Default target: all (full tree). For a fast loop: sh gpu-legacy/scripts/sm11-rebuild.sh ggml-sm11 bin/llama-server
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
FAMILIA=$(CDPATH= cd -- "$ROOT/.." && pwd)
CBL=${CBL:-$FAMILIA/code-bootstraps-llama.cpp}
BUILD=${BUILD:-$CBL/build-freebsd-amd64-sm11-b12977}

if [ ! -d "$CBL/llama.cpp" ]; then
  printf 'sm11-rebuild: missing %s/llama.cpp\n' "$CBL" >&2
  exit 1
fi

JOBS=${JOBS:-4}
export GPU=sm11 BUILD_DIR=build-freebsd-amd64-sm11-b12977
if [ $# -gt 0 ]; then
  sh "$CBL/scripts/build-linux.sh" || exit 1
  cmake --build "$BUILD" --config Release -j "$JOBS" -- "$@"
else
  sh "$CBL/scripts/build-linux.sh" || exit 1
fi

# shellcheck source=/dev/null
. "$(dirname -- "$0")/nv-sglrun-env.sh"
sm11_llama_env
nv_sglrun "$BUILD/bin/llama-server" --version | head -1
printf 'sm11-rebuild: OK %s\n' "$BUILD/bin/llama-server"