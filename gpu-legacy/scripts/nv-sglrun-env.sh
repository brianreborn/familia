#!/bin/sh
# Hybrid angel: FreeBSD kernel + Linux glibc NVIDIA userland via nv-sglrun.
# Source before CUDA probes or serve:
#   . gpu-legacy/scripts/nv-sglrun-env.sh
#   nv_sglrun /path/to/llama-server --version
#
# Do not export LD_PRELOAD on the host: libc6-shim is Linux ELF and must only
# load inside the executor (nv-sglrun applies it for libcuda / driver API).
set -eu

_hybrid=0
case "$(uname -s 2>/dev/null)" in
  FreeBSD) _hybrid=1 ;;
  Linux)
    if uname -a 2>/dev/null | grep -qi freebsd; then _hybrid=1; fi
    if [ -d /compat/linux/usr/lib ]; then _hybrid=1; fi
    ;;
esac
[ "$_hybrid" = 1 ] || { unset _hybrid; return 0 2>/dev/null || exit 0; }
unset _hybrid

export PATH="${NV_SGLRUN_PATH:-/home/green/workspace/libc6-shim/bin}:$PATH"
export NV_SGLRUN=${NV_SGLRUN:-nv-sglrun}
command -v "$NV_SGLRUN" >/dev/null 2>&1 || {
  echo "nv-sglrun-env: $NV_SGLRUN not on PATH (required for Linux libcuda on FreeBSD)" >&2
  return 1 2>/dev/null || exit 1
}

if [ -z "${LIBC6_SHIM:-}" ]; then
  for s in /usr/local/lib/libc6-shim/libc6.so /usr/local/lib/libc6-shim.so; do
    if [ -f "$s" ]; then
      export LIBC6_SHIM=$s
      break
    fi
  done
fi

# 64-bit Linux libcuda for FreeBSD binaries under nv-sglrun (32-bit is /compat/linux/usr/lib).
export SM11_LIBCUDA=${SM11_LIBCUDA:-/compat/linux/usr/lib64/libcuda.so.1}
# Legacy 340.x / G84: cuCtxCreate often needs SCHED_BLOCKING_SYNC (4), not flags=0.
export SM11_CTX_FLAGS=${SM11_CTX_FLAGS:-4}

# Concatenated PTX bundle for ggml-sm11 (set SM11_PTX or call sm11_prepare_ptx).
sm11_prepare_ptx() {
  if [ -n "${SM11_PTX:-}" ] && [ -r "${SM11_PTX}" ]; then
    return 0
  fi
  _familia=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
  _cbl=${CBL:-$_familia/code-bootstraps-llama.cpp}
  _dir="$_cbl/llama.cpp/ggml/src/ggml-sm11"
  SM11_PTX=${SM11_PTX:-/tmp/sm11_all.ptx}
  export SM11_PTX
  cat "$_dir/kernels_sm11.ptx" \
      "$_dir/kernels_sm11_extra.ptx" \
      "$_dir/kernels_sm11_fattn.ptx" \
      "$_dir/kernels_sm11_kquant.ptx" >"$SM11_PTX"
}

sm11_llama_env() {
  sm11_prepare_ptx
  _familia=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
  _cbl=${CBL:-$_familia/code-bootstraps-llama.cpp}
  _bin="$_cbl/build-freebsd-amd64-sm11-b12977/bin"
  export LD_LIBRARY_PATH="$_bin${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  export FAMILIA_BACKEND=${FAMILIA_BACKEND:-sm11}
}

# Run a command under nv-sglrun. Do not LD_PRELOAD libc6-shim here: nv-sglrun already
# execs c6-shim-env + LD_LIBMAP for glibc; a second preload breaks cuCtxCreate (driver OOM).
nv_sglrun() {
  _lc=${SM11_LIBCUDA:-/compat/linux/usr/lib64/libcuda.so.1}
  "$NV_SGLRUN" env \
    SM11_LIBCUDA="$_lc" \
    SM11_PTX="${SM11_PTX:-}" \
    SM11_CTX_FLAGS="${SM11_CTX_FLAGS:-4}" \
    "$@"
}