#!/bin/sh
# Angel: Harness² coding-v1 speed comparison (CPU vs SM11 vs DFlash2 on coding tasks).
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
FAMILIA=$(CDPATH= cd -- "$ROOT/.." && pwd)
PYTHON=${PYTHON:-/home/green/.pyenv/versions/3.11.15/bin/python3.11}
SPAWN=${SPAWN:-cpu_ngl0,sm11_hvvram1_main,sm11_hvvram1_all_ops}
# Scored runs: no GGML_SM11_PROFILE / pager stats unless PROFILED=1
UNPROFILED=${UNPROFILED:-1}
MAX_TOKENS=${MAX_TOKENS:-768}
# shellcheck source=/dev/null
. "$(dirname -- "$0")/nv-sglrun-env.sh"
sm11_llama_env
export NV_SGLRUN LLAMA_SERVER_BIN=${BIN:-}
export UNPROFILED MAX_TOKENS
EXTRA_ARGS=""
if [ "$UNPROFILED" = "1" ]; then
  EXTRA_ARGS="--unprofiled"
elif [ "$UNPROFILED" = "0" ]; then
  EXTRA_ARGS="--profiled"
fi
exec "$PYTHON" "$FAMILIA/scripts/perf/coding_bench.py" --spawn "$SPAWN" --max-tokens "$MAX_TOKENS" $EXTRA_ARGS "$@"