#!/bin/sh
# Unprivileged checks before reboot/kldload: builds, ABI smoke, hybrid CUDA probe.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
FAMILIA=$(CDPATH= cd -- "$ROOT/.." && pwd)
CBL=${CBL:-$FAMILIA/code-bootstraps-llama.cpp}
NVSO=${NVSO:-$ROOT/nvso}

fail() { printf 'pre-reboot: %s\n' "$1" >&2; exit 1; }

echo "pre-reboot-validate: familia=$FAMILIA"

sh "$NVSO/smoke-userspace.sh" || fail "nvso smoke-userspace"
sh "$(dirname -- "$0")/prepare-angel-kmods.sh" >/dev/null || fail "prepare-angel-kmods"
[ -f "$NVSO/nvso.ko" ] || fail "nvso.ko missing after prepare"

SERVER="$CBL/build-freebsd-amd64-sm11-b12977/bin/llama-server"
[ -x "$SERVER" ] || fail "missing $SERVER"

# shellcheck source=/dev/null
. "$(dirname -- "$0")/nv-sglrun-env.sh"
_out=$(LD_LIBRARY_PATH="$CBL/build-freebsd-amd64-sm11-b12977/bin${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" \
  nv_sglrun "$SERVER" --version 2>&1) || fail "llama-server under nv_sglrun"
echo "$_out" | grep -q '13574' || fail "llama-server version"

SM11_DIR="$CBL/llama.cpp/ggml/src/ggml-sm11"
PTX=/tmp/sm11_all.ptx
cat "$SM11_DIR/kernels_sm11.ptx" "$SM11_DIR/kernels_sm11_extra.ptx" \
    "$SM11_DIR/kernels_sm11_fattn.ptx" "$SM11_DIR/kernels_sm11_kquant.ptx" >"$PTX"
PTXAS=${PTXAS:-/usr/home/green/Projects/cuda-8600gt/c7jail/cuda-6.5/bin/ptxas}
if [ -x "$PTXAS" ]; then
  "$PTXAS" -arch=sm_11 "$PTX" -o /tmp/sm11_pre_reboot.cubin || fail "ptxas"
else
  echo "pre-reboot: skip ptxas (PTXAS not executable)"
fi

c++ -std=c++17 -O2 -o /tmp/test_sm11_live "$SM11_DIR/test_sm11_live.cpp" -ldl -lm
# Probe device enumeration only; cuCtxCreate may fail until nvidia.ko is live after reboot.
if nv_sglrun /tmp/test_sm11_live "$PTX" >/tmp/test_sm11_live.log 2>&1; then
  echo "pre-reboot: test_sm11_live full PASS"
else
  grep -qE 'GeForce 8600|sm_11|Found CUDA Device' /tmp/test_sm11_live.log 2>/dev/null && \
    echo "pre-reboot: CUDA device visible under nv-sglrun (cuCtxCreate may need clean nvidia after reboot)" || \
    fail "test_sm11_live: no CUDA device (see /tmp/test_sm11_live.log)"
fi

[ -e /dev/nvso0 ] && echo "pre-reboot: note /dev/nvso0 already exists" || \
  echo "pre-reboot: /dev/nvso0 absent (expected until kldload after reboot)"

echo "pre-reboot-validate: OK"