#!/bin/sh
# Greedy CPU vs SM11: byte check (SM11-R020) + HUMAN_EVAL.md for qualitative review.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
FAMILIA=$(CDPATH= cd -- "$ROOT/.." && pwd)
PYTHON=${PYTHON:-/home/green/.pyenv/versions/3.11.15/bin/python3.11}
MAX_TOKENS=${MAX_TOKENS:-64}
# shellcheck source=/dev/null
. "$(dirname -- "$0")/nv-sglrun-env.sh"
sm11_llama_env
export FAMILIA_SM11_GPU_OPS=${FAMILIA_SM11_GPU_OPS:-${SM11_GPU_OPS:-SSM_CONV}}
exec "$PYTHON" "$FAMILIA/scripts/perf/sm11_greedy_equiv.py" --max-tokens "$MAX_TOKENS" "$@"