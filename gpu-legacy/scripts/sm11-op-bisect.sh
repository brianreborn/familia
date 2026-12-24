#!/bin/sh
# Enable SM11 kernels one ggml op at a time; measure short coding decode tok/s.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
FAMILIA=$(CDPATH= cd -- "$ROOT/.." && pwd)
PYTHON=${PYTHON:-/home/green/.pyenv/versions/3.11.15/bin/python3.11}
# shellcheck source=/dev/null
. "$(dirname -- "$0")/nv-sglrun-env.sh"
sm11_llama_env
if [ "${PROFILE_ONLY:-0}" = 1 ]; then
  exec "$PYTHON" "$FAMILIA/scripts/perf/sm11_op_bisect.py" --profile-only "$@"
fi
if [ -n "${OPS:-}" ]; then
  exec "$PYTHON" "$FAMILIA/scripts/perf/sm11_op_bisect.py" --ops "$OPS" "$@"
fi
exec "$PYTHON" "$FAMILIA/scripts/perf/sm11_op_bisect.py" "$@"