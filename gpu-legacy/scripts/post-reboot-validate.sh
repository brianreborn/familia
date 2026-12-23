#!/bin/sh
# Post-reboot validation for angel SM11 + nvso (operator runs root steps, then this script).
# Root (once after clean boot, before GPU tests):
#   sudo kldload /path/to/gpu-legacy/nvso/nvso.ko
#   # If you rebuilt nvidia.ko and need it live:
#   #   sudo kldunload nvidia  # unsafe if Xorg holds the device — prefer reboot with loader.conf
#   #   sudo kldload /usr/home/green/nvidia-340-build/nvidia.ko
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
FAMILIA=$(CDPATH= cd -- "$ROOT/.." && pwd)
CBL=${CBL:-$FAMILIA/code-bootstraps-llama.cpp}
NVSO=${NVSO:-$ROOT/nvso}
PYTHON=${PYTHON:-/home/green/.pyenv/versions/3.11.15/bin/python3.11}
# shellcheck source=/dev/null
. "$(dirname -- "$0")/nv-sglrun-env.sh"
# shellcheck source=/dev/null
. "$(dirname -- "$0")/nvsoctl-bin.sh"
fail() { printf 'post-reboot: %s\n' "$1" >&2; exit 1; }

echo "post-reboot-validate: familia=$FAMILIA"

[ -e /dev/nvso0 ] || fail "/dev/nvso0 missing (nvso_load in loader.conf or kldload)"

NVSOCTL_BIN=$(ensure_nvsoctl) || fail "nvsoctl not built (make tools or install-angel-kmods)"

"$NVSOCTL_BIN" -d /dev/nvso0 || fail "nvsoctl ioctl round-trip"

# smoke ends with make clean unless NVSO_SMOKE_LEAVE_TOOLS=1
NVSO_SMOKE_LEAVE_TOOLS=1 sh "$NVSO/smoke-userspace.sh" || fail "nvso userspace smoke"

SERVER="$CBL/build-freebsd-amd64-sm11-b12977/bin/llama-server"
[ -x "$SERVER" ] || fail "missing $SERVER (GPU=sm11 BUILD_DIR=build-freebsd-amd64-sm11-b12977 scripts/build-linux.sh)"

sm11_llama_env
nv_sglrun "$SERVER" --version | grep -q '13574' || fail "llama-server not build 13574 (under nv-sglrun)"

sh "$(dirname -- "$0")/cuda-driver-probe.sh" || fail "CUDA cuCtxCreate under nv-sglrun (see cuda-driver-probe.sh)"

SM11_DIR="$CBL/llama.cpp/ggml/src/ggml-sm11"
sm11_prepare_ptx
(c++ -std=c++17 -O2 -o /tmp/test_sm11_live "$SM11_DIR/test_sm11_live.cpp" -ldl -lm) || fail "test_sm11_live compile"
nv_sglrun /tmp/test_sm11_live "$SM11_DIR/kernels_sm11.ptx" || fail "test_sm11_live PTX kernels"

sh "$(dirname -- "$0")/ensure-lfm3-gguf.sh"
sh "$(dirname -- "$0")/lfm3-serve-smoke.sh" || fail "lfm3 serve smoke (chat + draft-dflash2)"

"$PYTHON" "$FAMILIA/scripts/validate_graph.py" \
  --graph "$FAMILIA/generated/graph-angel.yaml" --host angel 2>&1 | tee /tmp/validate-angel.log
grep -q 'lfm3-17b-uncensored' "$FAMILIA/generated/graph-angel.yaml" || fail "angel graph missing lfm3 chat model"

echo "post-reboot-validate: OK (see /tmp/validate-angel.log for graph warnings)"